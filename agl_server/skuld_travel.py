"""诗蔻蒂出游的即时返回、珍藏回忆和一次性任务奖励。"""

from copy import deepcopy
from functools import lru_cache

from .battle_rewards import grant_rewards, inventory_pushes
from .chapter_maps import cleared_stage
from .gameplay_protocol import read_client_data

SKULD_TRAVEL_COMMANDS = {24020, 24022, 24024, 24026}
ATTRIBUTES = ('memory', 'favorite', 'trust', 'mood')


@lru_cache(maxsize=1)
def travel_catalog() -> dict:
    """只读取主线入口、属性门槛、收集条件和奖励，不加载剧情文本。"""
    return read_client_data('''(function()
        local settings=require('GameSetting')
        local result={base=settings.travel_skuld_attrib_base.value,maximum=settings.travel_skuld_attrib_max.value,
            unlock=settings.travel_skuld_unlock.value[1],destroy=settings.travel_skuld_destroy.value[1],
            reveal=settings.travel_skuld_new_ending.value[1],final=settings.travel_skuld_new_ending_stage_id.value[1],
            plots={},endings={},tasks={}}
        local stories=require('TravelSkuldStoryCfg')
        local items=require('TravelSkuldItemCfg')
        for _,id in ipairs(stories.all) do
            local row=stories[id]
            result.plots[id]={need=items[row.item_id].unlock,gains=row.attrib_reward}
        end
        local endings=require('TravelSkuldEndingCfg')
        for _,id in ipairs(endings.all) do
            local row=endings[id]
            if row.hide==1 then result.hidden=id
            else result.endings[id]={need=row.unlock_attrib,plots=row.unlock_story_collect} end
        end
        local tasks=require('TravelSkuldRewardCfg')
        for _,id in ipairs(tasks.all) do
            local row=tasks[id]
            result.tasks[id]={kind=row.condition[1],count=row.condition[2],items=row.reward_item_list}
        end
        return result
    end)()''')


def travel_data(user: dict) -> dict:
    """旧档按初始属性展示，登录不提前创建收集或领奖记录。"""
    state = dict(zip(ATTRIBUTES, travel_catalog()['base'], strict=True))
    state.update(travel_state=0, plot_id=0, plot_list=[], complete_ending=[], complete_task=[])
    state.update(user.get('skuld_travel', {}))
    return state


def validate_travel_story(user: dict, stage: int) -> None:
    """普通账号首次播放隐藏结局前须开启对应回忆，已通关旧档仍可回看。"""
    catalog = travel_catalog()
    if stage == catalog['final'] and user.get('account_template') == 'normal' and not cleared_stage(user, stage):
        if catalog['hidden'] not in user.get('skuld_travel', {}).get('complete_ending', []):
            raise ValueError('尚未开启隐藏回忆')


def _meets_attributes(state: dict, need: list) -> bool:
    """按客户端四项属性顺序逐项核对。"""
    return all(state[key] >= target for key, target in zip(ATTRIBUTES, need, strict=True))


def _travel(user: dict, state: dict, plot: int) -> None:
    """出游立即返回，重游仍增长属性，同一事件只计一次。"""
    catalog = travel_catalog()
    if user.get('account_template') == 'normal' and cleared_stage(user, catalog['destroy']) and not cleared_stage(user, catalog['final']):
        raise ValueError('请先完成隐藏结局')
    story = catalog['plots'].get(str(plot))
    if state['travel_state'] != 0 or not story or not _meets_attributes(state, story['need']):
        raise ValueError('当前无法选择该出游事件')
    for index, amount in story['gains']:
        key = ATTRIBUTES[index - 1]
        state[key] = min(catalog['maximum'][index - 1], state[key] + amount)
    if plot not in state['plot_list']:
        state['plot_list'] = [*state['plot_list'], plot]
    state.update(travel_state=2, plot_id=plot)


def _open_ending(user: dict, state: dict, ending: int) -> None:
    """普通回忆要求属性和事件，隐藏回忆按主线进度开放。"""
    catalog = travel_catalog()
    if ending == catalog['hidden']:
        available = user.get('account_template') != 'normal' or cleared_stage(user, catalog['reveal'])
    else:
        row = catalog['endings'].get(str(ending))
        available = row and _meets_attributes(state, row['need']) and all(plot in state['plot_list'] for plot in row['plots'])
    if not available or ending in state['complete_ending']:
        raise ValueError('回忆未解锁或已开启')
    state['complete_ending'] = [*state['complete_ending'], ending]


def _claim_task(state: dict, task: int) -> list[dict]:
    """只按已收录的不同事件或结局计数，奖励取自任务配置。"""
    row = travel_catalog()['tasks'].get(str(task))
    if not row or task in state['complete_task']:
        raise ValueError('出游任务无效或已领取')
    key = {1: 'plot_list', 2: 'complete_ending'}[row['kind']]
    if len(set(state[key])) < row['count']:
        raise ValueError('出游任务尚未完成')
    state['complete_task'] = [*state['complete_task'], task]
    return [{'id': item, 'num': amount} for item, amount in row['items']]


def travel_request(user: dict, command: int, request: dict) -> tuple[dict, dict, list]:
    """先构造独立的变更与推送，只有发奖时才复制会被库存逻辑修改的账号。"""
    if user.get('account_template') == 'normal' and not cleared_stage(user, travel_catalog()['unlock']):
        raise ValueError('尚未解锁诗蔻蒂出游')
    state = travel_data(user)
    response = {'result': 0}
    pushes = []
    if command == 24020:
        _travel(user, state, request['plot_id'])
        pushes.append((24019, state))
    elif command == 24022:
        _open_ending(user, state, request['ending_id'])
    elif command == 24024:
        response['reward_list'] = _claim_task(state, request['task_id'])
        user = deepcopy(user)
        grant_rewards(user, response['reward_list'])
        pushes = inventory_pushes(user)
    elif command == 24026:
        if state['travel_state'] != 2:
            raise ValueError('没有待阅读的出游结果')
        state.update(travel_state=0, plot_id=0)
    return dict(user, skuld_travel=state), response, pushes
