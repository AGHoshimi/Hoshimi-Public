"""MomoTalk 日常会话、头像和选项进度，独立于列车剧情收集。"""

from functools import lru_cache

from .gameplay_protocol import read_client_data
from .server_clock import business_day


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """登录只读取日常会话索引，保留配置顺序和完成阅读前置条件。"""
    data = read_client_data('''(function()
        local m, g = require('ChatMessageCfg'), require('GameSetting')
        local rows, daily = {}, 0
        for _, pair in ipairs(g.momotalk_normal_day_trigger_num.value) do
            if pair[1] == 0 then daily = pair[2] end
        end
        for _, id in ipairs(m.all) do
            local v, prior = m[id], 0
            if v.trigger_condition ~= 0 then
                local c = require('ConditionCfg')[v.trigger_condition]
                prior = c and c.type == 12801 and c.params[1] or nil
            end
            if v.type == 1 and v.trigger_type == 1 and prior then
                rows[#rows+1] = {id, v.sender, v.content, prior}
            end
        end
        return {rows=rows, icons=require('ChatMonoAvatarCfg').all, daily=daily,
            first=g.momotalk_first_talk.value[1], limit=g.momotalk_normal_everyday_no_read_limit.value[1]}
    end)()''')
    data['messages'] = {i: (sender, start, prior) for i, sender, start, prior in data.pop('rows')}
    return data


@lru_cache(maxsize=None)
def _graph(start: int) -> dict:
    """从配置起点延迟读取单条会话的边，包含没有归属编号的选项内容。"""
    rows = read_client_data('''(function()
        local c, rows, seen = require('ChatContentCfg'), {}, {}
        local function visit(id)
            if seen[id] then return end
            seen[id] = true
            local v = c[id]
            local nextID = v.next_content_list[1] or 0
            local row = {id, nextID}
            rows[#rows+1] = row
            if nextID ~= 0 then visit(nextID) end
            if v.options ~= '' then
                for _, option in ipairs(v.options) do
                    row[#row+1] = option
                    visit(option)
                end
            end
        end
        visit(%d)
        return rows
    end)()''' % start)
    return {i: (following, choices) for i, following, *choices in rows}


def _finished(row: dict, start: int) -> bool:
    """已进入会话且到达当前分支的终点，才算完成前置阅读。"""
    current = row.get('current_content_id', 0)
    return bool(row.get('is_view') and current and _graph(start).get(current) == (0, []))


def momotalk_daily(user: dict, now: int) -> list:
    """首日只发指定首条，此后每个业务日按配置默认档补充一次，离线不累积。"""
    catalog = _catalog()
    state = user.setdefault('momotalk', {})
    day = business_day(now)
    if state.get('day', -1) >= day:
        return []
    messages = catalog['messages']
    sessions = state.setdefault('sessions', [])
    sent = {row['id']: row for row in sessions if row['id'] in messages}
    unread = sum(not row.get('is_view') for row in sent.values())
    count = min(catalog['limit'] - unread, catalog['daily'] if sent else 1)
    added = []
    for i in messages if sent else (catalog['first'],):
        if len(added) >= count:
            break
        if i in sent:
            continue
        sender, _, prior = messages[i]
        if prior and (prior not in sent or not _finished(sent[prior], messages[prior][1])):
            continue
        row = {'id': i, 'send_time': now, 'is_view': 0, 'current_content_id': 0, 'save_list': []}
        sessions.append(row)
        added.append((91021, {'type': 1, 'sender_id': sender, 'session': row}))
    state['day'] = day
    return added


def momotalk_login(user: dict, now: int) -> dict:
    """按发送者首次出现顺序和各自的投递顺序恢复会话，保留停用配置的存档。"""
    momotalk_daily(user, now)
    catalog = _catalog()
    state = user['momotalk']
    grouped = {}
    for row in state.get('sessions', []):
        message = catalog['messages'].get(row['id'])
        if message:
            grouped.setdefault(message[0], []).append(row)
    heroes = [{'sender_id': sender, 'session_list': rows} for sender, rows in grouped.items()]
    icon = state.get('icon', 0)
    return {'icon': icon if icon in catalog['icons'] else 0, 'icon_list': catalog['icons'],
            'type_hero': [{'type': 1, 'hero_session': heroes}]}


def _progress(row: dict, start: int, cmd: int, request: dict) -> bool:
    """允许合并线性阅读进度，未选择的分支不可跨越，重传不改变已保存的选择。"""
    target = request['content_id']
    points = row.get('save_list', [])
    index = next((i for i, point in enumerate(points) if point['content_id'] == target), None)
    graph = _graph(start)
    current = row.get('current_content_id', 0)
    if cmd == 91002:
        choice = request['state']
        if index is None or target not in graph or choice not in graph[target][1]:
            raise ValueError('对话选项无效')
        if points[index].get('state') == choice:
            return False
        if current != target or points[index].get('state'):
            raise ValueError('不能修改已选分支')
        updated = points.copy()
        updated[index] = dict(points[index], state=choice)
        row['save_list'] = updated
        return True
    if index is not None:
        return False
    cursor = start
    if current:
        if current not in graph:
            raise ValueError('对话断点无效')
        cursor, options = graph[current]
        if options:
            cursor = next((p.get('state') for p in points if p['content_id'] == current), None)
            if cursor not in options:
                raise ValueError('对话尚未选择')
    for _ in range(len(graph)):
        if not cursor:
            break
        if cursor == target:
            row['current_content_id'] = target
            row['save_list'] = [*points, {'content_id': target, 'state': 0}]
            return True
        cursor = graph[cursor][0]
    raise ValueError('对话内容不在当前分支')


def update_momotalk(user: dict, cmd: int, request: dict) -> bool:
    """只复制被修改的会话、进度和选项，保存失败时原会话仍可重试。"""
    catalog = _catalog()
    state = user.get('momotalk', {})
    if cmd == 91016:
        icon = request['icon']
        if icon not in catalog['icons']:
            raise ValueError('对话头像不存在')
        if icon == state.get('icon'):
            return False
        user['momotalk'] = dict(state, icon=icon)
        return True
    session = request['session_id']
    sessions = state.get('sessions', [])
    index = next((i for i, row in enumerate(sessions) if row['id'] == session), None)
    if index is None or session not in catalog['messages']:
        raise ValueError('对话尚未投递')
    row = sessions[index].copy()
    if cmd == 91006:
        if row.get('is_view'):
            return False
        row['is_view'] = 1
    elif not _progress(row, catalog['messages'][session][1], cmd, request):
        return False
    updated = sessions.copy()
    updated[index] = row
    user['momotalk'] = dict(state, sessions=updated)
    return True
