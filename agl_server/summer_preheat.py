"""炽夏留影和海岸风味的关卡通关上报与独立领奖。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """按主活动分期，保留关卡编号与排期子活动的映射。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local stages=require('ActivitySummerSwimsuitPreheatCfg')
        local result={}
        for _,parent in ipairs(activities.get_id_list_by_activity_template[298]) do
            for _,child in ipairs(activities[parent].sub_activity_list) do
                local ids=stages.get_id_list_by_activity_id[child]
                assert(activities[child].activity_template==316 and #ids==1, '夏日预热关卡配置无效')
                result[#result+1]={parent=parent,child=child,id=ids[1],rewards=stages[ids[1]].reward_list}
            end
        end
        return result
    end)()""")
    groups = {}
    for row in rows:
        groups.setdefault(row['parent'], {})[row['id']] = row
    return groups


def _opened(activities: list[dict]) -> dict[int, int]:
    """按当前时刻筛选夏日预热及每日关卡的有效模板。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (298, 316)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _finished(stages: dict, saved: dict) -> list[int]:
    """通关和已领奖都保留在本期通关列表。"""
    return [stage for stage in stages if saved.get(str(stage)) in (1, 2)]


def summer_preheat_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按开放子活动数下发天数，关闭的关卡仍保留本期通关和领奖记录。"""
    opened = _opened(activities)
    if 298 not in opened.values():
        return []
    pushes = []
    for parent, stages in _catalog().items():
        if opened.get(parent) != 298:
            continue
        saved = user.get('summer_preheat', {}).get(str(parent), {})
        day = sum(opened.get(row['child']) == 316 for row in stages.values())
        pushes.append((65501, {'activity_id': parent, 'day': day, 'finished_list': _finished(stages, saved),
                               'got_item_stage': [stage for stage in stages if saved.get(str(stage)) == 2]}))
    return pushes


def summer_preheat_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """接受重复通关上报，只有已通关未领奖的关卡允许发放本期奖励。"""
    parent, stage = request['activity_id'], request['stage_id']
    opened = _opened(build_available_activities())
    stages = _catalog().get(parent, {})
    game = stages.get(stage)
    if not game or opened.get(parent) != 298 or opened.get(game['child']) != 316:
        raise ValueError('夏日预热关卡未开放')
    saved = user.setdefault('summer_preheat', {}).setdefault(str(parent), {})
    key = str(stage)
    if command == 65502:
        saved.setdefault(key, 1)
        return {'result': 0, 'finished_list': _finished(stages, saved)}, []
    if command != 65508 or saved.get(key) != 1:
        raise ValueError('夏日预热关卡未通关或已领取')
    items = give_items(user, [{'id': item, 'num': amount} for item, amount in game['rewards']])
    saved[key] = 2
    return {'result': 0, 'item_list': items}, inventory_pushes(user)
