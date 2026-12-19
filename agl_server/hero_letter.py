"""角色寄语总奖励与活动网页首次提示。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

HERO_LETTER_H5 = 292828


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """从角色任务归属及活动设置读取总奖励，不添加角色任务领取条件。"""
    return read_client_data("""(function()
        local result={activities={},rewards=require('GameSetting').activity_hero_task_reward_list.value}
        local rows=require('ActivityHeroTaskCfg')
        for _,id in ipairs(rows.all) do result.activities[tostring(rows[id].main_activity_id)]=true end
        return result
    end)()""")


def _open(activities: list[dict]) -> set[int]:
    """请求与初始化均按活动状态和起止时间判定开放。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def hero_letter_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """活动排期后同步来信领奖与网页提示标记，未领取的标记为零。"""
    result = []
    active = _open(activities)
    saved = user.get('hero_letter', {})
    for row in activities:
        activity = row['activity_id']
        if activity not in active:
            continue
        if row['template'] == 281 and str(activity) in _catalog()['activities']:
            result.append((11095, {'activity_id': activity, 'sign': saved.get(str(activity), 0)}))
        elif activity == HERO_LETTER_H5:
            result.append((12115, {'activity_id': activity, 'sign': saved.get(str(activity), 0)}))
    return result


def hero_letter_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """总奖励只领取一次，网页提示重复确认幂等，所有标记与库存一起保存。"""
    activity = request['activity_id']
    valid = str(activity) in _catalog()['activities'] if command == 11092 else activity == HERO_LETTER_H5
    if not valid or activity not in _open(build_available_activities()):
        raise ValueError('角色寄语活动未开放')
    saved = user.setdefault('hero_letter', {})
    response, pushes = {'result': 0}, []
    if command == 11092:
        if saved.get(str(activity), 0):
            raise ValueError('角色寄语奖励已领取')
        response['item_list'] = give_items(user, [{'id': item, 'num': amount} for item, amount in _catalog()['rewards']])
        pushes = inventory_pushes(user)
    saved[str(activity)] = 1
    return response, pushes
