"""弥弥观测站初始化、派遣、养成与领奖事务。"""

from copy import deepcopy
from functools import lru_cache
import random
import time

from .battle_rewards import grant_rewards, inventory_pushes, spend_items
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .server_clock import business_day
from .task_progress import update_task_progress

EXPLORE_COMMANDS = {67002, 67004, 67006, 67008, 67010, 67012}


@lru_cache(maxsize=1)
def explore_catalog() -> dict:
    """读取当前客户端的等级、地区、弥弥与技能配置。"""
    return read_client_data('''(function()
        local r={}
        for _,name in ipairs({'ExploreLevelCfg','ExploreAreaCfg','ExploreEventCfg','ExploreMeowCfg',
                'ExploreMeowSkillCfg','ExploreMeowInbornCfg','ExploringEventCfg'}) do
            local c=require(name); local rows={}
            for _,id in ipairs(c.all) do rows[#rows+1]=c[id] end
            r[name]=rows
        end
        r.weekly_rates=require('GameSetting').explore_accumulation_multiplying_power.value
        return r
    end)()''')


def explore_level(user: dict) -> dict:
    """按累计观测经验计算等级，与原始客户端逐级扣经验一致。"""
    experience = build_currency_balances(user).get(53, 0)
    levels = explore_catalog()['ExploreLevelCfg']
    for level in levels:
        if not level['exp'] or experience < level['exp']:
            return level
        experience -= level['exp']
    return levels[-1]


def explore_state(user: dict) -> dict:
    """补齐有效初始状态，按北京时间业务日刷新每日与每周标记。"""
    state = user.setdefault('admin_cat_explore', {})
    default = {'mimir': [{'mimir_id': 10001, 'skill': [{'skill_id': 10001, 'skill_level': 1}]}],
               'explore_queue': [], 'weekly_time': 0, 'daily_time': 0,
               'weekly_reward_state': 0, 'weekly_scene_open': 0, 'total_explore_c': 0}
    for key, value in default.items():
        state.setdefault(key, deepcopy(value))
    day = business_day(int(time.time()))
    week = (day + 3) // 7
    if state.get('week', week) != week:
        state.update(weekly_time=0, weekly_reward_state=0, weekly_scene_open=0)
    if state.get('day', day) != day:
        state['daily_time'] = 0
    state.update(day=day, week=week)
    return state


def explore_data(user: dict) -> dict:
    """仅输出 67001 的协议字段, 日期和待领奖励的技能等级留在存档."""
    state = explore_state(user)
    data = {key: deepcopy(state[key]) for key in ('mimir', 'explore_queue', 'weekly_time',
            'daily_time', 'weekly_reward_state', 'weekly_scene_open', 'total_explore_c')}
    for row in data['explore_queue']:
        row.pop('settled_skill_level', None)
        row.pop('income_event_id', None)
    return data


def _config(name: str, identifier: int) -> dict:
    """只接受当前配置存在的编号。"""
    row = next((row for row in explore_catalog()[name] if row['id'] == identifier), None)
    if row is None:
        raise ValueError('观测站配置编号无效')
    return row


def _costs(rows) -> list[dict]:
    """把客户端的成对物品配置转换为统一扣费格式。"""
    return [{'id': item, 'num': amount} for item, amount in rows]


def _roll_income_event(area: dict) -> int:
    """按地区概率至多抽取一次收益事件, 候选池内等概率选择."""
    probability = area.get('event_probability', 0)
    if type(probability) is not int or not 0 <= probability <= 100:
        raise ValueError('观测站事件概率配置无效')
    if probability == 0 or random.randrange(100) >= probability:
        return 0
    candidates = area.get('event', [])
    if not candidates:
        raise ValueError('观测站事件候选池为空')
    for key in candidates:
        event = _config('ExploreEventCfg', key)
        effect = event.get('effect', [])
        if (not isinstance(effect, list) or len(effect) != 2 or type(effect[0]) is not int
                or effect[0] not in (1, 2) or type(effect[1]) is not int or not 0 <= effect[1] <= 0xffffffff):
            raise ValueError('观测站事件效果配置无效')
    return random.choice(candidates)


def _event_bonus(event_id: int, item: int) -> int:
    """收益事件以百分比加算到对应探索代币或探索经验."""
    if not event_id:
        return 0
    event = _config('ExploreEventCfg', event_id)
    kind, percent = event['effect']
    return percent if (kind == 1 and item == 56) or (kind == 2 and item == 53) else 0


def _upgrade_mimir(user: dict, state: dict, request: dict) -> int:
    """探索中返回专用提示, 已结束的派遣按首次升级前的技能等级结算."""
    cat_id = request['mimir_id']
    owned = next((row for row in state['mimir'] if row['mimir_id'] == cat_id), None)
    if owned is None:
        return 23000
    skill_id = _config('ExploreMeowCfg', cat_id)['skill']
    if request['skill_id'] != skill_id or not owned.get('skill') or owned['skill'][0]['skill_id'] != skill_id:
        raise ValueError('弥弥技能无效')
    pending = [row for row in state['explore_queue'] if row['mimir_id'] == cat_id]
    now = int(time.time())
    if any(row['stop_time'] > now for row in pending):
        return 358022
    skill = _config('ExploreMeowSkillCfg', skill_id)
    current = owned['skill'][0]['skill_level']
    if current < 1:
        raise ValueError('弥弥技能等级无效')
    if current >= len(skill['skill_effect']):
        return 2703
    costs = _costs(skill['skill_up_consume'][current - 1])
    balances = build_currency_balances(user)
    if any(cost['id'] in balances and balances[cost['id']] < cost['num'] for cost in costs):
        return 2116
    spend_items(user, costs)
    for row in pending:
        row.setdefault('settled_skill_level', current)
    owned['skill'][0]['skill_level'] = current + 1
    return 0


def explore_request(user: dict, command: int, request: dict) -> tuple[dict, list[tuple]]:
    """校验观测站操作, 拒绝时仅返回错误码, 领取时使用本次派遣的技能等级."""
    state, level = explore_state(user), explore_level(user)
    response = {'result': 0}
    if command == 67012:
        state['weekly_scene_open'] = 1
    elif command == 67010:
        cat = _config('ExploreMeowCfg', request['mimir_id'])
        if cat['id'] not in level['meow'] or any(
                amount > state['total_explore_c'] for _, amount in cat['unlock_condition']):
            raise ValueError('弥弥解锁条件未满足')
        if any(row['mimir_id'] == cat['id'] for row in state['mimir']):
            raise ValueError('弥弥已解锁')
        spend_items(user, _costs(cat['consume']))
        state['mimir'].append({'mimir_id': cat['id'],
                               'skill': [{'skill_id': cat['skill'], 'skill_level': 1}]})
    elif command == 67002:
        result = _upgrade_mimir(user, state, request)
        if result:
            return {'result': result}, []
    elif command == 67004:
        area = _config('ExploreAreaCfg', request['area_id'])
        cat, hours = request['mimir_id'], request['hour_time']
        if area['id'] not in level['area'] or hours not in (4, 8, 10, 12, 20) or hours > level['time']:
            raise ValueError('地区或派遣时长尚未解锁')
        if not any(row['mimir_id'] == cat for row in state['mimir']):
            raise ValueError('弥弥尚未解锁')
        queue = state['explore_queue']
        if len(queue) >= level['amount'] or any(
                row['area_id'] == area['id'] or row['mimir_id'] == cat for row in queue):
            raise ValueError('地区、弥弥或派遣队列已被占用')
        now = int(time.time())
        queue.append({'area_id': area['id'], 'mimir_id': cat, 'start_time': now,
                      'stop_time': now + hours * 3600, 'target_explore_hour': hours, 'explore_event': [],
                      'income_event_id': _roll_income_event(area)})
        # 「派遣管理喵探索」只按成功进入派遣队列计数，领取奖励不重复推进。
        update_task_progress(user, 9)
    elif command == 67006:
        queue = state['explore_queue']
        dispatched = next((row for row in queue if row['area_id'] == request['area_id']), None)
        if dispatched is None or dispatched['stop_time'] > int(time.time()):
            raise ValueError('该地区没有已完成的派遣')
        area = _config('ExploreAreaCfg', dispatched['area_id'])
        cat = _config('ExploreMeowCfg', dispatched['mimir_id'])
        inborn = _config('ExploreMeowInbornCfg', cat['inborn'])['inborn_effect']
        skill = _config('ExploreMeowSkillCfg', cat['skill'])
        owned = next(row for row in state['mimir'] if row['mimir_id'] == cat['id'])
        hours = dispatched['target_explore_hour']
        event_id = dispatched.get('income_event_id')
        if event_id is None:
            event_id = _roll_income_event(area)
        if type(event_id) is not int or event_id and event_id not in area['event']:
            raise ValueError('观测站收益事件无效')
        base_rate = inborn[1] if area['id'] == inborn[0] else 0
        skill_type = skill['skill_type']
        applies = skill_type == 5 or skill_type in (1, 2) and hours <= 8 or skill_type in (3, 4) and hours > 8
        bonus = 0
        if applies:
            skill_level = dispatched.get('settled_skill_level', owned['skill'][0]['skill_level'])
            if not 1 <= skill_level <= len(skill['skill_effect']):
                raise ValueError('弥弥结算技能等级无效')
            bonus = skill['skill_effect'][skill_level - 1]
        rewards = []
        for item, amount in area['reward']:
            extra = bonus if (item == 53 and skill_type in (2, 4, 5)
                              or item != 53 and skill_type in (1, 3, 5)) else 0
            income = _event_bonus(event_id, item)
            rewards.append({'id': item, 'num': amount * hours * (100 + base_rate + extra + income) // 100})
        rewards.extend(_process_event_rewards(dispatched.get('explore_event', [])))
        grant_rewards(user, rewards)
        state['total_explore_c'] += sum(row['num'] for row in rewards if row['id'] == 56)
        if not state['daily_time'] and not state['weekly_reward_state']:
            state['weekly_time'] += 1
        state['daily_time'] = 1
        queue.remove(dispatched)
        response.update(event_id=event_id, reward_list=rewards)
    elif command == 67008:
        day = business_day(int(time.time()))
        weekday = (day + 3) % 7
        if weekday < 5 or not state['weekly_time'] or state['weekly_reward_state']:
            raise ValueError('本周累计奖励不可领取')
        rates = explore_catalog()['weekly_rates']
        rate = rates[min(state['weekly_time'], len(rates)) - 1]
        rewards = [{'id': item, 'num': amount * rate} for item, amount in level['accumulate_rewards']]
        grant_rewards(user, rewards)
        state.update(weekly_time=0, weekly_reward_state=1)
        response['reward_list'] = rewards
    else:
        raise ValueError('观测站请求未实现')
    # 派遣开始前置同步；其余操作在回调后同步，既保留结算所需旧队列，也刷新累计天数。
    pushes = inventory_pushes(user)
    pushes.append((67001, explore_data(user)))
    return response, pushes


def _process_event_rewards(events) -> list[dict]:
    """按旧派遣已保存的过程事件补发奖励, 不生成新的随机事件。"""
    if not isinstance(events, list):
        raise ValueError('观测站过程事件列表无效')
    catalog = {row['id']: row for row in explore_catalog()['ExploringEventCfg']}
    rewards = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('观测站过程事件无效')
        for key in ('time', 'address_id', 'content_id'):
            value = event.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
                raise ValueError('观测站过程事件字段无效')
        if event['address_id'] not in catalog or event['content_id'] not in catalog:
            raise ValueError('观测站过程事件配置无效')
        content = catalog[event['content_id']]
        if content['event_type'] != 3:
            continue
        rewards.extend({'id': item, 'num': amount} for item, amount in content['reward'])
    return rewards
