"""启程之邀的签到、扭蛋、通行证和活动任务积分。"""

from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day

NEW_SERVER = 262941


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """从新服活动配置解析签到物品、奖池数量和通行证档位。"""
    cfg = read_client_data("""(function()
        local event=require('NewServerCfg')[262941]
        local condition=event.open_condition[1]
        assert(#event.open_condition==1 and condition[1]==2)
        local result={stage=condition[2],coin=event.coin_id,cost=event.coin_num,
            fallback=event.gashapon_default,sign={},pool={},tiers={}}
        for _,id in ipairs(event.sign_reward) do
            table.insert(result.sign,require('SignCfg')[id].reward)
        end
        for _,id in ipairs(event.gashapon) do
            local row=require('NewServerCapsuleToysCfg')[id]
            table.insert(result.pool,{id=id,total=row.total,item=row.reward})
        end
        for _,id in ipairs(event.bp) do
            local row=require('NewServerBPTaskCfg')[id]
            table.insert(result.tiers,{id=id,need=row.need,free=row.reward,paid=row.recharge_reward})
        end
        return result
    end)()""")
    cfg['tiers'] = {row['id']: row for row in cfg['tiers']}
    return cfg


def _active(activities: list[dict], now: int) -> bool:
    """校验当前活动模板与排期。"""
    return any(row['activity_id'] == NEW_SERVER and row['template'] == 294
               and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def new_server_open(user: dict) -> bool:
    """主线前置要求实际通关，活动关闭后不可继续领奖。"""
    from .battle_data import chapter_stage_cleared
    return (_active(build_available_activities(), int(time.time()))
            and chapter_stage_cleared(user, _catalog()['stage']))


def _state(user: dict) -> dict:
    """缺档从完整奖池开始，损坏的余额或领奖标记不得重建。"""
    saved = user.get('new_server', {})
    if not isinstance(saved, dict):
        raise ValueError('新服活动存档无效')
    cfg = _catalog()
    state = dict(saved)
    for key, limit in (('last', 0xffffffff), ('days', len(cfg['sign'])), ('acc_num', 0xffffffff),
                       ('is_recharge', 1), ('signed', (1 << len(cfg['sign'])) - 1)):
        value = state.setdefault(key, 0)
        if type(value) is not int or not 0 <= value <= limit:
            raise ValueError('新服活动记录无效')
    if state['signed'] >> state['days'] or bool(state['last']) != bool(state['days']):
        raise ValueError('新服签到记录不一致')
    for field, limits in (('remaining', {str(row['id']): row['total'] for row in cfg['pool']}),
                          ('bp', {str(key): 3 for key in cfg['tiers']})):
        values = state.setdefault(field, {})
        if (not isinstance(values, dict) or any(key not in limits or type(value) is not int
                or not 0 <= value <= limits[key] for key, value in values.items())):
            raise ValueError('新服奖池或通行证记录无效')
        state[field] = values.copy()
    return state


def new_server_login(user: dict) -> bool:
    """签到与登录任务按业务日推进一次，离线天数不追补。"""
    if not new_server_open(user):
        return False
    now = int(time.time())
    state = _state(user)
    if business_day(state['last']) >= business_day(now):
        return False
    state['last'] = now
    state['days'] = min(len(_catalog()['sign']), state['days'] + 1)
    user['new_server'] = state
    return True


def new_server_unlock(user: dict, stage: int) -> list[tuple]:
    """首次完成前置主线后立即计入当天登录，避免玩家必须重登才能签到。"""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task
    saved = user.get('new_server', {})
    if not isinstance(saved, dict) or saved.get('last') or stage != _catalog()['stage'] or not new_server_login(user):
        return []
    tasks = user.setdefault('tasks', {})
    for task in client_catalog()['tasks']:
        if task['activity_id'] == NEW_SERVER and task['condition'] == 1:
            advance_activity_task(tasks, task['id'], 1)
    return new_server_pushes(user, build_available_activities())


def new_server_points(user: dict, rewards: list[dict]) -> list[tuple]:
    """只累计实际领取的任务代币，抽奖不会扣减通行证进度。"""
    amount = sum(item['num'] for item in rewards if item['id'] == 54063)
    if not amount or not new_server_open(user):
        return []
    state = _state(user)
    state['acc_num'] = min(0xffffffff, state['acc_num'] + amount)
    user['new_server'] = state
    return [(83109, {'acc_num': state['acc_num']})]


def new_server_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按配置顺序恢复七日签到、剩余奖池和两个独立领奖标记。"""
    if not _active(activities, int(time.time())):
        return []
    state = _state(user)
    pool = [{'id': row['id'], 'residual_num': state['remaining'].get(str(row['id']), row['total'])}
            for row in _catalog()['pool']]
    assignments = []
    for key in _catalog()['tiers']:
        flag = state['bp'].get(str(key), 0)
        assignments.append({'id': key, 'is_receive_reward': flag & 1, 'is_receive_recharge_reward': flag >> 1})
    return [(83101, {
        'activity_id': NEW_SERVER, 'receive_sign_index': state['days'], 'last_update_receive_time': state['last'],
        'received_sign_list': [day + 1 for day in range(state['days']) if state['signed'] & (1 << day)],
        'gashapon_reward_list': pool, 'acc_num': state['acc_num'],
        'bp': {'is_recharge': state['is_recharge'], 'bp_assignment': assignments},
    })]


def draw_capsule_slots(remaining: list[int], times: int) -> list[int | None]:
    """新服和回归按剩余份数等概率无放回抽取, 原地扣减余量, 耗尽后以 None 表示兜底."""
    total = sum(remaining)
    slots = []
    for _ in range(times):
        if not total:
            slots.append(None)
            continue
        position = secrets.randbelow(total)
        for index, count in enumerate(remaining):
            if position < count:
                remaining[index] -= 1
                total -= 1
                slots.append(index)
                break
            position -= count
    return slots


def _capsules(user: dict, state: dict, times: int) -> tuple[list, list]:
    """新服缺省奖项按满额起算, 只记录抽中过的奖项, 回包保留逐次奖池编号."""
    if not 1 <= times <= 10:
        raise ValueError('新服扭蛋次数无效')
    cfg = _catalog()
    spend_items(user, [{'id': cfg['coin'], 'num': times * cfg['cost']}])
    left = state['remaining']
    remaining = [left.get(str(row['id']), row['total']) for row in cfg['pool']]
    results, pairs = [], []
    for index in draw_capsule_slots(remaining, times):
        if index is None:
            results.append({'id': 0, 'num': 1})
            pairs.append(cfg['fallback'])
            continue
        row = cfg['pool'][index]
        left[str(row['id'])] = remaining[index]
        results.append({'id': row['id'], 'num': 1})
        pairs.append(row['item'])
    return results, pairs


def _pass_rewards(state: dict, submissions: list[dict]) -> list:
    """按档位与领取类型防重，付费奖励只认已有购买记录。"""
    if not submissions:
        raise ValueError('通行证领取列表为空')
    pairs = []
    for row in submissions:
        key, kind = str(row['id']), row['receive_type']
        tier = _catalog()['tiers'].get(row['id'])
        flag = state['bp'].get(key, 0)
        if (not tier or state['acc_num'] < tier['need'] or kind not in (1, 2) or flag & kind
                or kind == 2 and not state['is_recharge']):
            raise ValueError('新服通行证档位无效、未解锁或已领取')
        state['bp'][key] = flag | kind
        pairs.extend(tier['free' if kind == 1 else 'paid'])
    return pairs


def new_server_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """在事务副本内扣费、记账和发奖，已解锁的早期签到允许后领。"""
    if request['activity_id'] != NEW_SERVER or not new_server_open(user):
        raise ValueError('新服活动未开放或前置未达成')
    state = _state(user)
    results = None
    if command == 83102:
        day = request['index']
        if not 1 <= day <= state['days'] or state['signed'] & (1 << (day - 1)):
            raise ValueError('新服签到未解锁或已领取')
        state['signed'] |= 1 << (day - 1)
        pairs = [_catalog()['sign'][day - 1]]
    elif command == 83104:
        results, pairs = _capsules(user, state, request['times'])
    else:
        pairs = _pass_rewards(state, request['bp_submit'])
    gains = give_items(user, [{'id': item, 'num': amount} for item, amount in pairs])
    user['new_server'] = state
    return {'result': 0, 'item_list': gains if results is None else results}, inventory_pushes(user)
