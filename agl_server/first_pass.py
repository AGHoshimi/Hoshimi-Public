"""营地守卫的真实通关状态、首通奖励与活动隔离。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按首通主活动绑定子活动和实际关卡，复刻活动保留独立奖励编号。"""
    return read_client_data("""(function()
        local result={games={},parents={}}
        local activities=require('ActivityCfg')
        local rewards=require('ActivityFirstClearCfg')
        for _,id in ipairs(activities.get_id_list_by_activity_template[108]) do
            local children={}
            for _,child in ipairs(activities[id].sub_activity_list) do
                local row=rewards[child]
                assert(row and activities[child].activity_template==114, '首通子活动配置缺失')
                result.games[tostring(child)]={id=child,parent=id,stage=row.stage_id,rewards=row.reward_item_list}
                children[#children+1]=child
            end
            result.parents[tostring(id)]=children
        end
        return result
    end)()""")


def _active(activities: list[dict]) -> set[int]:
    """按同一时刻核对主活动、子活动的状态和开放窗口。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _flag(user: dict, activity: int) -> int:
    """缺档表示未通关，拒绝损坏的标记，不跨复刻活动推断旧关卡资格。"""
    saved = user.get('first_pass', {})
    if not isinstance(saved, dict):
        raise ValueError('首通活动存档无效')
    flag = saved.get(str(activity), 1)
    if type(flag) is not int or flag not in (1, 2, 3):
        raise ValueError('首通活动状态无效')
    return flag


def _game(activity: int, active: set[int]) -> dict:
    """领奖和战斗都要求子活动属于配置且主子活动同时开放。"""
    game = _catalog()['games'].get(str(activity))
    if game is None or activity not in active or game['parent'] not in active:
        raise ValueError('首通主活动或子活动未开放')
    return game


def first_pass_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """主活动开放时恢复全部子活动，未来关卡保留未通关状态供页面显示。"""
    active = _active(activities)
    catalog = _catalog()
    return [(11057, {'shot': {'activity_id': row['activity_id'], 'sub_shot_list': [
        {'activity_id': child, 'first_clear_reward_apply_state': _flag(user, child)}
        for child in catalog['parents'][str(row['activity_id'])]]}})
        for row in activities if row['template'] == 108 and row['activity_id'] in active
        and str(row['activity_id']) in catalog['parents']]


def first_pass_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """首通已完成才发配置奖励，物品和已领取标记随调用方事务一起持久化。"""
    activity = request['first_clear_activity_id']
    game = _game(activity, _active(build_available_activities()))
    if command != 11058 or request['activity_id'] != game['parent'] or _flag(user, activity) != 2:
        raise ValueError('首通奖励归属无效、尚未通关或已经领取')
    rewards = give_items(user, [{'id': item, 'num': amount} for item, amount in game['rewards']])
    user.setdefault('first_pass', {})[str(activity)] = 3
    return {'result': 0, 'item_list': rewards}, inventory_pushes(user)


def prepare_first_pass_battle(user: dict, common: dict) -> dict:
    """dest 使用子活动编号，实际关卡由配置映射，单场仅允许一次战斗。"""
    game = _game(common['dest'], _active(build_available_activities()))
    if (common['type'] != 23 or common.get('activity_id', 0) not in (0, game['id'])
            or common.get('battle_times', 1) not in (0, 1)):
        raise ValueError('营地守卫战斗归属或倍率无效')
    _flag(user, game['id'])
    return game


def validate_first_pass_battle(user: dict, battle: dict) -> dict:
    """结算仍核对活动和关卡归属，不能凭另一复刻活动的相同关卡领取奖励。"""
    game = prepare_first_pass_battle(user, battle['common'])
    if battle['config']['id'] != game['stage']:
        raise ValueError('营地守卫关卡快照不匹配')
    return game


def complete_first_pass_battle(user: dict, battle: dict) -> None:
    """胜利才解锁首通奖励，失败不更新资格，已经领取的状态保持不变。"""
    game = validate_first_pass_battle(user, battle)
    if battle['reported']['result'] == 1:
        user.setdefault('first_pass', {})[str(game['id'])] = max(2, _flag(user, game['id']))
