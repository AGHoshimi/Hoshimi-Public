"""按公会活动排期读取联合攻坚记录和结算奖励."""

from functools import lru_cache
from copy import deepcopy
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .guild_income import _credit_guild_income
from .item_catalog import give_items
from .local_guild import _guild, _guild_page
from .local_social import public_profile
from .server_clock import business_day

GUILD_BOSS_COMMANDS = {33000, 33004, 33006, 33008}


@lru_cache(maxsize=1)
def _rules() -> dict:
    """以客户端分数和百分比为奖励键, 保留各难度的解锁关系."""
    return read_client_data('''(function()
    local levels=require('ClubBossCfg')
    local settings=require('GameSetting')
    local pre=require('ClubBossPreposeCfg')
    local bosses=require('ClubBossIdCfg')
    local result={daily=pre[1].personal_reward,levels={},targets={},limits={},
        attempts=settings.club_boss_prepose_max.value[1],prepare=settings.club_boss_point_cal_pre_stage.value,
        challenge=settings.club_boss_point_cal.value}
    for _,id in ipairs(pre.all) do result.limits[id]=pre[id].point_max end
    for _,id in ipairs(bosses.all) do
        local b=bosses[id]
        result.targets[tostring(id)]={stage=b.stage_id,health=b.boss_hp}
    end
    for _,id in ipairs(levels.all) do
        local c=levels[id]
        local r={hp=c.boss_hp,bosses=c.boss_list,unlock=c.boss_level_unlock,personal={},team={}}
        for _,pair in ipairs(c.personal_reward) do r.personal[tostring(pair[1])]=pair[2] end
        for _,pair in ipairs(c.reward) do r.team[tostring(pair[1])]=pair[2] end
        result.levels[id]=r
    end
    return result
end)()''')


def _grant_guild_rewards(user: dict, pairs: list, now: int) -> list:
    """将公会资产记入收益账本, 仅将个人物品发往背包."""
    guild = user['local_guild']
    income, items, pushes = [], [], []
    for item, count in pairs:
        target = income if item in (52001, 52002, 52003) else items
        target.append(dict(id=item, num=count))
    if income:
        _credit_guild_income(guild, income, business_day(now))
        pushes.append(_guild_page(user, guild))
    if items:
        give_items(user, items)
        pushes.extend(inventory_pushes(user))
    return pushes


def _boss_state(guild: dict, cycle: int, now: int) -> dict:
    """换期保留解锁难度, 换日只重置前置关的次数和领取标记."""
    state = deepcopy(guild.get('boss', {}))
    if not isinstance(state, dict):
        raise ValueError('联合攻坚存档无效')
    levels = _rules()['levels']
    cleared = state.get('cleared', [])
    if not isinstance(cleared, list) or any(type(d) is not int or not 1 <= d <= len(levels) for d in cleared):
        raise ValueError('联合攻坚难度无效')
    if state and (type(state.get('cycle')) is not int or not 0 <= state['cycle'] < 2**32):
        raise ValueError('联合攻坚期次无效')
    if state.get('cycle') != cycle:
        state = dict(cycle=cycle, difficulty=1, boss=levels[0]['bosses'][0], cleared=cleared)
    if state.get('day') != business_day(now):
        state.update(day=business_day(now), count=0, daily=0)
    for key in ('score', 'damage', 'timestamp', 'count', 'daily'):
        value = state.setdefault(key, 0)
        if type(value) is not int or not 0 <= value < 2**32:
            raise ValueError('联合攻坚战绩无效')
    for key in ('personal', 'team'):
        ids = state.setdefault(key, [])
        if not isinstance(ids, list) or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError('联合攻坚奖励无效')
    if (type(state.get('difficulty')) is not int or not 1 <= state['difficulty'] <= len(levels)
            or state.get('boss') not in levels[state['difficulty'] - 1]['bosses'] or state['daily'] > 1):
        raise ValueError('联合攻坚首领无效')
    for key, fields in (('pre_info', ('level_id', 'stage_id', 'score')),
                        ('affx_list', ('affix_id', 'affix_level', 'type')), ('heroes', ('hero_id', 'skin_id'))):
        rows = state.get(key, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) or any(
                type(row.get(k)) is not int or not 0 <= row[k] < 2**32 for k in fields) for row in rows):
            raise ValueError('联合攻坚记录无效')
    return state


def _claim(state: dict, request: dict, level: dict, percent: int) -> tuple:
    """个人按最高分, 团队按累计伤害百分比, 每日按实际前置通关次数校验."""
    kind, award = request['type'], request['award_id']
    if kind == 3:
        if state['daily']:
            return 6027, []
        if not state['count']:
            return 6026, []
        state['daily'] = 1
        return 0, _rules()['daily']
    if kind not in (1, 2):
        return 5, []
    key, score = ('personal', state['score']) if kind == 1 else ('team', percent)
    if award in state[key]:
        return 6027, []
    pairs = level[key].get(str(award))
    if not pairs or score < award:
        return 6026, []
    state[key].append(award)
    return 0, pairs


def _window(now: int) -> tuple:
    """查询和战斗按同一挑战期归档, 两个窗口重叠时优先挑战期."""
    windows = {a['activity_id']: a for a in build_available_activities() if a['activity_id'] in (102, 103)}
    active = [i for i, a in windows.items() if a['state'] == 1 and a.get('start_time', 0) <= now < a.get('stop_time', 2**32)]
    cycle = windows.get(103, windows.get(102, {})).get('start_time', 0)
    return max(active, default=0), cycle


def guild_boss_request(user: dict, command: int, request: dict) -> tuple:
    """校验归属和攻坚窗口, 准备期只允许调整已解锁难度."""
    guild = _guild(user)
    if not guild:
        return dict(result=6001), [], []
    if command != 33004 and request['club_id'] != guild['owner_id']:
        return dict(result=6029), [], []
    now = int(time.time())
    active, cycle = _window(now)
    if command == 33004 and active != 102:
        return dict(result=6044), [], []
    if not active:
        return dict(result=6045), [], []
    state = _boss_state(guild, cycle, now)
    levels = _rules()['levels']
    level = levels[state['difficulty'] - 1]
    percent = min(100, state['damage'] * 100 // level['hp'])
    if command == 33000:
        info = dict(boss_tempalte_id=state['boss'], difficulty=state['difficulty'], total_damage=state['damage'],
                    collective_damage_award=percent, personal_score=state['score'], cleared_difficulty_list=state['cleared'],
                    collective_damage_award_admitted=state['team'], personal_score_award_admitted=state['personal'])
        return dict(result=0, info=info, day_first_clear_prepose=int(state['count'] > 0),
                    day_clear_prepose_times=state['count'], day_first_clear_award_admitted=state['daily'],
                    pre_info=state.get('pre_info', []), affx_list=state.get('affx_list', [])), [], []
    if command == 33006:
        rows = []
        if state['score']:
            rows.append(dict(id=user['uid'], base_info=public_profile(user), score=state['score'],
                             hero_type_info=state.get('heroes', []), timestamp=state['timestamp'], member_post=1))
        return dict(result=0, info_list=rows), [], []
    pushes = []
    if command == 33004:
        difficulty = request['difficulty']
        if not 1 <= difficulty <= len(levels) or difficulty != 1 and not any(
                levels[d - 1]['unlock'] == difficulty for d in state['cleared']):
            return dict(result=5), [], []
        state['difficulty'] = difficulty
        bosses = levels[difficulty - 1]['bosses']
        if state['boss'] not in bosses:
            state['boss'] = bosses[0]
    else:
        if request['type'] in (1, 2) and active != 103:
            return dict(result=6045), [], []
        code, pairs = _claim(state, request, level, percent)
        if code:
            return dict(result=code), [], []
        pushes = _grant_guild_rewards(user, pairs, now)
    guild['boss'] = state
    return dict(result=0), [], pushes
