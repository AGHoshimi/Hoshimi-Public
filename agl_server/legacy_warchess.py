"""旧版战棋的按章存档, 六向移动和配置驱动的格子事件."""

from functools import lru_cache
import json
import time

from .activity_data import build_available_activities
from .battle_rewards import drop_config, inventory_pushes, roll_drops
from .challenge_data import challenge_catalog
from .client_text_assets import client_texts
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

LEGACY_CHESS_COMMANDS = {49002, 49004, 49006, 49008, 49014, 49016, 49024}
_STEPS = ((1, 1), (0, 1), (-1, 0), (-1, -1), (0, -1), (1, 0))
_BULLET = 106021
# 笹波后两章行优先找到的地皮在画中, 入口取主地图首战旁的可通行格.
_ENTRANCES = {4040304: (4, 16), 4040305: (16, 26)}
_ISOLATED = {
    4040304: {(15, 3), (15, 4), (15, 5), (16, 6), (16, 7)},
    4040305: {(15, 3), (15, 4), (16, 3), (16, 4)},
}


@lru_cache(maxsize=1)
def _rules() -> dict:
    """将事件池的分支, 触发时机和章节联动整理为服务端可执行的步骤."""
    return read_client_data('''(function()
    local r={walk={},interact={},events={},artifacts={},debuffs={},weights={},bullet_max=3,
             stone={},moves={},unchanged={},globals={},initial={},second={},third={}}
    local hex=require('WarchessHexCfg')
    for _,id in ipairs(hex.all) do
        local cell=hex[id]
        if cell.stonecanmove==1 then r.stone[tostring(id)]=true end
        if cell.move==1 and cell.interact~=2 then r.walk[tostring(id)]=true end
        r.moves[tostring(id)]=cell.move
        r.unchanged[tostring(id)]=cell.unchanged_hex==1
        r.interact[tostring(id)]=cell.interact
    end
    local items=require('WarchessItemCfg')
    for _,id in ipairs(items.all) do
        local item=items[id]
        if item.identify_buff==0 then r.artifacts[#r.artifacts+1]={id,item.item_rare} end
        if item.identify_buff==1 then r.debuffs[tostring(id)]=true end
    end
    local rare=require('WarchessRareCfg')
    for _,id in ipairs(rare.all) do r.weights[#r.weights+1]=rare[id].rare_weight end
    local function parse(event,group,branch)
        for _,cmd in ipairs(group) do
            local op=cmd[1]
            local step
            if op==10203 or op==10204 then event.box=op event.drop=cmd[2]
            elseif op==10201 then event.stage=cmd[2]
            elseif op==10207 then event.stages=cmd[3] event.stage=cmd[3][1]
            elseif op==10202 then event.choose=true
            elseif op==10205 then event.debuff=cmd[2]
            elseif op==10206 then event.purify=true
            elseif op==10301 or op==10310 then
                event.replace=cmd[2]
                step={here=true,tag=cmd[2]}
            elseif op==10302 or op==10311 then step={x=cmd[2],z=cmd[3],tag=cmd[4]}
            elseif op==10303 or op==10308 then step={here=true,states=cmd[2]}
            elseif op==10304 or op==10309 then step={x=cmd[2],z=cmd[3],states=cmd[4]}
            elseif op==10306 then step={x=cmd[2],z=cmd[3],rotate=cmd[4]}
            elseif op==10403 then step={warp=true,x=cmd[2],z=cmd[3]}
            elseif op==10405 then event.stop=true
            elseif op==10101 then step={log=cmd[2]}
            elseif op==10106 then step={once=op}
            elseif op==10902 then step={tally=cmd[2]}
            elseif op==10901 then event.limit=cmd[2] event.replace=cmd[3] step={here=true,tag=cmd[3]}
            elseif op==12001 or op==12002 then step={clear=op-11995}
            elseif op==12003 then step={activate=cmd[2]}
            elseif op==15002 then step={clear_type=cmd[2]}
            elseif op==15001 then event.seal=cmd[2]
            elseif op==16001 then event.push={cmd[2],cmd[3],cmd[4],cmd[5]}
            elseif op==16002 or op==16005 then event.landing={cmd[2],cmd[3],cmd[4],cmd[5]}
            elseif op==16003 then event.gravity=cmd[2]
            elseif op==16004 then step={radius=cmd[2],states=cmd[3]}
            elseif op==16006 then step={stones=cmd[2],reset=cmd[3]}
            elseif op==10603 then
                step={x=cmd[2],z=cmd[3],branches={}}
                for _,branch in ipairs(cmd[4]) do
                    local variant={}
                    if not parse(variant,branch[2]) then return false end
                    step.branches[tostring(branch[1])]=variant
                end
            elseif op==10501 then event.item=cmd[2] event.amount=cmd[3]
            elseif op==10502 then
                event.cost=cmd[2] event.amount=cmd[3]
                step={here=true,states={cmd[4]}}
            elseif op==10601 and branch then
                if not parse(event,branch) then return false end
            elseif op==10601 then
                local states={}
                for _,branch in ipairs(cmd[2]) do
                    local variant={}
                    if not parse(variant,branch[2]) then return false end
                    states[tostring(branch[1])]=variant
                end
                step={choose=states}
            elseif op==10602 then
                if not parse(event,cmd[2]) then return false end
            elseif op==11001 or op==11002 then
            elseif op==11003 then step={reflect={cmd[2][1],cmd[2][2]}}
            elseif op==11004 then step={stock=cmd[2]}
            elseif op==11005 then step={threshold=cmd[2],status=cmd[3]}
            elseif op==11006 then step={ammo=true} event.charge=true
            elseif op==13001 then step={current=true}
            elseif op==13003 then step={boss={cmd[2][1],cmd[2][2],cmd[3]}}
            elseif op==13004 then step={clear_boss=true}
            elseif op==13005 then event.stop=true
            elseif op==13006 then event.damage=cmd[2]
            elseif op==13007 then step={region={cmd[2][1],cmd[2][2],cmd[3],cmd[4]}}
            elseif op==13010 then event.complete=true
            elseif op>=10101 and op<=10108 then event.story=true
            elseif op==10000 then event.story=true
            elseif op~=16007 and op~=10307 and op~=10701 and op~=10702 and op~=10703 then return false end
            if step then
                event.steps=event.steps or {}
                table.insert(event.steps,step)
            end
        end
        if event.story then
            event.story=nil
            if not next(event) then event.story=true end
        end
        return true
    end
    local pools=require('WarchessEventPoolCfg')
    for _,id in ipairs(pools.all) do
        local pool=pools[id]
        local group=pool.event_group
        for name,extra in pairs({second=pool.event_group_second,third=pool.event_group_third}) do
            local event={}
            if type(extra)=='table' and parse(event,extra) and next(event) then r[name][tostring(id)]=event end
        end
        if type(group)=='table' then
            local branches
            for _,cmd in ipairs(group) do if cmd[1]==10601 then branches=cmd[2] end end
            local event={}
            if branches then
                local states={}
                for _,branch in ipairs(branches) do
                    local variant={}
                    if parse(variant,group,branch[2]) and next(variant) then states[tostring(branch[1])]=variant end
                end
                if next(states) then event.branches=states end
            elseif not parse(event,group) then event={} end
            if next(event) then r.events[tostring(id)]=event end
        end
    end
    local globals=require('WarchessGlobalCfg')
    local levels=require('WarchessLevelCfg')
    for _,id in ipairs(levels.all) do
        r.initial[tostring(id)]=setmetatable({},{json_array=true})
    end
    for _,id in ipairs(globals.all) do
        local cfg=globals[id]
        local initial=r.initial[tostring(cfg.map_id)]
        local kind,p=cfg.sub_type,cfg.params
        local rule={chapter=cfg.map_id,type=cfg.type,kind=kind,params=p,
                    success={},failure={}}
        if kind==201 or kind==601 then rule.limit=p[1]
        elseif kind==301 then rule.item=p[1] rule.limit=p[2]
        elseif kind==701 or kind==1001 then rule.points=p
        elseif kind==702 then rule.points=p[1] rule.indicator=p[2]
        elseif kind==801 then rule.limit=p[1]
        elseif kind==901 then rule.paint=p[4] end
        if initial and (kind==101 or kind==201 or kind==301 or kind==801 or kind==1001) then
            table.insert(initial,id)
        end
        if not parse(rule.success,cfg.event_list) then error('invalid chess global '..tostring(id)) end
        if type(cfg.event_list2)=='table' and not parse(rule.failure,cfg.event_list2) then error('invalid chess reset '..tostring(id)) end
        r.globals[tostring(id)]=rule
    end
    return r
end)()''')


@lru_cache(maxsize=40)
def _board(chapter: int) -> tuple:
    """按实际坐标重建索引. 优先使用已定位的主地图入口."""
    raw = client_texts('combattle/map/chess.ys').get(str(chapter))
    if not raw:
        raise ValueError('旧战棋地图缺失')
    data = json.loads(raw)
    width, height = data['width'], data['height']
    cells = {(c['x'], c['z']): c for c in data['mapInfo']}
    if (data['id'] != str(chapter) or not 0 < width < 1000 or not 0 < height < 1000
            or len(cells) != width * height or len(cells) != len(data['mapInfo'])
            or any(not (0 <= x < width and 0 <= z < height) for x, z in cells)):
        raise ValueError('旧战棋坐标无效')
    start = min((p for p, c in cells.items() if c['typeID'] == 10101 and not c['status']),
                key=lambda p: (p[1], p[0]), default=None)
    if start is None:
        raise ValueError('旧战棋地图缺少可用起点')
    return width, height, cells, data['extendInfo'] or [], _ENTRANCES.get(chapter, start)


def _position(point: dict) -> tuple:
    """拒绝缺失或非整数坐标, 保留坐标零值."""
    if not isinstance(point, dict) or any(type(point.get(k)) is not int for k in ('x', 'z')):
        raise ValueError('旧战棋坐标缺失')
    return point['x'], point['z']


def _boxes(row: dict) -> list:
    """只用已经成功写入的宝箱格统计章节进度."""
    counts = [c.get('box') for c in row.get('changes', []) if isinstance(c, dict)]
    return [dict(id=i, num=counts.count(i)) for i in (10203, 10204) if i in counts]


def legacy_chess_page(user: dict, levels: list) -> dict:
    """登录和退出共用章节进度, 已有活动档案按活动分组."""
    state = user.get('legacy_chess', {})
    chapters = state.get('chapters', {}) if isinstance(state, dict) else {}
    groups = {}
    for cfg in levels:
        aid, chapter = cfg['activity'], cfg['id_level']
        row = chapters.get(str(chapter)) if isinstance(chapters, dict) else None
        if aid and not row:
            continue
        page = groups.setdefault(aid, dict(activity_id=aid, chapter=0, chapter_info=[]))
        info = dict(chapter_id=chapter)
        if isinstance(row, dict):
            try:
                info['box'] = _boxes(row)
            except (TypeError, AttributeError):
                pass
            if state.get('active') == chapter:
                page['chapter'] = chapter
        page['chapter_info'].append(info)
    return dict(chess_map_list=list(groups.values()))


def _locked(user: dict, chapters: dict, cfg: dict, levels: dict) -> int:
    """活动期次, 前置地图进度与剧情通关须同时满足."""
    if cfg['activity']:
        now = int(time.time())
        if not any(a['activity_id'] == cfg['activity'] and a['state'] == 1
                   and a.get('start_time', 0) <= now < a.get('stop_time', 2**32) for a in build_available_activities()):
            return 6605
    if cfg['unlock_condition']:
        kind, (_, stage) = cfg['unlock_condition']
        key = f'{601 if kind == 1 else 1}:{stage}'
        if kind not in (1, 2) or not user.get('battle_progress', {}).get(key, {}).get('clear_times'):
            return 6605
    previous = cfg['unlock_level']
    if previous:
        base = levels[previous]
        boxes = _boxes(chapters.get(str(previous), {}))
        score = sum(b['num'] * base['sbox_progress' if b['id'] == 10203 else 'lbox_progress'] for b in boxes)
        if score < base['success_progress']:
            return 6606
    return 0


def _reveal(fog: list, board: tuple, pos: tuple) -> None:
    """按客户端高位优先的 32 位雾图点亮当前位置和六邻格."""
    for dx, dz in ((0, 0), *_STEPS):
        x, z = pos[0] + dx, pos[1] + dz
        if (x, z) in board[2]:
            word, bit = divmod(z * board[0] + x, 32)
            fog[word] |= 1 << (31 - bit)


def _uint(value) -> bool:
    """限定协议无符号整数字段, 拒绝布尔值和负数."""
    return type(value) is int and 0 <= value < 2**32


def _restore(chapters: dict, chapter: int, board: tuple) -> tuple:
    """恢复存档并验证所有已变更坐标, 防止坏档重置后重复开箱."""
    width, height, cells, extensions, start = board
    key = str(chapter)
    if key not in chapters:
        fog = [0] * ((width * height + 31) // 32)
        _reveal(fog, board, start)
        chapters[key] = dict(pos=dict(x=start[0], z=start[1]), direction=0, changes=[], items={},
                             artifacts=[], fog=fog, detector=[], boss=[], hp=100, hp_list=[])
    row = chapters[key]
    if (not isinstance(row, dict) or _position(row['pos']) not in cells
            or not _uint(row['direction']) or row['direction'] >= 6
            or not isinstance(row['changes'], list) or not isinstance(row['items'], dict)
            or not isinstance(row['artifacts'], list) or not isinstance(row['hp_list'], list)
            or not isinstance(row['fog'], list) or len(row['fog']) != (width * height + 31) // 32
            or any(not _uint(n) for n in row['fog'])
            or any(not _uint(n) or not n for n in row['artifacts'])
            or len(set(row['artifacts'])) != len(row['artifacts'])
            or any(not isinstance(hr, dict) or not _uint(hr.get('id')) or not hr['id']
                   or not _uint(hr.get('hp')) or hr['hp'] > 10000 for hr in row['hp_list'])
            or len({hr['id'] for hr in row['hp_list']}) != len(row['hp_list'])
            or any(not k.isdecimal() or str(int(k)) != k or not 0 < int(k) < 2**32
                   or type(n) is not int or not 0 <= n < 2**32 for k, n in row['items'].items())
            or not isinstance(row['detector'], list) or any(not _uint(n) for n in row['detector'])
            or row['detector'] and tuple(row['detector']) not in cells or not _uint(row['hp']) or row['hp'] > 100):
        raise ValueError('旧战棋存档无效')
    if not isinstance(row.get('boss', []), list) or any(not _uint(n) for n in row.get('boss', [])):
        raise ValueError('旧战棋存档无效')
    if row.get('boss') and (len(row['boss']) != 2 or tuple(row['boss']) not in cells):
        raise ValueError('旧战棋存档无效')
    if not isinstance(row.get('complete', False), bool):
        raise ValueError('旧战棋存档无效')
    changes = {}
    for change in row['changes']:
        point = _position(change['pos'])
        if (point not in cells or point in changes or not _uint(change['tag']) or change['tag'] > len(extensions)
                or not _uint(change['state']) or not _uint(change['rotation'])
                or not isinstance(change['attribute'], list) or any(not _uint(n) for n in change['attribute'])
                or not _uint(change.get('box', 0)) or change.get('box', 0) not in (0, 10203, 10204)):
            raise ValueError('旧战棋变更格无效')
        changes[point] = change
    _init_events(row, changes, chapter, board)
    for name, field in (('logs', 'log'), ('once', 'once')):
        records = row.get(name, [])
        if not isinstance(records, list) or any(
                _position(entry['pos']) not in cells or not _uint(entry['tag']) or entry['tag'] > len(extensions)
                or not _uint(entry[field]) or not entry[field] for entry in records):
            raise ValueError('旧战棋事件记录无效')
    if 'pending' in row:
        pending = row['pending']
        point = _position(pending['pos'])
        x, z = _position(row['pos'])
        event = _event(board, changes, point)
        stages = event.get('stages', [event.get('stage')])
        index = pending.get('index', 0)
        team = pending.get('team')
        if team is not None and (not isinstance(team, dict) or not _uint(team.get('id'))
                                 or not _uint(team.get('cooperate_unique_skill_id'))
                                 or not isinstance(team.get('hero_list'), list)
                                 or any(not _uint(h['hero_id']) or not _uint(h['hero_type']) for h in team['hero_list'])
                                 or any(not _uint(i) for i in team.get('ai_chip_list', []))):
            raise ValueError('旧战棋队伍记录无效')
        if (not _uint(index) or index >= len(stages) or pending['stage'] != stages[index]
                or (point[0] - x, point[1] - z) not in _STEPS or not _uint(pending['stage'])
                or not _uint(pending['tag']) or not event.get('stage')
                or pending['tag'] != event.get('replace', 0)
                or 'battle' in pending and (type(pending['battle']) is not int or not 0 < pending['battle'] < 2**63)):
            raise ValueError('旧战棋战斗记录无效')
    return row, changes


def _cell(board: tuple, changes: dict, point: tuple) -> tuple:
    """扩展格从 1 开始编号, 缺少独立状态配置时按基础地格判断通行和交互."""
    change = changes.get(point, {})
    tag = change.get('tag', 0)
    cell = dict(board[3][tag - 1] if tag else board[2][point])
    if 'rotation' in change:
        cell['rotationY'] = change['rotation']
    status = change.get('state', cell['status'])
    key = cell['typeID'] * 10 + status
    if not status or str(key) not in _rules()['interact']:
        key = cell['typeID']
    return cell, key


def _event(board: tuple, changes: dict, point: tuple) -> dict:
    """按当前地格和状态选择事件分支, 结算时重新读取地图配置."""
    cell, _ = _cell(board, changes, point)
    if not cell['paramList']:
        return {}
    event = _rules()['events'].get(str(cell['paramList'][0]), {})
    if 'branches' in event:
        state = changes[point]['state'] if point in changes else cell['status']
        return event['branches'].get(str(state), {})
    return event


def _change(row: dict, changes: dict, board: tuple, point: tuple, tag: int, status: int = 0,
            reset: bool = False) -> dict:
    """更新指定格子的模板或状态, 默认保留属性并只记录不可重复领取标记."""
    if point not in board[2] or not 0 <= tag <= len(board[3]):
        raise ValueError('旧战棋事件目标无效')
    created = point not in changes
    if created:
        changes[point] = dict(pos=dict(x=point[0], z=point[1]))
        row['changes'].append(changes[point])
    cell = board[3][tag-1] if tag else board[2][point]
    change = changes[point]
    change.update(tag=tag, state=status)
    if created or reset:
        change.update(rotation=cell['rotationY'], attribute=[])
    return change


def _state(board: tuple, changes: dict, point: tuple) -> int:
    """读取当前格状态, 包括尚未写入存档的初始格."""
    return changes[point]['state'] if point in changes else board[2][point]['status']


def _set_state(row: dict, changes: dict, board: tuple, point: tuple, state: int) -> None:
    """只更新状态, 保留扩展格, 属性和朝向."""
    if point not in changes:
        _change(row, changes, board, point, 0)
    changes[point]['state'] = state


def _record(row: dict, changes: dict, point: tuple, kind: str, value: int) -> None:
    """按触发前的扩展格记录日志, 首次剧情和战斗完成标记."""
    record = dict(pos=dict(x=point[0], z=point[1]), tag=changes.get(point, {}).get('tag', 0), **{kind: value})
    records = row.setdefault('logs' if kind == 'log' else 'once', [])
    if record not in records:
        records.append(record)


def _init_events(row: dict, changes: dict, chapter: int, board: tuple) -> None:
    """恢复活动开关并执行开场事件, 旧档补入后续新增的被动事件."""
    rules = _rules()
    row.setdefault('boss', [])
    row.setdefault('complete', False)
    if row.get('events') is None:
        row.pop('events', None)
    initial = rules['initial'].get(str(chapter), [])
    if not initial and str(chapter) not in rules['initial']:
        return
    migrated = 'events' not in row
    if migrated:
        # 只迁移误入画中且没有进行战斗或操作机关的旧档, 保留雾图和已开宝箱.
        if (chapter in _ISOLATED and _position(row['pos']) in _ISOLATED[chapter]
                and 'pending' not in row and all(c.get('box') for c in changes.values())):
            start = board[4]
            row['pos'] = dict(x=start[0], z=start[1])
            _reveal(row['fog'], board, start)
        row['events'] = {}
    for key, progress in row['events'].items():
        rule = rules['globals'].get(key)
        if (not rule or rule['chapter'] != chapter or not _uint(progress) or (
                rule['kind'] in (701, 702) and progress >= len(rule['points']))):
            raise ValueError('战棋全局事件进度无效')
    for event_id in initial:
        key = str(event_id)
        rule = rules['globals'][key]
        if rule['kind'] == 101:
            if migrated or key in row['events']:
                row['events'].pop(key, None)
                _apply_steps(row, changes, board, _position(row['pos']), rule['success'], trigger=False)
        elif migrated:
            row['events'][key] = 0
    _update_progress(row, chapter, changes, board)
    _trigger_globals(row, changes, board)
    pos = _position(row['pos'])
    if _cell(board, changes, pos)[0]['typeID'] == 20601:
        start = next(p for p in sorted(board[2], key=lambda p: (p[1], p[0]))
                     if _cell(board, changes, p)[0]['typeID'] == 10101)
        row['pos'] = dict(x=start[0], z=start[1])
        _reveal(row['fog'], board, start)


def _replace(row: dict, changes: dict, board: tuple, point: tuple, tag: int) -> dict:
    """替换格子并读取目标模板状态."""
    cell = board[3][tag - 1] if tag else board[2][point]
    return _change(row, changes, board, point, tag, cell['status'], reset=True)


def _extra(board: tuple, changes: dict, point: tuple, group: str = 'second') -> dict:
    """附加事件只在机关实际命中时执行."""
    cell, _ = _cell(board, changes, point)
    return _rules()[group].get(str(cell['paramList'][0]), {}) if cell['paramList'] else {}


def _clear_group(row: dict, group: int) -> None:
    """倒计步, 顺序机关和涂色分别只保留一个活动实例."""
    for key in list(row['events']):
        if _rules()['globals'][key]['kind'] // 100 == group:
            del row['events'][key]


def _clear_type(row: dict, kind: int) -> None:
    """按全局事件顶层类型清理活动实例."""
    for key in list(row['events']):
        if _rules()['globals'][key]['type'] == kind:
            del row['events'][key]


def _activate(row: dict, event_id: int) -> None:
    """按脚本切换活动机关, 重置指定事件的进度."""
    key = str(event_id)
    rule = _rules()['globals'][key]
    if key in row['events'] and rule['kind'] == 901:
        return
    if rule['kind'] < 1000:
        _clear_group(row, rule['kind'] // 100)
    row['events'][key] = rule.get('limit', 0)


def _update_progress(row: dict, chapter: int, changes: dict, board: tuple) -> None:
    """按本章宝箱权重更新待触发的进度剧情, 已触发的剧情不在重登时重播."""
    if 'events' not in row:
        return
    cfg = next(c for c in challenge_catalog()['chess'] if c['id_level'] == chapter)
    score = sum(b['num'] * cfg['sbox_progress' if b['id'] == 10203 else 'lbox_progress'] for b in _boxes(row))
    for key in list(row['events']):
        rule = _rules()['globals'][key]
        if rule['kind'] == 201:
            if score >= rule['limit']:
                del row['events'][key]
                _apply_steps(row, changes, board, _position(row['pos']), rule['success'], trigger=False)
            else:
                row['events'][key] = score


def _trigger_globals(row: dict, changes: dict, board: tuple) -> None:
    """触发达到物品或累计阈值的全局事件, 处理连锁解锁."""
    if 'events' not in row:
        return
    while True:
        ready = []
        for key in list(row['events']):
            rule = _rules()['globals'][key]
            if rule['kind'] in (301, 801) and row['events'][key] >= rule['limit']:
                ready.append((int(key), key, rule))
        if not ready:
            return
        _, key, rule = min(ready)
        if key not in row['events']:
            continue
        del row['events'][key]
        _apply_steps(row, changes, board, _position(row['pos']), rule['success'], trigger=False)


def _item_change(row: dict, changes: dict, board: tuple, item: int, delta: int, trigger: bool = True) -> int:
    """修改背包并同步证据类全局事件进度, 返回错误码."""
    key = str(item)
    current = row['items'].get(key, 0)
    value = current + delta
    if not 0 <= value < 2**32:
        return 6603
    if value:
        row['items'][key] = value
    else:
        row['items'].pop(key, None)
    if delta > 0:
        for event_key in list(row.get('events', {})):
            rule = _rules()['globals'][event_key]
            if rule['kind'] == 301 and rule.get('item') == item:
                row['events'][event_key] += delta
    if trigger:
        _trigger_globals(row, changes, board)
    return 0


def _advance(row: dict, changes: dict, board: tuple, point: tuple, walking: bool) -> bool:
    """移动结算步数和涂色, 交互结算顺序开关和石阵. 返回是否必须停步."""
    stop = False
    for key, progress in sorted(row.get('events', {}).items()):
        if key not in row['events']:
            continue
        rule = _rules()['globals'][key]
        kind = rule['kind']
        success = True
        if kind == 101:
            _apply_steps(row, changes, board, point, rule['success'], trigger=False)
            del row['events'][key]
            _trigger_globals(row, changes, board)
            continue
        if kind == 601:
            if not walking:
                continue
            if progress > 0:
                row['events'][key] -= 1
                continue
            stop = True
        elif kind in (701, 702) and not walking:
            points = rule['points']
            if list(point) not in points:
                continue
            correct = point == tuple(points[progress])
            group = 'second' if correct else 'third'
            _apply_steps(row, changes, board, point, _extra(board, changes, point, group))
            if not correct:
                _apply_steps(row, changes, board, point, rule['failure'])
                continue
            progress += 1
            if kind == 702 and progress < len(points) and progress % 3 == 0:
                for target in points[progress - 3:progress]:
                    _set_state(row, changes, board, tuple(target), 2)
                _set_state(row, changes, board, tuple(rule['indicator']), progress // 3)
            if progress < len(points):
                row['events'][key] = progress
                continue
        elif kind == 901 and walking:
            area = [p for p in board[2] if str(_extra(board, changes, p).get('seal')) == key]
            area.sort(key=lambda p: (p[1], p[0]))
            color, done = rule['paint']
            success = point in area and not _state(board, changes, point)
            if success:
                _set_state(row, changes, board, point, color)
                remaining = sum(_state(board, changes, p) != color for p in area)
                if remaining:
                    row['events'][key] = remaining
                    continue
            for target in area:
                _set_state(row, changes, board, target, done if success else 0)
            stop = True
        elif kind == 1001 and not walking:
            if not all(changes.get(tuple(p), {}).get('tag') for p in rule['points']):
                continue
        else:
            continue
        del row['events'][key]
        current = _apply_steps(row, changes, board, point,
                               rule['success' if success else 'failure'], trigger=False)
        _trigger_globals(row, changes, board)
        if current:
            _slide(row, changes, board)
    return stop


def _push_stone(row: dict, changes: dict, board: tuple, point: tuple, tags: list) -> int:
    """正常石块推动一格, 失重石块滑至阻挡或触发格. 保存原位供机关复位."""
    x, z = _position(row['pos'])
    dx, dz = point[0] - x, point[1] - z
    state = _state(board, changes, point)
    attr = changes[point]['attribute']
    if state not in (1, 2):
        return 6610
    origin = attr[:2] if len(attr) >= 2 else list(point)
    under = attr[2] if len(attr) >= 3 else 0
    dest = point
    while True:
        target = dest[0] + dx, dest[1] + dz
        if target not in board[2] or str(_cell(board, changes, target)[1]) not in _rules()['stone']:
            break
        dest = target
        extra = _extra(board, changes, dest)
        if extra.get('gravity'):
            # 进入重力格后停在该格, 新重力从下一次推动生效.
            state = 3 - state
            break
        if state == 2 and _cell(board, changes, dest)[0]['typeID'] == 20604:
            continue
        if state != 2 or extra.get('landing') or extra.get('replace'):
            break
    if dest == point:
        return 6604
    if under > len(board[3]):
        return 6610
    _replace(row, changes, board, point, under)
    base = changes.get(dest, {}).get('tag', 0)
    if state == 2 and _cell(board, changes, dest)[0]['typeID'] == 20604:
        tag = tags[3]
    elif 'landing' in extra:
        tag = extra['landing'][state - 1]
    elif 'replace' in extra:
        tag = extra['replace']
    else:
        tag = tags[state]
    _replace(row, changes, board, dest, tag)['attribute'] = [*origin, base]
    return 0


def _reset_stones(row: dict, changes: dict, board: tuple, step: dict) -> None:
    """仅回滚当前机关关联的石块, 落点和门."""
    origins = {(x, z) for x, z, _ in step['stones']}
    for target, change in list(changes.items()):
        attr = change['attribute']
        if len(attr) == 3 and tuple(attr[:2]) in origins:
            _replace(row, changes, board, target, attr[2])
    for target in step['reset']:
        _replace(row, changes, board, tuple(target), 0)
    for x, z, tag in step['stones']:
        _replace(row, changes, board, (x, z), tag)['attribute'] = [x, z, 0]


def _apply_steps(row: dict, changes: dict, board: tuple, point: tuple, event: dict,
                 trigger: bool = True) -> bool:
    """顺序执行事件步骤, 返回是否请求沿洋流继续滑动."""
    current = False
    for step in event.get('steps', []):
        if 'events' not in row and any(k in step for k in ('clear', 'activate', 'clear_type', 'tally')):
            raise ValueError('旧战棋活动事件无效')
        if 'clear' in step:
            _clear_group(row, step['clear'])
            continue
        if 'activate' in step:
            _activate(row, step['activate'])
            continue
        if 'clear_type' in step:
            _clear_type(row, step['clear_type'])
            continue
        if 'tally' in step:
            for key in list(row['events']):
                if _rules()['globals'][key]['kind'] == 801:
                    row['events'][key] += step['tally']
            continue
        if 'log' in step or 'once' in step:
            kind = 'log' if 'log' in step else 'once'
            _record(row, changes, point, kind, step[kind])
            continue
        if 'stock' in step:
            change = changes.get(point)
            if change is None:
                change = _change(row, changes, board, point, 0, board[2][point]['status'])
            attributes = list(change.get('attribute', []))
            if attributes:
                attributes[0] = step['stock']
            else:
                attributes = [step['stock']]
            change['attribute'] = attributes
            continue
        if 'ammo' in step:
            change = changes.get(point)
            if change is None:
                change = _change(row, changes, board, point, 0, board[2][point]['status'])
            attributes = list(change.get('attribute', []))
            stock = attributes[0] if attributes else 0
            maximum = _rules().get('bullet_max', 3)
            amount = min(maximum - row['items'].get(str(_BULLET), 0), stock)
            amount = max(0, amount)
            attributes = [(stock - amount)] + attributes[1:]
            change['attribute'] = attributes
            if _item_change(row, changes, board, _BULLET, amount, trigger=False):
                raise ValueError('旧战棋弹药溢出')
            continue
        if 'threshold' in step:
            change = changes.get(point)
            attributes = change.get('attribute', []) if change else []
            if step['threshold'] >= (attributes[0] if attributes else 0):
                _set_state(row, changes, board, point, step['status'])
            continue
        if 'stones' in step:
            _reset_stones(row, changes, board, step)
            continue
        if 'radius' in step:
            for dx, dz in _STEPS:
                target = point[0] + dx, point[1] + dz
                if target in changes and _cell(board, changes, target)[0]['typeID'] == 20601:
                    change = changes[target]
                    change['state'] = 3 - change['state']
            continue
        if 'boss' in step:
            x, z, tag = step['boss']
            target = x, z
            if target not in board[2] or not 0 < tag <= len(board[3]):
                raise ValueError('旧战棋 Boss 目标无效')
            if target == _position(row['pos']):
                for dx, dz in _STEPS:
                    candidate = x + dx, z + dz
                    if candidate in board[2]:
                        cell, _ = _cell(board, changes, candidate)
                        if _rules()['interact'].get(str(cell['typeID'])) == 0:
                            target = candidate
                            break
            if row['boss']:
                _replace(row, changes, board, tuple(row['boss']), 0)
            row['boss'] = [target[0], target[1]]
            _replace(row, changes, board, target, tag)
            continue
        if 'clear_boss' in step:
            if row['boss']:
                _replace(row, changes, board, tuple(row['boss']), 0)
                row['boss'] = []
            continue
        if 'region' in step:
            x, z, radius, phase = step['region']
            if not _uint(radius) or radius > 20 or not 0 <= phase <= len(board[3]):
                raise ValueError('旧战棋 Boss 区域无效')
            restored = []
            for dx in range(-radius, radius + 1):
                for dz in range(max(-radius, dx - radius), min(radius, dx + radius) + 1):
                    target = x + dx, z + dz
                    if target not in board[2]:
                        continue
                    cell, _ = _cell(board, changes, target)
                    if not _rules()['unchanged'].get(str(cell['typeID'])):
                        continue
                    _replace(row, changes, board, target, phase)
                    if not phase:
                        restored.append(target)
            if not phase and _position(row['pos']) in restored:
                pos = _position(row['pos'])
                if _cell(board, changes, pos)[0]['paramList']:
                    if _apply_steps(row, changes, board, pos, _event(board, changes, pos), trigger=False):
                        current = True
            continue
        if 'reflect' in step:
            continue
        if 'current' in step:
            current = True
            continue
        if 'choose' in step:
            branch = step['choose'].get(str(_state(board, changes, point)), {})
            current = _apply_steps(row, changes, board, point, branch, trigger=False) or current
            continue
        target = point if step.get('here') else (step['x'], step['z'])
        if target not in board[2] or not 0 <= step.get('tag', 0) <= len(board[3]):
            raise ValueError('旧战棋事件目标无效')
        if 'warp' in step:
            row['pos'] = dict(x=target[0], z=target[1])
            _reveal(row['fog'], board, target)
            continue
        if 'branches' in step:
            branch = step['branches'].get(str(_state(board, changes, target)), {})
            current = _apply_steps(row, changes, board, point, branch, trigger=False) or current
            continue
        if 'tag' in step:
            _replace(row, changes, board, target, step['tag'])
            continue
        change = changes.get(target)
        if change is None:
            change = _change(row, changes, board, target, 0, board[2][target]['status'])
        if 'rotate' in step:
            change['rotation'] = (change['rotation'] + 60 * step['rotate']) % 360
        else:
            states = step['states']
            if not states:
                raise ValueError('旧战棋格子状态序列为空')
            index = states.index(change['state']) + 1 if change['state'] in states else 0
            change['state'] = states[index % len(states)]
    if 'box' in event:
        if point not in changes:
            _change(row, changes, board, point, 0, board[2][point]['status'])
        changes[point]['box'] = event['box']
    if trigger:
        _trigger_globals(row, changes, board)
    return current


def _finish_event(row: dict, changes: dict, board: tuple, point: tuple, event: dict) -> int:
    """同一事件的物品与地格同时生效, 需要战斗的事件延迟到首次获胜."""
    items = row['items']
    if 'item' in event:
        if event['amount'] <= 0:
            return 6603
        if _item_change(row, changes, board, event['item'], event['amount'], trigger=False):
            return 6603
    if 'debuff' in event:
        if str(event['debuff']) not in _rules()['debuffs']:
            return 6603
        if event['debuff'] not in row['artifacts']:
            row['artifacts'].append(event['debuff'])
    _apply_steps(row, changes, board, point, event)
    if 'damage' in event:
        row['hp'] = max(0, row['hp'] - event['damage'])
    if 'complete' in event:
        row['complete'] = True
    return 0


def _has_step(event: dict, key: str) -> bool:
    """读取解析后的分支步骤是否包含指定动作."""
    for step in event.get('steps', []):
        if key in step:
            return True
        for branch in step.get('choose', {}).values():
            if _has_step(branch, key):
                return True
        for branch in step.get('branches', {}).values():
            if _has_step(branch, key):
                return True
    return False


def _map_page(row: dict, board: tuple, cfg: dict) -> dict:
    """按旧协议投影地图和背包, 非雾图只传两维尺寸."""
    bag = dict(item=[dict(type=int(k), num=n) for k, n in sorted(row['items'].items(), key=lambda p: int(p[0])) if n],
               artifact=row['artifacts'])
    changes = [{k: c[k] for k in ('tag', 'pos', 'state', 'attribute', 'rotation')} for c in row['changes']]
    page = dict(pos=row['pos'], direction=row['direction'], bag=bag, hp_list=row['hp_list'], map=changes,
                is_viewed_log=False, is_fog=bool(cfg['is_fog']), fog=row['fog'] if cfg['is_fog'] else list(board[:2]))
    page['log'] = row.get('logs', [])
    page['event_list'] = [dict(id=int(key), progress=value) for key, value in sorted(row.get('events', {}).items())]
    once = {}
    for record in row.get('once', []):
        once.setdefault(record['once'], []).append(dict(pos=record['pos'], tag=record['tag']))
    page['event_info'] = [dict(event_id=event, pos_list=points) for event, points in sorted(once.items())]
    pending = row.get('pending', {})
    if pending.get('team'):
        page.update(teams_pos=pending['pos'], teams=pending['team'])
    if 2 in cfg['extra_gameplay']:
        page['extra_gameplay'] = dict(ocean_gameplay=dict(
            research_vessel_hp=row['hp'], detector_pos=row['detector'], boss_pos=row.get('boss', [])))
    return page


def _move(row: dict, changes: dict, board: tuple, path: list, before: list) -> int:
    """原地路径只确认交互准备, 实际移动逐格校验, 失败由外层丢弃副本."""
    if not path:
        return 6604
    if row['detector']:
        last = tuple(row['detector'])
        for i, point in enumerate(path):
            pos = _position(point)
            if pos not in board[2]:
                return 6602
            if i == 0 and pos == last:
                continue
            if (pos[0] - last[0], pos[1] - last[1]) not in _STEPS:
                return 6601
            cell, key = _cell(board, changes, pos)
            moves = _rules()['moves']
            if not moves.get(str(key), moves.get(str(cell['typeID']), 0)):
                return 6604
            last = pos
            _reveal(row['fog'], board, pos)
        row['detector'] = [last[0], last[1]]
        return 0
    if row['hp'] <= 0 or row.get('complete'):
        return 6603
    last = _position(row['pos'])
    for i, point in enumerate(path):
        pos = _position(point)
        if pos not in board[2]:
            return 6602
        if i == 0 and pos == last:
            if len(path) == 1:
                return 0
            continue
        step = pos[0] - last[0], pos[1] - last[1]
        if step not in _STEPS:
            return 6601
        _, key = _cell(board, changes, pos)
        event = {}
        if str(key) not in _rules()['walk']:
            event = _event(board, changes, pos)
            if _rules()['interact'].get(str(key)) != 2 or not event or event.get('stage') or event.get('box'):
                return 6604
        _reveal(row['fog'], board, pos)
        row.update(pos=point, direction=_STEPS.index(step))
        if event:
            code = _finish_event(row, changes, board, pos, event)
            if code:
                return code
        if event.get('debuff'):
            before.append((49011, dict(pos=point, tag=changes[pos]['tag'], event_id=10205, attribute=[event['debuff']])))
        stop = _advance(row, changes, board, pos, True)
        if _has_step(event, 'current'):
            _slide(row, changes, board)
            stop = True
        if stop or event.get('stop') or event.get('debuff') or _position(row['pos']) != pos:
            break
        if row['hp'] <= 0 or row.get('complete'):
            break
        last = pos
    row.pop('pending', None)
    return 0


def _slide(row: dict, changes: dict, board: tuple, direction: int | None = None) -> None:
    """沿洋流方向逐格滑行, 每格执行 second 事件并在阻挡处结算命中."""
    if row['hp'] <= 0 or row.get('complete'):
        return
    pos = _position(row['pos'])
    if direction is None:
        cell, _ = _cell(board, changes, pos)
        direction = (6 - int(cell.get('rotationY', 0)) // 60) % 6
    visited = set()
    for _ in range(board[0] * board[1] * 8):
        if (pos, direction) in visited or row['hp'] <= 0 or row.get('complete'):
            return
        visited.add((pos, direction))
        dx, dz = _STEPS[direction]
        target = pos[0] + dx, pos[1] + dz
        if target not in board[2]:
            return
        cell, key = _cell(board, changes, target)
        event = _extra(board, changes, target, 'second')
        moves = _rules()['moves']
        if not moves.get(str(key), moves.get(str(cell['typeID']), 0)):
            if event:
                _finish_event(row, changes, board, target, event)
            return
        row.update(pos=dict(x=target[0], z=target[1]), direction=direction)
        _reveal(row['fog'], board, target)
        pos = target
        if not event:
            continue
        code = _finish_event(row, changes, board, target, event)
        if code or event.get('stop') or row['hp'] <= 0 or row.get('complete'):
            return
        if _has_step(event, 'current'):
            new_cell, _ = _cell(board, changes, target)
            direction = (6 - int(new_cell.get('rotationY', 0)) // 60) % 6


def _fire(row: dict, changes: dict, board: tuple, cfg: dict) -> int:
    """从角色朝向发射一枚炮弹, 结算反射链和命中后的地图变化."""
    bullet = str(_BULLET)
    if 1 not in cfg['extra_gameplay'] or not 0 < row['items'].get(bullet, 0) <= 3:
        return 6603
    if row['hp'] <= 0 or row.get('complete'):
        return 6603
    pos = _position(row['pos'])
    direction = row['direction']
    visited = set()
    for _ in range(board[0] * board[1] * 8):
        if (pos, direction) in visited:
            break
        visited.add((pos, direction))
        dx, dz = _STEPS[direction]
        target = pos[0] + dx, pos[1] + dz
        if target not in board[2]:
            break
        cell, key = _cell(board, changes, target)
        moves = _rules()['moves'].get(str(key), _rules()['moves'].get(str(cell['typeID']), 0))
        event = _extra(board, changes, target, 'second')
        if not event:
            if moves:
                pos = target
                continue
            break
        if _finish_event(row, changes, board, target, event):
            return 6603
        if row.get('complete'):
            break
        reflection = next((step['reflect'] for step in event.get('steps', []) if 'reflect' in step), None)
        if reflection is None:
            break
        low, high = sorted(reflection)
        tile_dir = int(cell.get('rotationY', 0)) // 60
        combined = (direction + tile_dir) % 6
        if combined == low:
            direction = (high - tile_dir) % 6
        elif combined == high:
            direction = (low - tile_dir) % 6
        else:
            break
        pos = target
    if _item_change(row, changes, board, _BULLET, -1):
        return 6603
    return 0


def _choices(row: dict, point: tuple) -> list:
    """按已取得神器数读取稀有度权重, 同一格重连时稳定提供三个未获得的选项."""
    rules = _rules()
    weights = rules['weights'][min(len(row['artifacts']), len(rules['weights']) - 1)]
    pool = [(i, weights[rare-1]) for i, rare in rules['artifacts'] if i not in row['artifacts']]
    seed = point[0] + point[1] * 1000
    result = []
    for _ in range(3):
        if not pool:
            raise ValueError('可选神器不足')
        seed = (seed * 48271) % 2147483647
        total = sum(n for _, n in pool)
        target = seed % (total or len(pool))
        for index, (item, weight) in enumerate(pool):
            target -= weight if total else 1
            if target < 0:
                result.append(item)
                pool.pop(index)
                break
    return result


def _touch(user: dict, row: dict, changes: dict, board: tuple, request: dict) -> tuple:
    """处理相邻格事件, 宝箱按实际掉落库与格子变更一次提交."""
    point = _position(request['pos'])
    x, z = _position(row['pos'])
    if point not in board[2]:
        return 6602, [], []
    if request['type'] == 2:
        # 洋流在 49004 已结算完整滑行和阻挡格事件, 49006 type=2 只由客户端确认动画终点.
        if point != (x, z) and (point[0] - x, point[1] - z) not in _STEPS:
            return 6601, [], []
        if not _cell(board, changes, point)[0]['paramList']:
            return 6603, [], []
        return 0, [], []
    if (point[0] - x, point[1] - z) not in _STEPS:
        return 6601, [], []
    cell, key = _cell(board, changes, point)
    event = _event(board, changes, point)
    param = request.get('param', 0)
    if (request['type'] != 1 or _rules()['interact'].get(str(key)) != 1 or not event
            or param and not (event.get('choose') or event.get('purify'))):
        return 6603, [], []
    old = changes.get(point, dict(state=cell['status']))
    pending = row.pop('pending', None)
    if 'events' not in row and any('activate' in step or 'clear' in step for step in event.get('steps', [])):
        return 6603, [], []
    if event.get('push'):
        code = _push_stone(row, changes, board, point, event['push'])
        if not code:
            _advance(row, changes, board, point, False)
        return code, [], []
    if event.get('limit'):
        count = (old.get('attribute') or [0])[0]
        if count > event['limit']:
            return 6603, [], []
    tag = event.get('replace', 0)
    items = row['items']
    after = []
    if 'stage' in event:
        if event.get('charge') and items.get(str(_BULLET), 0) >= 3:
            return 6603, [], []
        # 仅同格同模板已完整获胜时允许跳过, 只执行地图联动.
        victory = dict(pos=request['pos'], tag=old.get('tag', 0), once=10207 if event.get('stages') else 10201)
        if request.get('param') == 0 and victory in row.get('once', []):
            code = _finish_event(row, changes, board, point, event)
            if not code:
                _advance(row, changes, board, point, False)
            return code, [], []
        if pending and pending['pos'] == request['pos'] and pending.get('index'):
            row['pending'] = pending
        else:
            row['pending'] = dict(pos=request['pos'], stage=event['stage'], tag=tag)
        return 0, [], []
    if 'purify' in event:
        if not param:
            return 0, [], []
        if str(param) not in _rules()['debuffs'] or param not in row['artifacts']:
            return 6608, [], []
        row['artifacts'].remove(param)
    if 'choose' in event:
        choices = _choices(row, point)
        if not param:
            change = _change(row, changes, board, point, old.get('tag', 0), old['state'])
            change['attribute'] = choices
            return 0, [(49011, dict(pos=request['pos'], tag=old.get('tag', 0), event_id=10202, attribute=choices))], []
        if old.get('attribute') != choices or param not in choices:
            return 6608, [], []
        row['artifacts'].append(param)
    if 'box' in event:
        if old.get('box') or not tag:
            return 6603, [], []
        _record(row, changes, point, 'once', event['box'])
        give_items(user, roll_drops(drop_config(event['drop']), 1))
        after = inventory_pushes(user)
    if 'cost' in event:
        key = str(event['cost'])
        if old['state'] or event['amount'] <= 0:
            return 6603, [], []
        if items.get(key, 0) < event['amount']:
            return 6607, [], []
        if _item_change(row, changes, board, event['cost'], -event['amount'], trigger=False):
            return 6603, [], []
    code = _finish_event(row, changes, board, point, event)
    if code:
        return code, [], []
    _advance(row, changes, board, point, False)
    if _has_step(event, 'current'):
        _slide(row, changes, board)
    if 'box' in event:
        _update_progress(row, int(user['legacy_chess']['active']), changes, board)
    return 0, [], after


def _switch_ship(row: dict, changes: dict, board: tuple, kind: int) -> int:
    """探测器放置在船尾的相邻格, 回收后恢复船只控制."""
    if kind == 1:
        if not row['detector']:
            return 6615
        row['detector'] = []
        return 0
    if kind != 2 or not row['hp']:
        return 6612
    if row['detector']:
        return 6614
    x, z = _position(row['pos'])
    dx, dz = _STEPS[(row['direction'] + 3) % 6]
    target = x + dx, z + dz
    if target not in board[2]:
        return 6612
    cell, key = _cell(board, changes, target)
    moves = _rules()['moves']
    if not moves.get(str(key), moves.get(str(cell['typeID']), 0)):
        return 6612
    row['detector'] = [target[0], target[1]]
    return 0


def _restart_chapter(chapters: dict, chapter: int) -> None:
    """结束本轮因果观测, 重建机关并继承已领宝箱, 日志及首次完成记录."""
    board = _board(chapter)
    previous, _ = _restore(chapters, chapter, board)
    fresh, fresh_changes = _restore({}, chapter, board)
    for change in previous['changes']:
        if change.get('box'):
            fresh['changes'].append(change)
            fresh_changes[_position(change['pos'])] = change
    for field in ('logs', 'once'):
        if field in previous:
            fresh[field] = previous[field]
    _update_progress(fresh, chapter, fresh_changes, board)
    chapters[str(chapter)] = fresh


def legacy_chess_request(user: dict, command: int, request: dict) -> tuple:
    """重进恢复当前进度, 只有明确结束探索才重置本轮地图."""
    state = user.setdefault('legacy_chess', dict(active=0, chapters={}))
    if not isinstance(state, dict) or not isinstance(state.get('chapters'), dict) or type(state.get('active')) is not int:
        raise ValueError('旧战棋存档无效')
    chapter = request['chapter_id'] if command == 49002 else state['active']
    if not chapter and command != 49002:
        return dict(result=6600), [], []
    levels = {r['id_level']: r for r in challenge_catalog()['chess']}
    cfg = levels.get(chapter)
    if not cfg:
        return dict(result=6605), [], []
    if state['active'] != chapter:
        old = state['chapters'].get(str(state['active']))
        if isinstance(old, dict):
            old.pop('pending', None)
    try:
        if command == 49008:
            if str(chapter) in _rules()['initial']:
                _restart_chapter(state['chapters'], chapter)
            else:
                state['chapters'].get(str(chapter), {}).pop('pending', None)
            state['active'] = 0
            return dict(result=0), [], [(49001, legacy_chess_page(user, levels.values()))]
        code = _locked(user, state['chapters'], cfg, levels)
        if code:
            return dict(result=code), [], []
        board = _board(chapter)
        row, changes = _restore(state['chapters'], chapter, board)
    except (AttributeError, TypeError, IndexError, KeyError, ValueError, OSError, ImportError):
        return dict(result=6610), [], []
    if command == 49002:
        state['active'] = chapter
        page = _map_page(row, board, cfg)
        if 'events' in row:
            _clear_group(row, 1)
        return dict(result=0, map_info=page), [], []
    if command == 49004:
        before = []
        code = _move(row, changes, board, request['path'], before)
        return dict(result=code), before, []
    elif command == 49006:
        code, before, after = _touch(user, row, changes, board, request)
        return dict(result=code), before, after
    elif command == 49014:
        return dict(result=0), [(49013, dict(hp_list=row['hp_list']))], []
    elif command == 49016:
        code = _fire(row, changes, board, cfg)
        return dict(result=code), [], []
    elif command == 49024:
        code = _switch_ship(row, changes, board, request['type']) if 2 in cfg['extra_gameplay'] else 6612
    else:
        raise ValueError('未知旧战棋请求')
    return dict(result=code), [], []


def _event_for_pending(state: dict, chapter: int, pending: dict) -> dict:
    """从已校验的地图还原本次开战的事件."""
    board = _board(chapter)
    _, changes = _restore(state['chapters'], chapter, board)
    return _event(board, changes, _position(pending['pos']))


def bind_chess_battle(user: dict, battle: dict) -> None:
    """已有地图时将本次开战和触发格绑定, 独立关卡沿用原有入口."""
    state = user.get('legacy_chess', {})
    chapter = state.get('active')
    if not chapter:
        return
    pending = state['chapters'][str(chapter)].get('pending')
    if not pending or pending['stage'] != battle['common']['dest'] or battle['common'].get('battle_times', 1) > 1:
        raise ValueError('战棋关卡与触发格不符')
    battle['chess_chapter'] = chapter
    pending['battle'] = battle['id']
    common = battle['common']
    if _event_for_pending(state, chapter, pending).get('stages'):
        mimirs = common.get('mimir_info', [])
        if isinstance(mimirs, dict):
            mimirs = [mimirs]
        chips = [chip for mimir in mimirs for chip in mimir.get('chip_list', [])]
        pending['team'] = dict(id=pending.get('index', 0) + 1, hero_list=common['hero_list'],
                               ai_chip_list=chips,
                               cooperate_unique_skill_id=common.get('cooperate_unique_skill_id', 0))


def _battle_health(row: dict, common: dict, characters: list) -> None:
    """原生战报按实际出战角色更新万分比, 保留未上报角色及无血量的旧战报."""
    from .battle_data import _resolve_battle_hero_id
    from .neural_matrix import report_hero

    expected = {_resolve_battle_hero_id(h['hero_id'], h['hero_type'])
                for h in common['hero_list'] if h['hero_id']}
    health = {h['id']: h for h in row['hp_list']}
    reported = set()
    for character in characters:
        if not isinstance(character, dict):
            raise ValueError('战棋战报角色无效')
        current, maximum = character.get('2', 0), character.get('3', 0)
        if type(current) is not int or type(maximum) is not int:
            raise ValueError('战棋战报生命值无效')
        if current == maximum == 0:
            continue
        if (not _uint(character.get('1')) or not character['1']
                or not 0 <= current <= maximum < 2**63 or not maximum):
            raise ValueError('战棋战报生命值无效')
        hero = report_hero(character['1'])
        if hero not in expected or hero in reported:
            raise ValueError('战棋战报角色与出战队伍不一致')
        reported.add(hero)
        if hero not in health:
            health[hero] = dict(id=hero)
            row['hp_list'].append(health[hero])
        health[hero]['hp'] = current * 10000 // maximum


def settle_chess_battle(user: dict, battle: dict, result: int, info: dict) -> None:
    """只结算同一章节同一场战斗, 失败保留原怪物格."""
    state = user.get('legacy_chess', {})
    chapter = battle['chess_chapter']
    row = state.get('chapters', {}).get(str(chapter), {})
    pending = row.get('pending')
    if (state.get('active') != chapter or not pending or pending.get('battle') != battle['id']
            or pending['stage'] != battle['common']['dest']):
        raise ValueError('战棋战斗状态已改变')
    board = _board(chapter)
    try:
        row, changes = _restore(state['chapters'], chapter, board)
    except (AttributeError, TypeError, IndexError, KeyError) as error:
        raise ValueError('战棋战斗记录无效') from error
    point = _position(pending['pos'])
    event = _event(board, changes, point)
    if result in (1, 2):
        if info.get('characters'):
            _battle_health(row, battle['common'], info['characters'])
        for target, cell in sorted(board[2].items(), key=lambda item: (item[0][1], item[0][0])):
            if cell['typeID'] == 11201 and _event(board, changes, target).get('limit'):
                change = changes.get(target) or _replace(row, changes, board, target, 0)
                change['attribute'] = [(change['attribute'] or [0])[0] + 1]
    if result == 1:
        stages = event.get('stages', [])
        index = pending.get('index', 0) + 1
        if index < len(stages):
            pending.update(index=index, stage=stages[index])
            pending.pop('battle')
            if 'team' in pending:
                pending['team']['result'] = result
            return
        _record(row, changes, point, 'once', 10207 if stages else 10201)
        if _finish_event(row, changes, board, point, event):
            raise ValueError('战棋战斗事件无效')
        _advance(row, changes, board, point, False)
    del row['pending']
