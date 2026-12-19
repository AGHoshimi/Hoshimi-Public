"""守宝奇兵的拳击词缀、奇珍争夺战和猎区狙击。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_progress import progress
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day

_MAIN, _FIGHT, _TUG, _SHOOT = 293311, 293321, 293341, 293361


@lru_cache(maxsize=1)
def _rules() -> dict:
    """读取拳击队伍、珍宝组合和气氛值，按活动配置索引拔河及射击奖励。"""
    rules = read_client_data("""(function()
        local settings=require('GameSetting')
        local function value(key) return settings['activity_kali_'..key].value end
        local result={base=value('base_affix'),first=value('first_affix')[1],cost=value('cost_item'),
            lucky=value('lucky_num'),maximum=value('lucky_Max')[1],limits=value('shot_game_coin_num'),
            scores=value('shot_game_reward'),combos={},tug={},fight={}}
        local effects=require('ActivitykaliaffixCfg')
        for _,id in ipairs(effects.all) do
            table.insert(result.combos,{id=id,affixes=effects[id].combine})
        end
        local games=require('ActivityKaliGameStageCfg')
        for _,id in ipairs(games.all) do
            local row=games[id]
            table.insert(result.tug,{id=id,activity=row.activity_id,previous=row.pre_stage,rewards=row.reward})
        end
        local stages=require('ActivityKaliStageCfg')
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            local stage=require('BattleCoreKaliCfg')[row.stage_id]
            table.insert(result.fight,{id=row.stage_id,activity=row.activity_id,previous=row.pre_stage,trial=stage.hero_list[1][2]})
        end
        return result
    end)()""")
    rules['combos'] = {row['id']: row['affixes'] for row in rules['combos']}
    for key in ('tug', 'fight'):
        rules[key] = {row['id']: row for row in rules[key]}
    return rules


def _schedule(activities: list, now: int) -> set:
    """按实际主子关系和开放时间校验分区，关卡还需通过各自的子活动窗口。"""
    rows = {row['activity_id']: row for row in activities if 293311 <= row['activity_id'] <= 293361
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = rows.get(_MAIN)
    if not parent or parent['template'] != 331:
        return set()
    opened = set()
    for branch, template in ((_FIGHT, 332), (_TUG, 334), (_SHOOT, 336)):
        row = rows.get(branch)
        if branch not in parent['sub_activity_id_list'] or not row or row['template'] != template:
            continue
        opened.add(branch)
        if branch != _SHOOT:
            opened.update(key for key in row['sub_activity_id_list'] if key in rows and rows[key]['template'] == template + 1)
    return opened


def _state(user: dict, today: int) -> tuple[dict, bool]:
    """保留首通和珍宝收藏，跨业务日仅清除当天词缀、免费次数及射击额度。"""
    rules = _rules()
    state = user.get('kali')
    if 'kali' not in user:
        state = dict(day=today, tug=[], today_coin=0, today_chip=0, affixes=[], collection=[], lucky=0, free=1)
        user['kali'] = state
        return state, True
    if not isinstance(state, dict):
        raise ValueError('守宝奇兵存档无效')
    limits = rules['limits']
    for key, maximum in (('day', today), ('today_coin', limits[0][1]), ('today_chip', limits[1][1]),
                         ('lucky', rules['maximum']), ('free', 1)):
        if type(state.get(key)) is not int or not 0 <= state[key] <= maximum:
            raise ValueError('守宝奇兵进度越界')
    for key, allowed in (('tug', rules['tug']), ('collection', rules['combos']), ('affixes', rules['base'])):
        values = state.get(key)
        if (not isinstance(values, list) or any(type(item) is not int or item not in allowed for item in values)
                or key != 'affixes' and len(set(values)) != len(values)):
            raise ValueError('守宝奇兵记录无效')
    if (state['tug'] != list(rules['tug'])[:len(state['tug'])]
            or len(state['affixes']) != (0 if state['free'] else 3)):
        raise ValueError('守宝奇兵关卡或词缀无效')
    changed = state['day'] != today
    if changed:
        state.update(day=today, affixes=[], free=1, today_coin=0, today_chip=0)
    return state, changed


def kali_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """只下发已通关的任务，跨日仅同步拳击词缀和射击额度。"""
    now = int(time.time())
    opened = _schedule(activities, now)
    if not opened:
        return []
    try:
        state, changed = _state(user, business_day(now))
    except ValueError:
        return []
    if daily and not changed:
        return []
    pushes = []
    if _FIGHT in opened:
        cleared = [dict(id=key, times=1) for key in _rules()['fight'] if progress(user, 79, key).get('clear_times', 0) > 0]
        pushes.append((84201, dict(activity_id=_FIGHT, today_affix_list=state['affixes'],
                                   collection=state['collection'], mission_list=cleared,
                                   lucky=state['lucky'], free=state['free'])))
    if _TUG in opened and not daily:
        pushes.append((84211, dict(activity_id=_TUG, mission_list=[dict(id=key, times=1) for key in state['tug']])))
    if _SHOOT in opened:
        pushes.append((84221, dict(activity_id=_SHOOT, today_coin=state['today_coin'], today_chip=state['today_chip'])))
    return pushes


def _roll(user: dict, state: dict) -> tuple:
    """首抽取配置组合，满气氛值保证珍宝，普通抽取按三个独立等概率槽位处理。"""
    rules = _rules()
    paid = not state['free']
    if paid:
        item, cost = rules['cost']
        spend_items(user, [dict(id=item, num=cost)])
    combos = rules['combos']
    if not state['collection']:
        effect = rules['first']
        affixes = combos[effect].copy()
    elif state['lucky'] == rules['maximum']:
        effect = random.choice(list(combos))
        affixes = combos[effect].copy()
    else:
        affixes = [random.choice(rules['base']) for _ in range(3)]
        effect = next((key for key, row in combos.items() if sorted(affixes) == sorted(row)), None)
    state.update(affixes=affixes, free=0)
    if effect is not None:
        if effect not in state['collection']:
            state['collection'].append(effect)
        state['lucky'] = 0
    else:
        state['lucky'] = min(rules['maximum'], state['lucky'] + random.randint(*rules['lucky']))
    return dict(result=0, affix_list=affixes, lucky=state['lucky']), inventory_pushes(user) if paid else []


def _shoot(state: dict, score: int) -> list:
    """分数取已达到的最高奖励档，两种掉落分别按当日剩余额度截断。"""
    if not 0 <= score <= 9999:
        raise ValueError('猎区狙击积分无效')
    rules = _rules()
    tier = max((row for row in rules['scores'] if row[0] <= score), key=lambda row: row[0], default=None)
    if not tier:
        return []
    fields = {rules['limits'][0][0]: 'today_coin', rules['limits'][1][0]: 'today_chip'}
    limits = dict(rules['limits'])
    items = []
    for item, amount in tier[1:]:
        field = fields[item]
        quantity = min(amount, limits[item] - state[field])
        if quantity:
            items.append((item, quantity))
            state[field] += quantity
    return items


def kali_request(user: dict, command: int, request: dict) -> tuple:
    """校验活动分区，拔河按前置关卡发一次奖励，狙击与词缀共享每日进度。"""
    now = int(time.time())
    opened = _schedule(build_available_activities(), now)
    activity = {84202: _FIGHT, 84212: _TUG, 84222: _SHOOT}.get(command)
    if activity not in opened or request.get('activity_id') != activity:
        raise ValueError('守宝奇兵分区未开放')
    state, _ = _state(user, business_day(now))
    if command == 84202:
        return _roll(user, state)
    if command == 84212:
        key = request.get('stage_id')
        stage = _rules()['tug'].get(key)
        if (not stage or stage['activity'] not in opened
                or stage['previous'] and stage['previous'] not in state['tug']):
            raise ValueError('奇珍争夺战关卡未解锁')
        items = []
        if key not in state['tug']:
            state['tug'].append(key)
            items = stage['rewards']
    else:
        items = _shoot(state, request.get('score', 0))
    rewards = give_items(user, [dict(id=item, num=num) for item, num in items]) if items else []
    return dict(result=0, item_list=rewards), inventory_pushes(user) if rewards else []


def check_kali_battle(user: dict, common: dict, stage_id: int) -> None:
    """开战和结算复核拳击子关、当天强化、单次挑战与配置中的试用队伍。"""
    now = int(time.time())
    opened = _schedule(build_available_activities(), now)
    stage = _rules()['fight'].get(stage_id)
    if (not stage or _FIGHT not in opened or stage['activity'] not in opened or common['dest'] != stage_id
            or common.get('activity_id', 0) not in (0, stage['activity']) or common.get('battle_times', 0) not in (0, 1)):
        raise ValueError('拳击斗场关卡、活动或倍率无效')
    if stage['previous'] and not progress(user, 79, stage['previous']).get('clear_times', 0):
        raise ValueError('拳击斗场前置关卡未通过')
    state, _ = _state(user, business_day(now))
    team = [(row['hero_type'], row['hero_id']) for row in common['hero_list'] if row['hero_id']]
    if not state['affixes'] or team != [(2, stage['trial'])]:
        raise ValueError('拳击斗场未抽取词缀或试用队伍不匹配')
