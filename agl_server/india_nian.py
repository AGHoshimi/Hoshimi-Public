"""醒岁活动年兽轮次查询, 不生成或改写全服血量."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .resident_catalog import resident_rows

_ACTIVITY = 222721


@lru_cache(maxsize=1)
def india_nian_catalog() -> tuple[dict, dict]:
    """按轮次区分当期首领与个人挑战关卡, 记录各首领血量上限."""
    rounds, clears = {}, {}
    for row in resident_rows('IndiaNianCfg'):
        if row['activity_id'] != _ACTIVITY:
            continue
        if row['stage_type'] == 0:
            rounds.setdefault(row['round'], {})[row['id']] = row['boss_hp']
        else:
            clears[row['id']] = row['round']
    return rounds, clears


def _snapshot(user: dict, activities: list[dict]) -> dict | None:
    """校验整轮血量和个人通关编号, 缺少任一首领时不将其误报为已击败."""
    root = user.get('india_nian')
    state = root.get(str(_ACTIVITY)) if isinstance(root, dict) else None
    if not isinstance(state, dict):
        return None
    now = int(time.time())
    if not any(row['activity_id'] == _ACTIVITY and row['template'] == 272 and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities):
        return None
    rounds, clears = india_nian_catalog()
    number, bosses = state.get('round'), state.get('boss_list')
    if type(number) is not int or number not in rounds or not isinstance(bosses, list):
        return None
    expected = rounds[number]
    if len(bosses) != len(expected):
        return None
    seen, entries = set(), []
    for row in bosses:
        if not isinstance(row, dict):
            return None
        key, hp = row.get('id'), row.get('hp')
        if (type(key) is not int or key not in expected or key in seen
                or type(hp) is not int or not 0 <= hp <= expected[key]):
            return None
        seen.add(key)
        entries.append(dict(id=key, hp=hp))
    history = state.get('clear_id_list', [])
    if (not isinstance(history, list) or any(type(i) is not int or i not in clears or clears[i] > number
                                             for i in history) or len(set(history)) != len(history)):
        return None
    return dict(activity_id=_ACTIVITY, round=number, boss_list=entries, clear_id_list=history)


def india_nian_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录下发 76301, 包含查询响应所没有的个人挑战记录."""
    page = _snapshot(user, activities)
    return [(76301, page)] if page else []


def india_nian_query(user: dict, request: dict) -> dict:
    """查询只返回轮次和首领血量, 未开放、未登录或记录损坏时明确拒绝."""
    activity = request.get('activity_id', 0)
    page = _snapshot(user, build_available_activities()) if activity == _ACTIVITY and user else None
    if not page:
        return dict(result=1, activity_id=activity, round=0, boss_list=[])
    return dict(result=0, activity_id=activity, round=page['round'], boss_list=page['boss_list'])
