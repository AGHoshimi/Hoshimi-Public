"""掌厨来也的菜肴进度、每六分钟营业报酬和周四刷新。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

_ACTIVITY = 313551
_WEEK = 7 * 86400
_OFFSET = 3 * 3600


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从本机表读取顾客、主线前置、加成及周上限。"""
    rows = read_client_data("""(function()
        local setting=require('GameSetting')
        local stages=require('ActivityAutoCookStageCfg')
        local boosts=require('ActivityAutoCookSpeedCfg')
        local conditions=require('ConditionCfg')
        local result={limit=setting.auto_cook_default_max.value[1],initial=setting.auto_cook_default_reward.value[1],
            weekly=setting.auto_cook_item_week_max.value[1],stages={},boosts={}}
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            if row.activity_id==313551 then
                local condition=conditions[row.condition]
                assert(condition.type==11802)
                result.stages[#result.stages+1]={id=id,hero=row.hero,quest=condition.params[1]}
            end
        end
        for _,id in ipairs(boosts.all) do
            local row=boosts[id]
            if row.activity_id==313551 then
                local condition=conditions[row.condition]
                assert(condition.type==11801 or condition.type==11802)
                result.boosts[#result.boosts+1]={id=id,stage=condition.type==11801,target=condition.params[1],
                    speed=row.speed,limit=row.limit}
            end
        end
        return result
    end)()""")
    rows['stages'] = {row['id']: row for row in rows['stages']}
    return rows


def _open(activities: list[dict], now: int, stage: int = 0) -> bool:
    """主活动须归属春节箱庭，制作时另查关卡归属及开放窗口。"""
    active = {row['activity_id']: row for row in activities if row['activity_id'] in (313641, _ACTIVITY, stage)
              and row.get('state') == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    world, main = active.get(313641, {}), active.get(_ACTIVITY, {})
    return (world.get('template') == 364 and _ACTIVITY in world['sub_activity_id_list']
            and main.get('template') == 355 and (not stage or
            stage in main['sub_activity_id_list'] and active.get(stage, {}).get('template') == 356))


def _done(user: dict, quest: int) -> bool:
    """只有已提交的主线满足制作或加成条件。"""
    return user.get('resident_world', {}).get('quests', {}).get(str(quest), {}).get('status') == 9


def _rates(user: dict, stages: dict) -> tuple[list[int], int, int]:
    """每条加成只计算一次，同一道菜重做不叠加速度或容量。"""
    rules = _rules()
    active = [row for row in rules['boosts']
              if (str(row['target']) in stages if row['stage'] else _done(user, row['target']))]
    return ([row['id'] for row in active], sum(row['speed'] for row in active),
            rules['limit'] + sum(row['limit'] for row in active))


def completed_dishes(user: dict) -> int:
    """只统计已解锁、具有合法完成记录的不同菜肴。"""
    state = user.get('auto_cook')
    if not isinstance(state, dict) or not isinstance(state.get('stages'), dict):
        return 0
    stages = state['stages']
    return sum(type(stages.get(str(stage))) is int and 0 < stages[str(stage)] <= 0xffffffff
               and _done(user, row['quest']) for stage, row in _rules()['stages'].items())


def _settle(user: dict, now: int) -> dict:
    """旧速率只结算完整的六分钟，周四五点重置周领取额，保留未领报酬。"""
    rules = _rules()
    state = user.get('auto_cook', {'timestamp': now, 'profit_num': rules['initial'],
                                   'week_token_num': 0, 'token_rate': 0, 'stages': {}})
    if not isinstance(state, dict) or not isinstance(state.get('stages'), dict):
        raise ValueError('饭堂存档无效')
    if len(state['stages']) != completed_dishes(user):
        raise ValueError('饭堂关卡记录无效')
    if any(type(state.get(key)) is not int or state[key] < 0
           for key in ('timestamp', 'profit_num', 'week_token_num', 'token_rate')):
        raise ValueError('饭堂收益记录无效')
    _, rate, limit = _rates(user, state['stages'])
    stamp, profit, earned = state['timestamp'], state['profit_num'], state['week_token_num']
    old_rate = state['token_rate']
    if not 0 < stamp <= now or old_rate > rate or profit > limit or profit + earned > rules['weekly']:
        raise ValueError('饭堂收益或时间无效')
    week = (now + _OFFSET) // _WEEK * _WEEK - _OFFSET
    if stamp < week:
        if stamp <= week - _WEEK:
            earned = 0
        profit = min(limit, rules['weekly'] - earned, profit + (week - stamp) // 360 * old_rate)
        stamp, earned = week, 0
    steps = (now - stamp) // 360
    profit = min(limit, rules['weekly'] - earned, profit + steps * old_rate)
    state.update(timestamp=stamp + steps * 360, profit_num=profit, week_token_num=earned, token_rate=rate)
    user['auto_cook'] = state
    return state


def _page(user: dict, state: dict) -> dict:
    """以配置顺序恢复营业加成与每道菜的完成次数。"""
    stages = state['stages']
    boosts, rate, capacity = _rates(user, stages)
    state['token_rate'] = rate
    return {'rate_list': boosts, 'token_rate': rate, 'profit_max': capacity,
            'timestamp': state['timestamp'], 'week_token_num': state['week_token_num'],
            'profit_num': state['profit_num'], 'stage_info_list': [
                {'stage_id': stage, 'stage_num': stages[str(stage)]}
                for stage in _rules()['stages'] if str(stage) in stages]}


def auto_cook_pushes(user: dict, activities: list[dict]) -> list:
    """登录及主线领奖后更新营业页，未解锁时不启动收益计时。"""
    now = int(time.time())
    if not _open(activities, now) or not _done(user, 10105):
        return []
    try:
        state = _settle(user, now)
    except ValueError:
        return []
    return [(86025, {'activity_id': _ACTIVITY, 'data': _page(user, state)})]


def auto_cook_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """首次制作更新箱庭和盖章进度, 领取时将已累积报酬一次性转入余额."""
    now = int(time.time())
    stage = request.get('stage_id', 0)
    if not _open(build_available_activities(), now, stage) or not _done(user, 10105):
        raise ValueError('饭堂未开放')
    state = _settle(user, now)
    if command == 86018:
        row = _rules()['stages'].get(stage)
        if not row or request['hero_id'] != row['hero'] or not _done(user, row['quest']):
            raise ValueError('菜肴未解锁或顾客不匹配')
        key = str(stage)
        count = state['stages'].get(key, 0)
        if count >= 0xffffffff:
            raise ValueError('制作次数超限')
        state['stages'][key] = count + 1
        pushes = [(86025, {'activity_id': _ACTIVITY, 'data': _page(user, state)})]
        if not count:
            from .resident_world import world_data
            from .spring_stamp import update_stamp_tasks
            pushes.append((28803, world_data(user)))
            if update_stamp_tasks(user, build_available_activities()):
                from .gameplay_data import task_data
                pushes.append((28001, task_data(user)))
        return {'result': 0}, pushes
    if request['activity_id'] != _ACTIVITY or not state['profit_num']:
        raise ValueError('暂无可领报酬')
    tokens = give_items(user, [{'id': 54116, 'num': state['profit_num']}])
    state['week_token_num'] += state['profit_num']
    state['profit_num'] = 0
    return {'result': 0, 'token_list': tokens, 'data': _page(user, state)}, inventory_pushes(user)
