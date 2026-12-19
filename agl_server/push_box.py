"""庆典蛋糕、供应订单、事件战斗与每日进货单。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .server_clock import business_day
from .task_progress import update_task_progress


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按主活动读取订单、蛋糕及每日资源和地图容量配置。"""
    return read_client_data("""(function()
        local result={}
        local orders=require('ActivityCelebrationOrderCfg')
        local cakes=require('ActivityCelebrationCakeCfg')
        local settings=require('GameSetting')
        for _,id in ipairs(orders.all) do
            local row=orders[id]
            local key=tostring(row.main_activity)
            result[key]=result[key] or {orders={},cakes={}}
            result[key].orders[#result[key].orders+1]={id=id,activity=row.activity_id,
                kind=row.type,index=row.index,previous=row.pre_id,stage=row.param,
                cost=row.cost,rewards=row.award_list}
        end
        for _,id in ipairs(cakes.all) do
            local row=cakes[id]
            local game=result[tostring(row.activity_id)]
            game.cakes[#game.cakes+1]={id=id,level=row.level,cost=row.cost_list,rewards=row.award_list}
        end
        local fields={initial='activity_celebration_cake_fatigue_default',
            maximum='activity_celebration_cake_fatigue_max',daily='activity_celebration_cake_fatigue_daily',
            capacity='activity_celebration_cake_stage_max',refresh='activity_push_box_refresh_time'}
        for name,setting in pairs(fields) do
            for _,pair in ipairs(settings[setting].value) do
                local game=result[tostring(pair[1])]
                if game then game[name]=pair[2] end
            end
        end
        return result
    end)()""")


def _active(activities: list[dict]) -> set[int]:
    """主活动与工厂分期以同一时刻判定开放窗口。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _fill(game: dict, state: dict, active: set[int]) -> None:
    """保留未处理事件，每个空位置至多抽一个合法订单，补到配置容量。"""
    orders = {row['id']: row for row in game['orders']}
    occupied = {orders[order]['index'] for order in state['battle_order_list']}
    groups = {}
    for row in game['orders']:
        if row['kind'] == 1 and row['activity'] in active and row['index'] not in occupied:
            groups.setdefault(row['index'], []).append(row['id'])
    count = min(max(0, game['capacity'] - len(occupied)), len(groups))
    for index in random.sample(sorted(groups), count):
        state['battle_order_list'].append(random.choice(groups[index]))
    state['battle_order_list'].sort(key=lambda order: orders[order]['index'])


def _state(user: dict, activity: int, game: dict, active: set[int]) -> dict:
    """仅在开放活动中建档；跨业务日累计进货单并重置每日刷新次数。"""
    day = business_day(int(time.time()))
    state = user.setdefault('push_box', {}).get(str(activity))
    if state is None:
        state = {'day': day, 'value': game['initial'], 'refresh_times': 0, 'revision': 0,
                 'battle_order_list': [], 'finish_mission': [], 'cake_id': 0, 'sign': 0}
        user['push_box'][str(activity)] = state
    elif day > state['day']:
        state['value'] = min(game['maximum'], state['value'] + game['daily'] * (day - state['day']))
        state['day'], state['refresh_times'] = day, 0
        state['revision'] += 1
    _fill(game, state, active)
    return state


def _require(user: dict, activity: int) -> tuple[dict, dict, set[int]]:
    """拒绝未知或关闭的主活动，再恢复该活动的独立存档。"""
    active = _active(build_available_activities())
    game = _catalog().get(str(activity))
    if activity not in active or game is None:
        raise ValueError('庆典筹备活动未开放')
    return game, _state(user, activity, game, active), active


def _page(activity: int, state: dict) -> dict:
    """地图推送仅包含客户端协议所需的订单、已完工厂与每日资源。"""
    return {'activity_id': activity, **{key: state[key] for key in
            ('battle_order_list', 'finish_mission', 'value', 'refresh_times')}}


def push_box_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录排期先同步蛋糕，再同步地图，初次生成的订单随登录保存。"""
    pushes = []
    active = _active(activities)
    for row in activities:
        activity = row['activity_id']
        if row['template'] != 276 or activity not in active:
            continue
        game = _catalog().get(str(activity))
        if game is None:
            continue
        state = _state(user, activity, game, active)
        pushes.extend([(11083, {'activity_id': activity, 'cake_id': state['cake_id'], 'sign': state['sign']}),
                       (11091, _page(activity, state))])
    return pushes


def _rewards(pairs: list) -> list[dict]:
    """保留配置中的奖励及材料顺序。"""
    return [{'id': item, 'num': amount} for item, amount in pairs]


def _order(game: dict, state: dict, active: set[int], order_id: int, kind: int) -> dict:
    """校验订单所属玩法、分期、前置和当前地图可领取资格。"""
    row = next((row for row in game['orders'] if row['id'] == order_id), None)
    if row is None or row['kind'] != kind or row['activity'] not in active:
        raise ValueError('订单不存在或尚未开放')
    if kind == 1:
        if order_id not in state['battle_order_list']:
            raise ValueError('事件订单已完成或刷新')
    elif order_id in state['finish_mission'] or row['previous'] and row['previous'] not in state['finish_mission']:
        raise ValueError('供应订单前置未完成或已经领取')
    return row


def push_box_request(user: dict, command: int, request: dict) -> tuple[dict, list, list]:
    """蛋糕按级制作，供应奖励只领一次；绝对库存在客户端本地扣料回调后同步。"""
    activity = request['activity_id']
    game, state, active = _require(user, activity)
    before, after = [], []
    response = {'result': 0}
    if command == 11086:
        if state['refresh_times'] >= game['refresh']:
            raise ValueError('今日订单刷新次数已用尽')
        state['battle_order_list'] = []
        _fill(game, state, active)
        state['refresh_times'] += 1
        state['revision'] += 1
        before = [(11091, _page(activity, state))]
    else:
        if command == 11084:
            cakes = sorted(game['cakes'], key=lambda cake: cake['level'])
            current = next((cake['level'] for cake in cakes if cake['id'] == state['cake_id']), 0)
            cake = next((cake for cake in cakes if cake['level'] == current + 1), None)
            if cake is None or cake['id'] != request['cake_id']:
                raise ValueError('蛋糕制作顺序无效或已经完成')
            spend_items(user, _rewards(cake['cost']))
            rewards = _rewards(cake['rewards'])
            state['cake_id'], state['sign'] = cake['id'], 1
        else:
            order = _order(game, state, active, request['order_id'], 2)
            state['finish_mission'].append(order['id'])
            rewards = _rewards(order['rewards'])
            update_task_progress(user, 2235, parameter=2)
        grant_rewards(user, rewards)
        response['rewards'] = rewards
        after = inventory_pushes(user)
        if command == 11088:
            from .gameplay_data import task_data
            after.append((28001, task_data(user)))
    return response, before, after


def prepare_push_box_battle(user: dict, common: dict) -> tuple[int, int]:
    """开战目标是事件订单编号；校验单次战斗及活动进货单并保存地图版本。"""
    game, state, active = _require(user, common.get('activity_id', 0))
    row = _order(game, state, active, common['dest'], 1)
    if (common.get('battle_times') or 1) != 1 or state['value'] < row['cost']:
        raise ValueError('事件订单倍率无效或进货单不足')
    return row['stage'], state['revision']


def complete_push_box_battle(user: dict, common: dict, revision: int, stage: int) -> list[dict]:
    """胜利时原子扣进货单、完成任务、补充地图并把订单奖励交给战斗结算。"""
    game, state, active = _require(user, common.get('activity_id', 0))
    row = _order(game, state, active, common['dest'], 1)
    if revision != state['revision'] or row['stage'] != stage or state['value'] < row['cost']:
        raise ValueError('事件订单已刷新或进货单不足，请重新进入战斗')
    state['value'] -= row['cost']
    state['battle_order_list'].remove(row['id'])
    _fill(game, state, active)
    state['revision'] += 1
    update_task_progress(user, 2235, parameter=1)
    return _rewards(row['rewards'])

