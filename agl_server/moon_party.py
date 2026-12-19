"""合匠月团第二阶段的宴会、来访统计和相聚之邀频道。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .friends import friend_book, friend_lists
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .local_social import local_users, public_profile
from .server_clock import business_day
from .task_progress import advance_activity_task

PARTY = 192272


@lru_cache(maxsize=1)
def _rules() -> dict:
    """读取开宴、分享、刷新限制和拜访礼。"""
    return read_client_data("""(function()
        local cfg=require('GameSetting')
        local items=require('ItemCfg')
        local result={cakes={},cost=cfg.activity_mid_autumn_party_consume_1.value[1],
            visits=cfg.activity_mid_autumn_party_consume_2.value[1],
            limit=cfg.activity_mid_autumn_present_limit.value[1],
            size=cfg.activity_mid_autumn_party_list_num.value[1],
            share_interval=cfg.activity_mid_autumn_party_share_interval.value[1],
            share_length=cfg.club_share_max.value[1],
            share_level=require('ChatToggleCfg')[1001].open_condition[1][2],
            interval=cfg.activity_mid_autumn_party_list_refresh_interval.value[1]}
        local gifts=cfg.activity_mid_autumn_present_reward.value
        assert(#gifts==1)
        result.gift=gifts[1][2]
        for _,id in ipairs(items.get_id_list_by_sub_type[621]) do
            if items[id].time[2][1]==192273 then table.insert(result.cakes,id) end
        end
        return result
    end)()""")


def _schedule(activities: list[dict], now: int) -> tuple[bool, bool]:
    """核对主活动与宴会阶段，单独判断宴会任务的开放状态。"""
    active = {row['activity_id']: row['template'] for row in activities
              if row['activity_id'] in (192273, PARTY, 190047) and row['state'] == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    return active.get(192273) == 227 and active.get(PARTY) == 233, active.get(190047) == 4


def _state(user: dict, day: int) -> dict:
    """换日只保留累计开宴次数和去重房主，要求已领拜访礼具有当天拜访记录。"""
    raw = user.get('moon_party', {})
    if not isinstance(raw, dict):
        raise ValueError('宴会存档无效')
    state = {'day': day, 'opened': 0, 'hosts': [], 'open_type': 0, 'open_time': 0,
             'visits': [], 'claimed': [], 'refresh': 0, **raw}
    for field in ('day', 'opened', 'open_type', 'open_time', 'refresh'):
        if type(state[field]) is not int or not 0 <= state[field] <= 0xffffffff:
            raise ValueError('宴会计数无效')
    if state['day'] > day or state['open_type'] > 2 or bool(state['open_type']) != bool(state['open_time']):
        raise ValueError('宴会日期或类型无效')
    for field in ('hosts', 'visits', 'claimed'):
        ids = state[field]
        if (not isinstance(ids, list) or any(type(uid) is not int or not 0 < uid < 2**63 or uid == user['uid'] for uid in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('宴会玩家记录无效')
    if not set(state['claimed']) <= set(state['visits']) <= set(state['hosts']):
        raise ValueError('宴会拜访记录不一致')
    if state['day'] != day:
        state.update(day=day, open_type=0, open_time=0, visits=[], claimed=[], refresh=0)
        state.pop('share', None)
    return state


def _parties(user: dict, state: dict) -> tuple[dict, dict, dict]:
    """从访客本人存档统计人数，避免一次拜访分别写入两个账号。"""
    book = friend_book()
    own = friend_lists(book, user)
    parties = {}
    visitors = {}
    for peer in local_users(user):
        uid = peer['uid']
        if uid == user['uid']:
            record = state
        else:
            if 'moon_party' not in peer:
                continue
            try:
                record = _state(peer, state['day'])
            except ValueError:
                continue
        for host in record['visits']:
            visitors[host] = visitors.get(host, 0) + 1
        if (record['open_type'] and uid != user['uid'] and uid not in own['blacklist']
                and user['uid'] not in friend_lists(book, peer)['blacklist']):
            parties[uid] = record
    return parties, visitors, own['friends']


def _share_text(content: str) -> bool:
    """按客户端 textLimit 统计中日韩字符和全角符号，拒绝空白或控制字符。"""
    if not isinstance(content, str) or not content.strip():
        return False
    wide = ((0x1100, 0x11cf), (0x2000, 0x206f), (0x3000, 0x303f), (0x3041, 0x30ff),
            (0x3130, 0x318f), (0x31f0, 0x31ff), (0x4e00, 0x9fa5), (0xac00, 0xd7af), (0xff00, 0xffef))
    limit = _rules()['share_length']
    for char in content:
        code = ord(char)
        limit -= 2 if any(low <= code <= high for low, high in wide) else 1
        if limit < 0 or code < 32 or 127 <= code <= 159:
            return False
    return True


def _require_channel(user: dict, request: dict, now: int) -> None:
    """仅对已开放且达到频道等级的本地账号提供相聚之邀。"""
    if (request['channel_type'] != 1001 or not _schedule(build_available_activities(), now)[0]
            or user.get('level', 1) < _rules()['share_level']):
        raise ValueError('相聚之邀频道未开放')


def moon_party_share(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """每个房主只保留一条当日邀请，跳转必须指向发送者本人。"""
    now = int(time.time())
    _require_channel(user, request, now)
    state = _state(user, business_day(now))
    if (not state['open_type'] or state['open_time'] > now or request['type'] != 6
            or request.get('jump_link') != f"20014_{user['uid']}" or not _share_text(request['content'])):
        raise ValueError('宴会邀请无效')
    previous = state.get('share', {})
    stamp = previous.get('timestamp') if isinstance(previous, dict) else None
    if 'share' in state and (type(stamp) is not int or stamp < 0):
        raise ValueError('宴会邀请存档无效')
    if stamp is not None and now - stamp < _rules()['share_interval']:
        raise ValueError('宴会分享过快')
    state['share'] = {'content': request['content'], 'timestamp': now}
    user['moon_party'] = state
    return {'result': 0}, []


def moon_party_messages(user: dict, request: dict) -> dict:
    """客户端每次刷新重建整页，按发布时间返回双向可见的当天开宴邀请。"""
    now = int(time.time())
    _require_channel(user, request, now)
    day = business_day(now)
    book = friend_book()
    blocked = friend_lists(book, user)['blacklist']
    messages = []
    for peer in local_users(user):
        uid = peer['uid']
        raw = peer.get('moon_party')
        if not isinstance(raw, dict) or 'share' not in raw or uid in blocked:
            continue
        if user['uid'] in friend_lists(book, peer)['blacklist']:
            continue
        try:
            state = _state(peer, day)
        except ValueError:
            continue
        share = state.get('share')
        if not state['open_type'] or not isinstance(share, dict):
            continue
        stamp = share.get('timestamp')
        if (type(stamp) is not int or not state['open_time'] <= stamp <= now
                or business_day(stamp) != day or not _share_text(share.get('content'))):
            continue
        messages.append({'room_id': 1, 'msg': {
            'id': uid, 'msg_id': uid, 'type': 6, 'content': share['content'], 'timestamp': stamp,
            'user_profile_base': public_profile(peer), 'jump_link': f'20014_{uid}',
            'chat_bubble': peer.get('profile', {}).get('chat_bubble', 9001), 'ip_location': '本地'}})
    messages.sort(key=lambda entry: (entry['msg']['timestamp'], entry['msg']['id']))
    return {'result': 0, 'msg_list': messages[-50:]}


def _banquet(state: dict, count: int) -> dict:
    """返回今日开宴方式、起始时间和独立来访人数。"""
    return {'open_type': state['open_type'], 'open_time': state['open_time'], 'visit_num': count}


def _info(uid: int, state: dict) -> dict:
    """客户端用 is_visit 判断是否已领礼，未领奖的拜访另列。"""
    return {'user_id': uid, 'is_visit': int(uid in state['claimed'])}


def moon_party_pushes(user: dict, activities: list[dict], daily: bool = False) -> list[tuple]:
    """登录还原宴会和好友，实际换日时先重置客户端再恢复当天列表。"""
    now = int(time.time())
    if not _schedule(activities, now)[0]:
        return []
    try:
        state = _state(user, business_day(now))
    except ValueError:
        return []
    if daily and user.get('moon_party', {}).get('day') == state['day']:
        return []
    parties, visitors, friends = _parties(user, state)
    rows = [_info(uid, state) for uid in parties if uid in friends]
    pending = [uid for uid in state['visits'] if uid not in state['claimed']]
    pushes = []
    if daily:
        user['moon_party'] = state
        pushes.append((72111, {'activity_id': PARTY}))
    pushes.append((72101, {'activity_id': PARTY, 'banquet': _banquet(state, visitors.get(user['uid'], 0)),
                           'friend_list': rows, 'visit_list': pending, 'visit_reward_num': len(state['claimed'])}))
    return pushes


def _open(user: dict, state: dict, plan: int, now: int) -> None:
    """按物品编号依次扣除可用月饼，或校验当天不同房主数。"""
    rules = _rules()
    if state['open_type'] or plan not in (1, 2):
        raise ValueError('今日已开宴或方式无效')
    if plan == 1:
        costs = []
        left = rules['cost']
        for item in rules['cakes']:
            count = user.get('materials', {}).get(str(item), 0)
            if type(count) is not int or count < 0:
                raise ValueError('月饼库存无效')
            if count:
                num = min(left, count)
                costs.append({'id': item, 'num': num})
                left -= num
                if not left:
                    break
        if left:
            raise ValueError('月饼不足')
        spend_items(user, costs)
    elif len(state['visits']) < rules['visits']:
        raise ValueError('当日拜访人数不足')
    state.update(open_type=plan, open_time=now, opened=state['opened'] + 1)


def _tasks(user: dict, state: dict) -> bool:
    """每日开宴计一次，全期按开宴天数和不同房主数推进。"""
    from .gameplay_data import client_catalog
    tasks = user.setdefault('tasks', {})
    changed = False
    for task in client_catalog()['tasks']:
        if task['activity_id'] != 190047 or task['condition'] not in (16105, 16106):
            continue
        value = len(state['hosts']) if task['condition'] == 16106 else state['opened']
        if task['type'] == 3001:
            value = int(bool(state['open_type']))
        changed |= advance_activity_task(tasks, task['id'], min(task['need'], value))
    return changed


def moon_party_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """处理开宴、推荐、拜访和领取，重访同一宴会不重复计数。"""
    now = int(time.time())
    active, tasks = _schedule(build_available_activities(), now)
    if not active or request['activity_id'] != PARTY:
        raise ValueError('宴会未开放')
    state = _state(user, business_day(now))
    result = {'result': 0}
    pushes = []
    if command == 72102:
        _open(user, state, request['open_type'], now)
        if request['open_type'] == 1:
            pushes = inventory_pushes(user)
    else:
        parties, visitors, _ = _parties(user, state)
        if command == 72104:
            if state['refresh'] and now - state['refresh'] < _rules()['interval']:
                raise ValueError('宴会刷新过快')
            state['refresh'] = now
            ids = sorted(parties, key=lambda uid: uid in state['claimed'])
            result.update(timestamp=now, recommend_list=[_info(uid, state) for uid in ids[:_rules()['size']]])
        else:
            uid = request['user_id']
            if uid not in parties:
                raise ValueError('宴会不可用')
            if command == 72112:
                result['user_info'] = _info(uid, state)
            elif command == 72106:
                count = visitors.get(uid, 0)
                if uid not in state['visits']:
                    state['visits'].append(uid)
                    count += 1
                if uid not in state['hosts']:
                    state['hosts'].append(uid)
                result['banquet'] = _banquet(parties[uid], count)
            else:
                if uid not in state['visits'] or uid in state['claimed'] or len(state['claimed']) >= _rules()['limit']:
                    raise ValueError('拜访礼不可领取')
                key, num = _rules()['gift']
                result['item_list'] = give_items(user, [{'id': key, 'num': num}])
                state['claimed'].append(uid)
                pushes = inventory_pushes(user)
    user['moon_party'] = state
    if tasks and command in (72102, 72106) and _tasks(user, state):
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return result, pushes
