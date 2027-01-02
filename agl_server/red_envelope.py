"""春节醒岁祈福，按开放日保存六个红包的落点和金额。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, inventory_pushes
from .resident_catalog import resident_rows

_ACTIVITY = 313581


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """玩家用编号 1 占据选中的位置，其余五个角色只展示配置金额。"""
    days = {}
    for row in resident_rows('ActivitySpringRedEnvelopeCfg'):
        if row['activity_id'] == _ACTIVITY:
            ranges = {1: row['reward_range'], **dict(row['hero_reward_list'])}
            days[row['stage_id']] = (row['sub_activity_id'], ranges)
    return days


def _open_days(activities: list[dict]) -> set[int]:
    """校验春节箱庭、红包主活动和归属该主活动的每日窗口。"""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities
              if row.get('state') == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    world = opened.get(313641, {})
    main = opened.get(_ACTIVITY, {})
    if world.get('template') != 364 or main.get('template') != 358:
        return set()
    return {child for child in main['sub_activity_id_list'] if opened.get(child, {}).get('template') == 359}


def _page(saved: dict, opened: set[int]) -> dict:
    """校验完整历史后恢复六个位置，关闭的日子不可补领，损坏记录不可重抽。"""
    catalog = _catalog()
    if not isinstance(saved, dict) or not saved.keys() <= {str(day) for day in catalog}:
        raise ValueError('红包存档无效')
    received, available = [], []
    for day, (child, ranges) in catalog.items():
        if str(day) not in saved:
            if child in opened:
                available.append(day)
            continue
        positions = saved[str(day)]
        if not isinstance(positions, list) or len(positions) != len(ranges):
            raise ValueError('红包位置无效')
        heroes, seen = [], set()
        for location, entry in enumerate(positions, 1):
            if not isinstance(entry, dict):
                raise ValueError('红包记录无效')
            hero, amount = entry.get('hero_id'), entry.get('num')
            if type(hero) is not int or hero not in ranges or hero in seen:
                raise ValueError('红包角色无效')
            low, high = ranges[hero]
            if type(amount) is not int or not low <= amount <= high:
                raise ValueError('红包金额无效')
            seen.add(hero)
            heroes.append({'location': location, 'hero_id': hero, 'reward_list': [{'id': 1, 'num': amount}]})
        received.append({'id': day, 'hero_reward': heroes})
    return {'activity_id': _ACTIVITY, 'got_reward': received, 'current_get_red_day': available}


def red_envelope_pushes(user: dict, activities: list[dict]) -> list:
    """登录下发可领日期和已翻开的红包，异常旧档不影响其他活动。"""
    opened = _open_days(activities)
    if not opened:
        return []
    try:
        return [(79401, _page(user.get('red_envelope', {}), opened))]
    except ValueError:
        return []


def red_envelope_request(user: dict, command: int, request: dict, rng=None) -> tuple[dict, list, list]:
    """完成天禄小铺末任务后翻牌，先推送六个位置，再应答和更新玩家余额。"""
    day, location = request['id'], request['location']
    if (request['activity_id'] != _ACTIVITY or type(day) is not int or type(location) is not int
            or not 1 <= location <= 6):
        raise ValueError('红包活动或位置无效')
    quest = user.get('resident_world', {}).get('quests', {}).get('10105', {})
    if not any(task['id'] == 10105003 and task['status'] == 1 for task in quest.get('task_list', [])):
        raise ValueError('尚未完成天禄小铺')
    opened = _open_days(build_available_activities())
    saved = user.setdefault('red_envelope', {})
    if day not in _page(saved, opened)['current_get_red_day']:
        raise ValueError('红包尚未开放或已领取')
    _, ranges = _catalog()[day]
    heroes = [hero for hero in ranges if hero != 1]
    rng = random if rng is None else rng
    rng.shuffle(heroes)
    heroes.insert(location - 1, 1)
    positions = [{'hero_id': hero, 'num': rng.randint(*ranges[hero])} for hero in heroes]
    saved[str(day)] = positions
    grant_rewards(user, [{'id': 1, 'num': positions[location - 1]['num']}])
    return {'result': 0}, [(79401, _page(saved, opened))], inventory_pushes(user)
