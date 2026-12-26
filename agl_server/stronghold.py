"""约库尔救援的本地技能升级、等级领奖与登录状态."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .currency_data import build_currency_balances
from .item_catalog import give_items, item_catalog
from .profile_likes import profile_snapshot
from .resident_catalog import resident_rows

_MAIN = 182191
_EXP = (54026, 54027, 54028)


@lru_cache(maxsize=1)
def stronghold_catalog() -> tuple[dict, dict, dict]:
    """以职业、技能及奖励编号分别索引等级、逐级消耗及奖励."""
    levels = {}
    for row in resident_rows('ActivityStrongholdLevelCfg'):
        levels.setdefault(row['type'], []).append(row)
    skills = {}
    for row in resident_rows('ActivityStrongholdIncreaseCfg'):
        skills.setdefault(row['skill_id'], {})[row['skill_level']] = row['cost']
    rewards = {row['id']: row for row in resident_rows('ActivityStrongholdRewardCfg')}
    return levels, skills, rewards


def _open(activities: list[dict]) -> bool:
    """据点等级和技能只绑定主活动, 不使用房间或难度子活动."""
    now = int(time.time())
    return any(row['activity_id'] == _MAIN and row['template'] == 219 and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _pairs(rows, key: str, field: str) -> dict[int, int]:
    """拒绝重复编号、越界计数和不完整的行, 避免少计技能消耗."""
    if not isinstance(rows, list):
        raise ValueError('据点列表无效')
    values = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('据点记录无效')
        index, value = row.get(key), row.get(field)
        if (type(index) is not int or not 0 < index <= 0xffffffff or index in values
                or type(value) is not int or not 0 <= value <= 0xffffffff):
            raise ValueError('据点编号或数量无效')
        values[index] = value
    return values


def _state(user: dict) -> tuple[dict, dict, int]:
    """校验登录页全部字段, 返回当前技能等级及历史已用点数."""
    saved = user.get('stronghold', {})
    row = saved.get(str(_MAIN), {}) if isinstance(saved, dict) else None
    if not isinstance(row, dict):
        raise ValueError('据点存档无效')
    levels, skills, rewards = stronghold_catalog()
    page = {key: row.get(key, []) for key in ('skill_list', 'stronghold_manual', 'exp_list', 'reward_id')}
    page['room_skill_types'] = row.get('room_skill_types', {})
    _pairs(page['stronghold_manual'], 'id', 'use_times')
    if not _pairs(page['exp_list'], 'type', 'exp').keys() <= levels.keys():
        raise ValueError('据点周经验类型无效')
    history = page['reward_id']
    if (not isinstance(history, list) or any(type(i) is not int or i not in rewards for i in history)
            or len(set(history)) != len(history)):
        raise ValueError('据点领奖历史无效')
    room_types = page['room_skill_types']
    if (not isinstance(room_types, dict)
            or any(not isinstance(room_id, str) or not room_id.isdigit() or int(room_id) <= 0
                   or type(skill_type) is not int or skill_type not in levels
                   for room_id, skill_type in room_types.items())):
        raise ValueError('据点房间技能类型无效')
    learned = _pairs(page['skill_list'], 'id', 'level')
    used = 0
    for key, level in learned.items():
        if key not in skills or level > len(skills[key]):
            raise ValueError('据点技能等级无效')
        used += sum(skills[key][i] for i in range(1, level + 1))
    return page, learned, used


def stronghold_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按 65415 恢复技能、手册、周经验与已领档位."""
    if not _open(activities):
        return []
    try:
        page, _, _ = _state(user)
    except ValueError:
        return []
    return [(65415, dict(activity_id=_MAIN, skill_list=page['skill_list'],
                         stronghold_manual=page['stronghold_manual'],
                         exp_list=page['exp_list'], reward_id=page['reward_id']))]


def _progress(user: dict, levels: dict) -> dict[int, dict]:
    """按三种累计经验分别取最高可达等级, 周经验不参与计算."""
    saved = user.get('currencies', {})
    if not isinstance(saved, dict):
        raise ValueError('据点经验无效')
    for key in _EXP:
        raw = saved.get(str(key), 0)
        if type(raw) is not int or not 0 <= raw <= 0x7fffffff:
            raise ValueError('据点经验无效')
    balances = build_currency_balances(user)
    return {kind: max((row for row in levels[kind] if row['exp'] <= balances[key]),
                      key=lambda row: row['exp']) for kind, key in enumerate(_EXP, 1)}


def stronghold_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """升级仅消耗可用技能点, 批量领奖按每档所属职业独立核验."""
    if not _open(build_available_activities()) or command != 65410 and request.get('activity_id') != _MAIN:
        raise ValueError('据点未开放')
    page, learned, used = _state(user)
    levels, skills, rewards = stronghold_catalog()
    progress = _progress(user, levels)
    result, pushes = {'result': 0}, []
    if command == 65410:
        room_id, skill_type = request['room_id'], request['type']
        if type(room_id) is not int or room_id <= 0 or skill_type not in levels:
            raise ValueError('据点房间技能类型无效')
        room_types = page.setdefault('room_skill_types', {})
        if not isinstance(room_types, dict):
            raise ValueError('据点房间技能类型存档无效')
        room_types[str(room_id)] = skill_type
        pushes.append((65417, dict(room_id=room_id, stronghold_info=[dict(
            user_id=user['uid'], skill_list=page['skill_list'], skill_type_id=skill_type)])))
    elif command == 65412:
        key = request['skill_id']
        level = learned.get(key, 0) + 1
        cost = skills.get(key, {}).get(level)
        if cost is None or used + cost > sum(row['point'] for row in progress.values()):
            raise ValueError('据点技能无效、满级或点数不足')
        for row in page['skill_list']:
            if row['id'] == key:
                row['level'] = level
                break
        else:
            page['skill_list'].append(dict(id=key, level=level))
    elif command == 65420:
        ids = request['reward_id']
        if not ids or len(set(ids)) != len(ids) or set(ids).intersection(page['reward_id']):
            raise ValueError('据点奖励为空、重复或已领取')
        items = []
        for key in ids:
            tier = rewards.get(key)
            if not tier or progress[tier['condition']]['level'] < tier['params'][0]:
                raise ValueError('据点奖励无效或职业等级不足')
            items.extend(dict(id=item, num=num) for item, num in tier['reward'])
        gains = give_items(user, items)
        page['reward_id'].extend(ids)
        result['reward_list'] = gains
        pushes = inventory_pushes(user)
        if any(item_catalog()[item['id']]['type'] == 11 for item in gains):
            pushes.append((32009, profile_snapshot(user)))
    else:
        raise ValueError('未知据点操作')
    user.setdefault('stronghold', {}).setdefault(str(_MAIN), {}).update(page)
    return result, pushes
