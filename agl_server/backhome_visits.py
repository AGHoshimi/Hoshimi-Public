"""本机玩家互访、房间展示、点赞和访客礼物。"""

from copy import deepcopy
import time

from .backhome_catalog import backhome_catalog
from .backhome_data import backhome_state
from .backhome_rooms import layout_counts, owned_room
from .battle_rewards import grant_rewards
from .friends import friend_ids
from .local_social import local_user, local_users, public_profile, public_user
from .server_clock import business_day

VISIT_COMMANDS = {39048, 58050, 58052, 58054, 58056, 58058, 58060, 58148}


def home_week() -> int:
    """访客礼物按北京时间周一的业务日刷新。"""
    return (business_day(int(time.time())) + 3) // 7


def incoming_visits(user: dict, accounts: list[dict]) -> list[dict]:
    """从本次请求的账号副本汇总来访记录，按时间和账号排序。"""
    result = []
    for other in accounts:
        if other['uid'] == user['uid']:
            continue
        for visit in other.get('backhome', {}).get('visits', []):
            if visit['user_id'] == user['uid']:
                result.append({'key': str(other['uid']) + ':' + str(visit['day']),
                    'user_id': other['uid'], 'day': visit['day'], 'timestamp': visit['timestamp'],
                    'hero_id': visit['hero_id'], 'profile_base': public_profile(other)})
    return sorted(result, key=lambda r: (r['timestamp'], r['user_id']))


def room_social_counts(user: dict, room_id: int, accounts: list[dict], visits: list[dict]) -> dict:
    """在同一批账号和来访记录上计算点赞和访问次数。"""
    prefix = str(user['uid']) + ':' + str(room_id) + ':'
    likes = sum(1 for other in accounts if other['uid'] != user['uid']
                for key in other.get('backhome', {}).get('likes', {}) if key.startswith(prefix))
    return {'liked_num': likes, 'be_visited_num': len(visits)}


def _recent_visitors(visits: list[dict]) -> list[dict]:
    """按展示上限投影最近访客，查看他人房间无需读取其领奖信息。"""
    count = backhome_catalog()['settings']['dorm_be_visited_show_limit'][0]
    return [{'nick': r['profile_base']['nick'], 'hero_id': r['hero_id']} for r in visits[-count:]]


def visit_status(user: dict, visits: list[dict] | None = None) -> dict:
    """用最新领取状态计算访客红点，领奖推送复用请求内的访客列表。"""
    state = backhome_state(user)
    if visits is None:
        visits = incoming_visits(user, local_users(user))
    week = home_week()
    claimed = {r['key'] for r in state['claimed_visits']}
    received = sum(r['week'] == week for r in state['claimed_visits'])
    limit = backhome_catalog()['settings']['dorm_visit_gift_week_num'][0]
    available = any((r['day'] + 3) // 7 == week and r['key'] not in claimed for r in visits)
    return {'visited_user_list': _recent_visitors(visits), 'is_have_gift': available and received < limit,
            'received_be_visited_gift_num': received}


def exhibit_room(user: dict) -> dict:
    """只展示目标账号实际拥有并选中的房间。"""
    state = backhome_state(user)
    return owned_room(user, state['exhibition_id'])


def _exhibit_ids(state: dict, room: dict, legacy: bool = False) -> list[int]:
    """按入住档案顺序返回旧版角色号或新版展示皮肤号。"""
    heroes = (state['heroes'][str(aid)]['hero_id'] for aid in room['archives_id'])
    if legacy:
        return list(heroes)
    return [next((s['skin_id'] for s in state['hero_setting'] if s['hero_id'] == hero), hero) for hero in heroes]


def exhibit_brief(user: dict, accounts: list[dict], legacy: bool = False) -> dict:
    """按协议版本投影公开名片与房间，旧版不查询互动统计。"""
    state, room = backhome_state(user), exhibit_room(user)
    furniture_num = sum(layout_counts(room['layout']['furniture_pos_list']).values())
    if legacy:
        profile = public_profile(user)
        return {'user_id': user['uid'], 'nick': profile['nick'], 'level': user.get('level', 1), 'icon': profile['icon'],
                'architecture_id': room['id'], 'hero_id_list': _exhibit_ids(state, room, True), 'furniture_num': furniture_num}
    stats = room_social_counts(user, room['id'], accounts, incoming_visits(user, accounts))
    return {**public_user(user), 'architecture_id': room['id'], 'skin_id_list': _exhibit_ids(state, room),
        'furniture_num': furniture_num,
        'liked_num': stats['liked_num'], 'visited_num': stats['be_visited_num'],
        'picture_link': state.get('picture_link', ''), 'liked_timestamp': 0}


def claim_visit_gifts(user: dict, visits: list[dict]) -> dict:
    """按来访顺序发放本周剩余礼物，重复的访客日期键只计一次。"""
    state = backhome_state(user)
    week = home_week()
    claimed = {r['key'] for r in state['claimed_visits']}
    limit = backhome_catalog()['settings']['dorm_visit_gift_week_num'][0]
    remaining = limit - sum(r['week'] == week for r in state['claimed_visits'])
    result = []
    for visit in visits:
        if remaining <= 0:
            break
        if (visit['day'] + 3) // 7 != week or visit['key'] in claimed:
            continue
        pool = backhome_catalog()['settings']['dorm_visit_gift_rand']
        rewards = [{'id': i, 'num': n} for i, n in pool[(visit['user_id'] + visit['day']) % len(pool)]]
        grant_rewards(user, rewards)
        result.append({'user_id': visit['user_id'], 'profile_base': visit['profile_base'], 'reward_list': rewards})
        state['claimed_visits'].append({'key': visit['key'], 'week': week})
        claimed.add(visit['key'])
        remaining -= 1
    return {'result': 0, 'be_visited_reward_list': result}


def record_home_visit(user: dict, target: dict) -> None:
    """核对展示房间并按房主和业务日去重，每日首次访问记录看板角色。"""
    exhibit_room(target)
    if target['uid'] == user['uid']:
        raise ValueError('不能访问或点赞自己的展示房间')
    state = backhome_state(user)
    day = business_day(int(time.time()))
    if any(v['user_id'] == target['uid'] and v['day'] == day for v in state['visits']):
        return
    choices = [r['hero_id'] for r in state['hero_setting']]
    selected = user.get('profile', {}).get('poster_girl', 0)
    hero_id = selected if selected in choices else min(choices, default=0)
    if not hero_id:
        raise ValueError('没有可用于游园街访问的角色')
    state['visits'].append({'user_id': target['uid'], 'day': day, 'timestamp': int(time.time()),
                            'hero_id': hero_id})


def visit_request(user: dict, command: int, request: dict) -> dict:
    """本机互访与展示查询只使用本次请求的独立副本。"""
    state = backhome_state(user)
    if command == 58058:
        data = visit_status(user)
        return {'result': 0, 'visited_user_list': data['visited_user_list'], 'is_have_gift': data['is_have_gift']}
    if command in (39048, 58148):
        if request['type'] not in (1, 2, 3):
            raise ValueError('房间推荐类型无效')
        accounts = local_users(user)
        others = [u for u in accounts if u['uid'] != user['uid'] and u.get('backhome', {}).get('starter_claimed')]
        if request['type'] == 1:
            friends = friend_ids(user)
            others = [u for u in others if u['uid'] in friends]
        rows = []
        for other in others:
            row = exhibit_brief(other, accounts, legacy=command == 39048)
            prefix = str(other['uid']) + ':' + str(row['architecture_id']) + ':'
            if request['type'] == 3 and not any(key.startswith(prefix) for key in state['likes']):
                continue
            if command == 58148:
                row['liked_timestamp'] = max((stamp for key, stamp in state.get('like_timestamps', {}).items() if key.startswith(prefix)), default=0)
            rows.append(row)
            if len(rows) == 20:
                break
        return {'result': 0, 'exhibition_brief': rows}
    if command == 58054:
        owned_room(user, request['architecture_id'])
        accounts = local_users(user)
        visits = incoming_visits(user, accounts)
        return {'result': 0, **room_social_counts(user, request['architecture_id'], accounts, visits)}
    target = local_user(user, request['user_id'])
    other = backhome_state(target)
    room = exhibit_room(target)
    if command == 58050:
        accounts = local_users(user, target=target)
        visits = incoming_visits(target, accounts)
        stats = room_social_counts(target, room['id'], accounts, visits)
        day = business_day(int(time.time()))
        key = str(target['uid']) + ':' + str(room['id']) + ':' + str(day)
        return {'result': 0, 'furniture_pos_list': deepcopy(room['layout']['furniture_pos_list']),
                'layout_uid': other.get('layout_uid', 1), 'architecture_id': room['id'],
                'skin_id_list': _exhibit_ids(other, room), 'liked_num': stats['liked_num'],
                'own_today_liked_num': int(key in state['likes']), 'visited_num': stats['be_visited_num'],
                'visited_user_list': _recent_visitors(visits)}
    if target['uid'] == user['uid']:
        raise ValueError('不能访问或点赞自己的展示房间')
    if command == 58052:
        if request['architecture_id'] != room['id']:
            raise ValueError('目标展示房间已经变更')
        day = business_day(int(time.time()))
        key = str(target['uid']) + ':' + str(room['id']) + ':' + str(day)
        maximum = backhome_catalog()['settings']['dorm_room_like_limted'][1]
        if key not in state['likes'] and sum(d == day for d in state['likes'].values()) >= maximum:
            raise ValueError('今日点赞次数已达上限')
        if key not in state['likes']:
            state['likes'][key] = day
            state.setdefault('like_timestamps', {})[key] = int(time.time())
    else:
        raise ValueError('游园街访问指令未支持')
    return {'result': 0}
