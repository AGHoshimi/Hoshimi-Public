"""噬神者天父讨伐、累计伤害及试用角色天赋。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .server_clock import business_day

_ACTIVITY = 343751


@lru_cache(maxsize=1)
def _rules() -> dict:
    """按客户端难度顺序读取血量、总部经验门槛和两个天赋槽的击杀条件。"""
    return read_client_data("""(function()
        local definitions=require('ActivityGodEaterWeekBossCfg')
        local talents=require('TalentTreeCfg')
        local heroes=require('HeroStandardSystemCfg')
        local levels=require('ActivityGodEaterLevelCfg')
        local conditions=require('ConditionCfg')
        local settings=require('GameSetting').activity_god_eater_week_boss.value
        local result={bosses={},heroes={}}
        for _,stage in ipairs(settings) do
            local condition=conditions[stage[4]]
            assert(condition.type==12102)
            result.bosses[#result.bosses+1]={stage=stage[1],hp=stage[2],exp=levels[condition.params[1]].all_exp}
        end
        for _,id in ipairs(definitions.all) do
            local row=definitions[id]
            local hero={id=id,trial=row.hero_id,hero=heroes[row.hero_id].hero_id,talents={}}
            for slot,list in ipairs(row.talent_list) do
                for _,key in ipairs(list) do
                    local gate=conditions[talents[key].unlock_condition[1]]
                    assert(not gate or gate.type==12103)
                    hero.talents[#hero.talents+1]={id=key,slot=slot,requires=gate and gate.params[1] or 0}
                end
            end
            result.heroes[#result.heroes+1]=hero
        end
        return result
    end)()""")


def _opened(activities: list) -> bool:
    """校验首领活动模板和实际开放窗口。"""
    now = int(time.time())
    return any(row['activity_id'] == _ACTIVITY and row['template'] == 375 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now+1) for row in activities)


def _allowed(hero: dict, slot: int, talent: int, kills: int) -> bool:
    """指定槽可卸下天赋，装备时必须同时满足角色归属和击杀条件。"""
    return slot in (1, 2) and (talent == 0 or any(
        entry['id'] == talent and entry['slot'] == slot and entry['requires'] <= kills
        for entry in hero['talents']))


def _read(user: dict) -> tuple[dict, int]:
    """校验按难度排列的累计伤害、连续击杀和试用角色天赋，拒绝损坏的领奖依据。"""
    cfg = _rules()
    state = user.get('week_boss', {})
    if not isinstance(state, dict):
        raise ValueError('天父进度无效')
    if 'week_boss' not in user:
        state = dict(hero_id=0, boss_info_list=[dict(stage_id=row['stage'], boss_hp=0) for row in cfg['bosses']],
                     hero_info_list=[dict(id=row['id'], value=0, talent_id_1=0, talent_id_2=0) for row in cfg['heroes']])
    bosses, heroes = state.get('boss_info_list'), state.get('hero_info_list')
    if (not isinstance(bosses, list) or len(bosses) != len(cfg['bosses'])
            or not isinstance(heroes, list) or len(heroes) != len(cfg['heroes'])
            or type(state.get('hero_id')) is not int or state['hero_id'] not in (0, *(hero['trial'] for hero in cfg['heroes']))):
        raise ValueError('天父进度不完整')
    kills = 0
    for index, (entry, rule) in enumerate(zip(bosses, cfg['bosses'])):
        if (not isinstance(entry, dict) or type(entry.get('stage_id')) is not int or entry['stage_id'] != rule['stage']
                or type(entry.get('boss_hp')) is not int or not 0 <= entry['boss_hp'] <= rule['hp']
                or entry['boss_hp'] and index != kills):
            raise ValueError('首领伤害无效')
        kills += int(entry['boss_hp'] == rule['hp'])
    for entry, rule in zip(heroes, cfg['heroes']):
        if (not isinstance(entry, dict) or type(entry.get('id')) is not int or entry['id'] != rule['id']
                or type(entry.get('value')) is not int or not 0 <= entry['value'] <= 0xffffffff):
            raise ValueError('试用角色进度无效')
        for slot in (1, 2):
            talent = entry.get(f'talent_id_{slot}')
            if type(talent) is not int or not _allowed(rule, slot, talent, kills):
                raise ValueError('天赋记录无效')
    return state, kills


@lru_cache(maxsize=1)
def _daily_catalog() -> list:
    """按主活动的普通子活动顺序与客户端四个关卡按钮配对。"""
    return read_client_data("""(function()
        local activities=require('ActivityCfg')
        local stages=require('ActivityGodEaterDailyMonsterCfg')
        local children={}
        for _,id in ipairs(activities[343751].sub_activity_list) do
            if activities[id].activity_template==372 then children[#children+1]=id end
        end
        assert(#children==#stages.all)
        local result={}
        for index,id in ipairs(stages.all) do
            result[#result+1]={stage=id,child=children[index],days=stages[id].open_days}
        end
        return result
    end)()""")


def _daily_stages(user: dict, activities: list, now: int) -> list[int]:
    """按活动日和子活动窗口筛选普通关，先校验旧档再清理昨日通关标记。"""
    parent = next(row for row in activities if row['activity_id'] == _ACTIVITY)
    children = set(parent['sub_activity_id_list'])
    catalog = _daily_catalog()
    if not any(row['child'] in children for row in catalog):
        return []
    visible = {row['activity_id'] for row in activities if row['template'] == 372 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now+1)}
    today = business_day(now)
    state = user.get('week_daily', {'start': business_day(parent.get('start_time', now)), 'day': today, 'cleared': []})
    if (not isinstance(state, dict) or type(state.get('day')) is not int or type(state.get('start')) is not int
            or not 0 < state['start'] <= state['day'] <= today):
        raise ValueError('普通讨伐日期无效')
    previous = state['day'] - state['start'] + 1
    known = {row['stage'] for row in catalog if previous in row['days']}
    cleared = state.get('cleared')
    if (not isinstance(cleared, list) or any(type(stage) is not int or stage not in known for stage in cleared)
            or len(cleared) != len(set(cleared))):
        raise ValueError('普通讨伐记录无效')
    if today != state['day']:
        state.update(day=today, cleared=[])
    user['week_daily'] = state
    current = today - state['start'] + 1
    return [row['stage'] for row in catalog if current in row['days']
            and row['child'] in children and row['child'] in visible]


def week_daily_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """登录与战后恢复普通关首通页，日更只在业务日变化时推送。"""
    if not _opened(activities):
        return []
    now = int(time.time())
    state = user.get('week_daily')
    if daily and isinstance(state, dict) and state.get('day') == business_day(now):
        return []
    try:
        stages = _daily_stages(user, activities, now)
    except ValueError:
        return []
    if daily and 'week_daily' not in user:
        return []
    rows = [{'stage_id': stage, 'first_pass': int(stage in user['week_daily']['cleared'])} for stage in stages]
    return [(87001, {'activity_id': _ACTIVITY, 'data': rows})]


def week_boss_pushes(user: dict, activities: list) -> list:
    """登录和战后按难度下发已消耗的血量及角色天赋。"""
    if not _opened(activities):
        return []
    try:
        state, _ = _read(user)
    except ValueError:
        return []
    return [(79501, dict(state, activity_id=_ACTIVITY)), *week_daily_pushes(user, activities)]


def week_boss_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按角色序号和槽位装备或卸下天赋，客户端使用原请求更新界面。"""
    if command != 79502 or request['activity_id'] != _ACTIVITY or not _opened(build_available_activities()):
        raise ValueError('天父讨伐未开放')
    state, kills = _read(user)
    slot, talent = request['index'], request['talent_id']
    for rule, entry in zip(_rules()['heroes'], state['hero_info_list']):
        if rule['id'] == request['id'] and _allowed(rule, slot, talent, kills):
            entry[f'talent_id_{slot}'] = talent
            user['week_boss'] = state
            return {'result': 0}, []
    raise ValueError('角色、天赋槽或击杀条件无效')


def check_week_boss(user: dict, common: dict, stage: int, replay: bool = False, started: int = 0) -> tuple:
    """核对单人试用队伍、首领难度或普通关日历，已结算的重放允许目标已完成。"""
    activities = build_available_activities()
    if (common.get('activity_id') != _ACTIVITY or not _opened(activities)
            or common.get('battle_times', 0) > 1 or stage != common['dest']):
        raise ValueError('天父讨伐未开放或关卡无效')
    cfg = _rules()
    state, kills = _read(user)
    team = [row for row in common['hero_list'] if row['hero_id']]
    if len(team) != 1 or team[0]['hero_type'] != 2:
        raise ValueError('仅允许单名活动试用角色')
    hero = next((row for row in cfg['heroes'] if row['trial'] == team[0]['hero_id']), None)
    index = next((pos for pos, row in enumerate(cfg['bosses']) if row['stage'] == stage), None)
    if hero is None:
        raise ValueError('试用角色不可用')
    if index is None:
        now = int(time.time())
        if (stage not in _daily_stages(user, activities, now)
                or started and business_day(started) != business_day(now)
                or not replay and stage in user['week_daily']['cleared']):
            raise ValueError('普通讨伐未开放、已跨日或已通关')
    elif not replay and (index != kills or build_currency_balances(user)[74] < cfg['bosses'][index]['exp']):
        raise ValueError('天父难度不可用')
    return state, index, hero, stage


def settle_week_boss(user: dict, challenge: tuple, result: int, info: dict) -> int:
    """普通关每日仅结算一次胜利，首领累计本场有效伤害，击杀时才进入胜利发奖流程。"""
    if result == 3:
        return result
    state, index, hero, stage = challenge
    if index is None:
        if result not in (1, 2) or not 0 < info.get('2', 0) <= 0x7fffffff:
            raise ValueError('普通讨伐战报无效')
        if result == 1:
            user['week_daily']['cleared'].append(stage)
        state['hero_id'] = hero['trial']
        user['week_boss'] = state
        return result
    entries = [row for row in info.get('characters', []) if row.get('1') or row.get('4')]
    if (result not in (1, 2) or not 0 < info.get('2', 0) <= 0x7fffffff or len(entries) != 1
            or entries[0].get('1') not in (hero['hero'], hero['trial'])):
        raise ValueError('天父战报计时或角色无效')
    damage = entries[0].get('4', 0)
    if type(damage) is not int or not 0 <= damage < 2**63:
        raise ValueError('天父伤害无效')
    boss = state['boss_info_list'][index]
    limit = _rules()['bosses'][index]['hp']
    applied = min(damage, limit - boss['boss_hp'])
    boss['boss_hp'] += applied
    record = next(row for row in state['hero_info_list'] if row['id'] == hero['id'])
    record['value'] += applied
    if record['value'] > 0xffffffff:
        raise ValueError('试用角色累计伤害溢出')
    state['hero_id'] = hero['trial']
    user['week_boss'] = state
    return 1 if boss['boss_hp'] == limit else 2
