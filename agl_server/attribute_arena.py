"""属性擂台按已保存的活动轮次恢复分数和锁定队伍."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .resident_catalog import resident_rows


@lru_cache(maxsize=1)
def attribute_arena_catalog() -> dict:
    """按活动和轮次索引所属擂台及各自允许的试用角色."""
    arenas = {row['id']: row for row in resident_rows('ActivityAttributeArenaCfg')}
    rounds = {}
    for row in resident_rows('ActivityAttributeArenaRoundCfg'):
        activity = row['activity_id']
        rounds[activity, row['round']] = {
            key: arenas[key]['trial_hero_list'] for key in row['arena_id_list']
            if arenas[key]['activity_id'] == activity
        }
    return rounds


def _uint(value) -> bool:
    """只接受协议范围内的整数, 排除布尔值."""
    return type(value) is int and 0 <= value <= 0xffffffff


def _arena_page(user: dict, activity: int) -> dict | None:
    """只有轮次、擂台及队伍均匹配的记录才能用于登录或重置."""
    saved = user.get('attribute_arena')
    state = saved.get(str(activity)) if isinstance(saved, dict) else None
    if not isinstance(state, dict) or not _uint(state.get('rounds')):
        return None
    expected = attribute_arena_catalog().get((activity, state['rounds']))
    rows = state.get('arena_list')
    if not expected or not isinstance(rows, list) or len(rows) != len(expected):
        return None
    ids, indexes = set(), set()
    for row in rows:
        if not isinstance(row, dict) or not _uint(row.get('score')):
            return None
        key, index, team = row.get('id'), row.get('index'), row.get('team_list')
        if (not _uint(key) or key not in expected or key in ids or not _uint(index)
                or index in indexes or not isinstance(team, list)):
            return None
        ids.add(key)
        indexes.add(index)
        for member in team:
            if not isinstance(member, dict):
                return None
            hero, kind = member.get('hero_id'), member.get('hero_type')
            if (not _uint(hero) or not hero or not _uint(kind) or kind not in (1, 2)
                    or kind == 2 and hero not in expected[key]):
                return None
    return dict(activity_id=activity, rounds=state['rounds'], arena_list=rows)


def _open(row: dict, now: int) -> bool:
    """仅处理排期内的属性擂台主活动."""
    return (row['template'] == 255 and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1))


def attribute_arena_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按活动恢复当前轮次, 未保存轮次时不推测线上排期."""
    if not user.get('attribute_arena'):
        return []
    now = int(time.time())
    return [(72301, page) for row in activities if _open(row, now)
            and (page := _arena_page(user, row['activity_id']))]


def attribute_arena_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """客户端 index 传入擂台 ID, 清除该擂台分数并解除队伍锁定."""
    activity, key = request['activity_id'], request['index']
    now = int(time.time())
    if command != 72302 or not any(row['activity_id'] == activity and _open(row, now)
                                  for row in build_available_activities()):
        raise ValueError('属性擂台未开放')
    page = _arena_page(user, activity)
    if page:
        for row in page['arena_list']:
            if row['id'] == key and (row['score'] or row['team_list']):
                row.update(score=0, team_list=[])
                return {'result': 0}, []
    raise ValueError('属性擂台记录无效或已重置')
