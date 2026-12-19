"""轮盘活动状态、配置校验与客户端推送。"""

from copy import deepcopy
from functools import lru_cache

from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def activity_pt_scroll_catalog() -> dict:
    """读取轮盘关卡与随机池，按活动 ID 归组用于精确校验。"""
    return read_client_data('''(function()
        local result={stages={},random={},tasks={},limit=require('GameSetting').activity_pt_roulette_task_times.value[1]}
        local activities=require('ActivityPTScrollCfg')
        for _,id in ipairs(activities.all) do
            local row=activities[id]
            result.tasks[row.activity_id]=row.task_activity_id
        end
        local stages=require('ActivityPtRouletteStageCfg')
        for activity_id,stage_ids in pairs(stages.get_id_list_by_activity_id) do
            for _,stage_id in ipairs(stage_ids) do
                local cfg=stages[stage_id]
                local rows=result.stages[activity_id] or {}
                rows[#rows+1]=cfg
                result.stages[activity_id]=rows
            end
        end
        local random=require('ActivityPtRouletteRandomCfg')
        for _,pool_id in ipairs(random.all) do
            local pool=random[pool_id]
            result.random[pool_id]={equip_suit_list=pool.equip_suit_list,random_affix_list=pool.random_affix_list}
        end
        return result
    end)()''')


def _initial_activity_state(activity_id: int) -> dict:
    """按实际轮盘配置构造有效初始状态，供首次登录和无存档账号使用。"""
    stages = activity_pt_scroll_catalog()['stages'].get(str(activity_id), [])
    if not stages:
        raise ValueError('轮盘活动配置不存在')
    roulette = next((row for row in stages if row['mode'] == 2 and row.get('roulette_id')), None)
    pools = activity_pt_scroll_catalog()['random']
    pool_id = roulette['roulette_id'][0] if roulette else 0
    pool = pools.get(str(pool_id), {})
    buff_id = next((row[1][0] for row in pool.get('random_affix_list', [])
                    if row[0] == 0 and row[1]), 0)
    if not pool_id or not buff_id:
        raise ValueError('轮盘活动随机池配置无效')
    return {'clear_stage_list': [], 'buff_id': buff_id, 'up_select': 0,
            'index': pool_id, 'clear_times': 0}


def activity_pt_scroll_state(user: dict, activity_id: int) -> dict:
    """读取或初始化单个轮盘活动状态，不向客户端暴露内部存档键。"""
    states = user.get('activity_pt_scroll')
    if not isinstance(states, dict):
        states = {}
        user['activity_pt_scroll'] = states
    state = states.get(str(activity_id))
    defaults = _initial_activity_state(activity_id)
    if state is None:
        state = defaults
        states[str(activity_id)] = state
    else:
        state = deepcopy(state)
    for key, value in defaults.items():
        state.setdefault(key, deepcopy(value))
    return state


def save_activity_pt_scroll_state(user: dict, activity_id: int, state: dict) -> None:
    """保存已经完成校验的轮盘活动状态。"""
    states = user.get('activity_pt_scroll')
    if not isinstance(states, dict):
        states = {}
        user['activity_pt_scroll'] = states
    states[str(activity_id)] = deepcopy(state)


def validate_activity_pt_scroll_stage(user: dict, common: dict) -> dict:
    """校验活动、入口和实际关卡三者匹配，并返回真实轮盘关卡配置。"""
    activity_id = common.get('activity_id', 0)
    stages = activity_pt_scroll_catalog()['stages'].get(str(activity_id), [])
    stage = next((row for row in stages
                  if row['id'] == common.get('index', 0)
                  and row['stage_id'] == common.get('dest', 0)), None)
    if stage is None:
        raise ValueError('轮盘活动关卡不匹配')
    activity_pt_scroll_state(user, activity_id)
    return stage


def complete_activity_pt_scroll(user: dict, common: dict, cost_id: int, times: int) -> None:
    """在手动和扫荡共用的胜利结算中登记关卡，仅体力关累计兑票次数。"""
    activity_id = common['activity_id']
    state = activity_pt_scroll_state(user, activity_id)
    if cost_id == 4:
        state['clear_times'] += times
    if common['dest'] not in state['clear_stage_list']:
        state['clear_stage_list'].append(common['dest'])
    save_activity_pt_scroll_state(user, activity_id, state)


def _saved_roulette(user: dict, activity_id: int) -> tuple[dict, dict]:
    """只操作已进入的轮盘，按存档的当前池匹配所属票关。"""
    states = user.get('activity_pt_scroll')
    if not isinstance(states, dict) or not isinstance(states.get(str(activity_id)), dict):
        raise ValueError('轮盘活动尚未进入')
    state = activity_pt_scroll_state(user, activity_id)
    for stage in activity_pt_scroll_catalog()['stages'][str(activity_id)]:
        if stage['mode'] == 2 and state['index'] in stage['roulette_id']:
            return state, stage
    raise ValueError('轮盘随机池与活动不匹配')


def select_activity_pt_scroll_suit(user: dict, activity_id: int, suit: int) -> bool:
    """校验当前池的套装，替换独立的活动记录，避免保存失败时改写会话。"""
    state, _ = _saved_roulette(user, activity_id)
    pool = activity_pt_scroll_catalog()['random'].get(str(state['index']), {})
    if suit not in pool.get('equip_suit_list', []):
        raise ValueError('轮盘套装不可选')
    if state['up_select'] == suit:
        return False
    state['up_select'] = suit
    user['activity_pt_scroll'] = {**user['activity_pt_scroll'], str(activity_id): state}
    return True


def claim_activity_pt_scroll_tasks(user: dict, request: dict) -> dict:
    """整批领取本期任务和可兑的全部票，客户端自行展示普通任务奖励。"""
    from .battle_rewards import grant_rewards
    from .gameplay_data import client_catalog
    from .task_progress import claim_tasks
    activity_id = request['activity_id']
    state, stage = _saved_roulette(user, activity_id)
    catalog = activity_pt_scroll_catalog()
    times, ids = request['times'], request.get('assignment_id_list', [])
    limit = catalog['limit']
    if limit <= 0 or times != state['clear_times'] // limit or not (times or ids):
        raise ValueError('轮盘可领取次数不匹配')
    if ids:
        task_activity = catalog['tasks'].get(str(activity_id))
        valid = {row['id'] for row in client_catalog()['tasks'] if row['activity_id'] == task_activity}
        if not task_activity or not valid.issuperset(ids):
            raise ValueError('轮盘任务不属于本期活动')
        claim_tasks(user, ids)
    rewards = []
    if times:
        item_id, amount = stage['cost']
        if item_id <= 0 or amount <= 0:
            raise ValueError('轮盘票券配置无效')
        rewards.append({'id': item_id, 'num': amount * times})
        grant_rewards(user, rewards)
        state['clear_times'] %= limit
        save_activity_pt_scroll_state(user, activity_id, state)
    return {'result': 0, 'reward_list': rewards}


def activity_pt_scroll_pushes(user: dict) -> list[tuple]:
    """返回当前账号已有轮盘活动的完整页面状态。"""
    states = user.get('activity_pt_scroll', {})
    if not isinstance(states, dict):
        return []
    result = []
    for activity_id in sorted(states, key=int):
        state = activity_pt_scroll_state(user, int(activity_id))
        result.append((76151, {'activity_id': int(activity_id), **state}))
    return result


def activity_pt_scroll_push(user: dict, activity_id: int) -> tuple:
    """生成单个轮盘活动的协议推送，确保响应携带最新清关记录。"""
    state = activity_pt_scroll_state(user, activity_id)
    return 76151, {'activity_id': activity_id, **state}
