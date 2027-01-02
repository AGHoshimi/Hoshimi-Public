"""湛蓝渔获的结算、图鉴、积分奖和本机好友赠鱼。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .friends import friend_ids
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .local_social import public_profile
from .resident_catalog import resident_rows
from .resident_points import activity_point_claims, point_reward_history, point_reward_index
from .server_clock import business_day
from .user_storage import get_user_manager

_ACTIVITY = 71271
_COIN = 54003
_MAX = 0xffffffff
_RARE_WEIGHTS = {1: 70, 2: 25, 3: 5}


@lru_cache(maxsize=1)
def _rules() -> dict:
    """只使用配置了长度和价格的稀有鱼，排除占位条目。"""
    rules = read_client_data("""(function()
        local settings=require('GameSetting')
        return {score=settings.activity_fishing_money_max.value[1],
            treasure=settings.activity_fishing_fish_max.value[1],
            presents=settings.activity_fishing_present_max.value[1]}
    end)()""")
    rules['fish'] = {row['id']: row for row in resident_rows('RareFishCfg')
                     if row['rare'] > 0 and row['price'] > 0 and len(row['size']) == 2}
    rules['fish_by_rare'] = {
        rare: tuple(sorted(fish_id for fish_id, row in rules['fish'].items() if row['rare'] == rare))
        for rare in _RARE_WEIGHTS}
    rules['groups'] = {row['id']: row for row in resident_rows('ActivitySummerFishGroupCfg')}
    return rules


def _draw_fish(rng=None) -> tuple[int, int]:
    """按 1/2/3 级稀有类别 70:25:5 抽取鱼种, 类别内鱼种和长度均等概率."""
    rules = _rules()
    categories = [(rare, _RARE_WEIGHTS[rare], fish)
                  for rare, fish in rules['fish_by_rare'].items() if fish]
    if not categories:
        raise ValueError('稀有鱼配置为空')
    total_weight = sum(weight for _, weight, _ in categories)
    roll = (rng or random).randrange(total_weight)
    for _, weight, fish_ids in categories:
        if roll < weight:
            fish = (rng or random).choice(fish_ids)
            return fish, (rng or random).randint(*rules['fish'][fish]['size'])
        roll -= weight
    raise ValueError('稀有鱼类别权重无效')


def _start(activities: list[dict], now: int) -> int | None:
    """与活动页共用开放窗口，商城另按鱼种检查开售偏移。"""
    for row in activities:
        if (row['activity_id'] == _ACTIVITY and row.get('template') == 129 and row.get('state') == 1
                and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)):
            return row.get('start_time', now - 7 * 86400)
    return None


def _number(value, maximum: int = _MAX) -> bool:
    """存档计数必须是范围内的整数。"""
    return type(value) is int and 0 <= value <= maximum


def _check_ids(ids: list, choices: dict) -> None:
    """拒绝无效、重复的需求或领奖清单。"""
    if (not isinstance(ids, list) or any(not _number(key) or key not in choices for key in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('渔获列表无效')


def _valid_size(fish: int, length: int) -> bool:
    """鱼种和长度均须命中客户端图鉴。"""
    if not _number(fish) or fish not in _rules()['fish'] or not _number(length):
        return False
    low, high = _rules()['fish'][fish]['size']
    return low <= length <= high


def _read(user: dict, day: int) -> dict:
    """恢复账号进度，跨日只重置得分和宝箱限额，赠送记录同时用于收件和限次。"""
    raw = user.get('fishing', {})
    if not isinstance(raw, dict):
        raise ValueError('渔获存档无效')
    state = {'day': day, 'score': 0, 'today_total_score': 0, 'today_treasure_num': 0,
             'fish_info': [], 'request_info': [], 'received_award_list': [], 'received_constitute_list': [],
             'sent': [], 'received': [], **raw}
    rules = _rules()
    if (not _number(state['day'], day) or not _number(state['score'])
            or not _number(state['today_total_score'], min(state['score'], rules['score']))
            or not _number(state['today_treasure_num'], rules['treasure'])):
        raise ValueError('渔获累计值无效')
    for key in ('fish_info', 'sent', 'received'):
        if not isinstance(state[key], list) or any(not isinstance(row, dict) for row in state[key]):
            raise ValueError('渔获记录无效')
    _check_ids(state['request_info'], rules['fish'])
    if len(state['request_info']) > 3:
        raise ValueError('求鱼超过三种')
    _check_ids(state['received_constitute_list'], rules['groups'])
    _check_ids(state['received_award_list'], point_reward_index())
    for award in state['received_award_list']:
        tier = point_reward_index()[award]
        if tier['activity_id'] != _ACTIVITY or tier['need'] > state['score']:
            raise ValueError('渔获领奖记录无效')
    seen = set()
    for row in state['fish_info']:
        if (not _valid_size(row.get('id'), row.get('length')) or not _number(row.get('num'))
                or row['id'] in seen):
            raise ValueError('鱼种或长度无效')
        seen.add(row['id'])
    for key in ('sent', 'received'):
        seen = set()
        for row in state[key]:
            uid, stamp = row.get('uid'), row.get('timestamp')
            if (not _number(uid, 2**63 - 1) or not uid or uid == user['uid'] or not _number(stamp)
                    or not stamp or (uid, stamp) in seen or key == 'sent'
                    and not _valid_size(row.get('fish_id'), row.get('length'))):
                raise ValueError('赠鱼记录无效')
            seen.add((uid, stamp))
    if state['day'] != day:
        state.update(day=day, today_total_score=0, today_treasure_num=0)
    return state


def _counts(state: dict) -> dict[int, int]:
    """按业务日和收件人统计当日赠送次数。"""
    counts = {}
    for gift in state['sent']:
        if business_day(gift['timestamp']) == state['day']:
            uid = gift['uid']
            counts[uid] = counts.get(uid, 0) + 1
    return counts


def _legacy_claims(user: dict) -> tuple[list[int], bool]:
    """旧版通用积分记录只参与展示和防重，不覆盖本活动的得分与领奖记录。"""
    resident = user.get('resident', {})
    if not isinstance(resident, dict):
        return [], False
    history, valid = point_reward_history(resident.get('point_rewards', []))
    return activity_point_claims(history, _ACTIVITY), valid


def fishing_pushes(user: dict, activities: list[dict], daily: bool = False) -> list:
    """登录和跨日恢复捕获、需求与领奖状态，不下发赠送流水。"""
    now = int(time.time())
    if _start(activities, now) is None:
        return []
    day = business_day(now)
    raw = user.get('fishing', {})
    if daily and (not isinstance(raw, dict) or raw.get('day', day) == day):
        return []
    try:
        state = _read(user, day)
    except ValueError:
        return []
    if raw.get('day', day) != day:
        user['fishing'] = state
    info = {key: state[key] for key in ('score', 'today_total_score', 'today_treasure_num', 'fish_info',
                                        'request_info', 'received_award_list', 'received_constitute_list')}
    legacy, _ = _legacy_claims(user)
    info['received_award_list'] = list(dict.fromkeys(state['received_award_list'] + legacy))
    info.update(activity_id=_ACTIVITY, send_present_list=[
        {'id': uid, 'num': count} for uid, count in sorted(_counts(state).items())])
    return [(60001, {'info': info})]


def _add(state: dict, fish: int, count: int, length: int) -> dict:
    """返回变更后的持有数和历史最大长度，数量归零仍保留图鉴。"""
    row = next((entry for entry in state['fish_info'] if entry['id'] == fish), None)
    if row is None:
        row = {'id': fish, 'num': 0, 'length': length}
        state['fish_info'].append(row)
    if not 0 <= row['num'] + count <= _MAX:
        raise ValueError('渔获数量不足或溢出')
    row.update(num=row['num'] + count, length=max(row['length'], length))
    return dict(row)


def _friend(user: dict, uid: int, day: int) -> tuple[dict, dict]:
    """调用方筛选可见好友后，只读加载对方已提交的渔获记录。"""
    peer = get_user_manager().read_social_user(uid)
    if not peer or uid == user['uid']:
        raise ValueError('赠鱼对象无效')
    return peer, _read(peer, day)


def _pending(state: dict, peer: dict, receiver: int, sender: int) -> list:
    """用发送者和秒级时间戳匹配未领取赠鱼。"""
    taken = {row['timestamp'] for row in state['received'] if row['uid'] == sender}
    return [row for row in peer['sent'] if row['uid'] == receiver and row['timestamp'] not in taken]


def fishing_query(user: dict, command: int, request: dict) -> dict:
    """只读查询当前好友需求或待收礼物，单个异常好友不影响其他人。"""
    now = int(time.time())
    if request['activity_id'] != _ACTIVITY or _start(build_available_activities(), now) is None:
        raise ValueError('湛蓝渔获未开放')
    state = _read(user, business_day(now))
    rows = []
    for uid in sorted(friend_ids(user)):
        try:
            peer, other = _friend(user, uid, state['day'])
        except ValueError:
            continue
        if command == 60016:
            rows.append({'id': uid, 'need_list': other['request_info']})
        else:
            profile = public_profile(peer)
            for gift in _pending(state, other, user['uid'], uid):
                rows.append({'timestamp': gift['timestamp'], 'giver_id': uid, 'giver_icon': profile['icon'],
                             'giver_nick': profile['nick'], 'fish_id': gift['fish_id']})
    if command == 60016:
        return {'result': 0, 'friend_need_list': rows}
    rows.sort(key=lambda row: (row['timestamp'], row['giver_id']))
    return {'result': 0, 'fish_receive': rows}


def _transfer(user: dict, state: dict, command: int, request: dict, now: int) -> dict:
    """发件只扣发送者，收件只写收件人，单账号原子提交即可防止重领。"""
    uid = request['receiver_id' if command == 60010 else 'sender_id']
    if uid not in friend_ids(user):
        raise ValueError('只能与好友互赠')
    _, other = _friend(user, uid, state['day'])
    if command == 60010:
        row = next((entry for entry in state['fish_info'] if entry['id'] == request['fish_id']), None)
        if (not row or not row['num'] or _counts(state).get(uid, 0) >= _rules()['presents']
                or any(gift['uid'] == uid and gift['timestamp'] == now for gift in state['sent'])):
            raise ValueError('赠鱼数量不足、达到上限或同秒重复')
        row['num'] -= 1
        state['sent'].append({'uid': uid, 'timestamp': now, 'fish_id': row['id'], 'length': row['length']})
        return {'result': 0}
    for gift in _pending(state, other, user['uid'], uid):
        if gift['timestamp'] == request['timestamp']:
            row = _add(state, gift['fish_id'], 1, gift['length'])
            state['received'].append({'uid': uid, 'timestamp': gift['timestamp']})
            return {'result': 0, 'fish_info': [row]}
    raise ValueError('赠鱼不存在或已收取')


def fishing_request(user: dict, command: int, request: dict, rng=None) -> tuple[dict, list]:
    """结算、兑换、赠送和领奖共用副本事务，积分与可花费余额分别维护。"""
    now = int(time.time())
    start = _start(build_available_activities(), now)
    if start is None or request['activity_id'] != _ACTIVITY:
        raise ValueError('湛蓝渔获未开放')
    state = _read(user, business_day(now))
    user['fishing'] = state
    rules = _rules()
    result = {'result': 0}
    if command == 60002:
        info = request['info']
        points = min(info['score'], rules['score'] - state['today_total_score'])
        catches = min(info['treasure'], rules['treasure'] - state['today_treasure_num'])
        if state['score'] + points > _MAX:
            raise ValueError('渔获积分溢出')
        state['today_total_score'] += points
        state['today_treasure_num'] += catches
        state['score'] += points
        result.update(result_score=points, fish_info=[])
        for _ in range(catches):
            fish, length = _draw_fish(rng)
            result['fish_info'].append(_add(state, fish, 1, length))
        if not points:
            return result, []
        give_items(user, [{'id': _COIN, 'num': points}])
    elif command == 60004:
        ids = request.get('request_info', [])
        _check_ids(ids, rules['fish'])
        if len(ids) > 3:
            raise ValueError('求鱼超过三种')
        state['request_info'] = list(ids)
        return result, []
    elif command in (60008, 60010):
        return _transfer(user, state, command, request, now), []
    elif command == 60012:
        key = request['award_id']
        tier = point_reward_index().get(key)
        legacy, valid = _legacy_claims(user)
        if (not valid or not tier or tier['activity_id'] != _ACTIVITY or state['score'] < tier['need']
                or key in state['received_award_list'] or key in legacy):
            raise ValueError('渔获积分不足或已领取')
        result['reward_list'] = give_items(user, [{'id': item, 'num': num} for item, num in tier['reward_item_list']])
        state['received_award_list'].append(key)
    elif command == 60014:
        key = request['constitute_id']
        group = rules['groups'].get(key)
        if not group or key in state['received_constitute_list']:
            raise ValueError('渔获组合无效或已领取')
        for fish in group['group'][0]:
            _add(state, fish, -1, 0)
        give_items(user, [{'id': item, 'num': num} for item, num in group['reward_item_list']])
        state['received_constitute_list'].append(key)
    elif command == 60018:
        fish, count = request['goods_id'], request['num']
        cfg = rules['fish'].get(fish)
        if not cfg or now < start + cfg['open_time'] or not 0 < count <= 2_000_000_000 // cfg['price']:
            raise ValueError('兑换数量或开售时间无效')
        spend_items(user, [{'id': _COIN, 'num': cfg['price'] * count}])
        result['info'] = [_add(state, fish, count, (rng or random).randint(*cfg['size']))]
    else:
        raise ValueError('未知渔获操作')
    return result, inventory_pushes(user)
