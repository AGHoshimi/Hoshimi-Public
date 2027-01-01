"""按公会活动排期读取联合攻坚记录和结算奖励."""

from functools import lru_cache
from copy import deepcopy
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .guild_income import _SharedIncome, _credit_guild_income
from .guild_members import _member_post, club_id, guild_members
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
    local result={daily=pre[1].personal_reward,levels={},targets={},limits={},stages=require('BattleClubBossPreposeCfg').all,
        attempts=settings.club_boss_prepose_max.value[1],prepare=settings.club_boss_point_cal_pre_stage.value,
        assist=settings.club_boss_assist.value,assistCap=settings.club_boss_assist_reward_max.value[1],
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
        _credit_guild_income(user, income, business_day(now))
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
    if not state.get('pre_info'):
        stages = _rules()['stages']
        count = len(_rules()['limits'])
        offset = cycle // 604800 * count
        state['pre_info'] = [dict(level_id=i + 1, stage_id=stages[(offset + i) % len(stages)], score=0)
                             for i in range(count)]
    return state


def _blocked_this_week(user: dict, now: int) -> bool:
    """退出后当周禁止重新参战与领取联合攻坚奖励."""
    exited = user.get('guild_exit_at', 0)
    return bool(exited and (business_day(exited) - 4) // 7 == (business_day(now) - 4) // 7)


def _select_boss(state: dict, difficulty: int, boss: int) -> None:
    """切换目标清除旧成绩和词缀, 保留当期领奖记录与前置进度."""
    if (state['difficulty'], state['boss']) != (difficulty, boss):
        state.update(difficulty=difficulty, boss=boss, score=0, damage=0, timestamp=0)
        state.pop('heroes', None)
        state.pop('affx_list', None)


def _apply_boss_settings(state: dict, shared: dict) -> None:
    """成员和继任会长使用同一份首领设置, 只继承公共解锁记录."""
    _select_boss(state, shared['difficulty'], shared['boss'])
    state['cleared'] = shared['cleared'].copy()
    state['affx_list'] = shared.get('affx_list', [])


def _record_clear(user: dict, state: dict, now: int) -> None:
    """成员完成最后一击时, 随战果原子提交会长保管的永久解锁记录."""
    from .user_storage import get_user_manager
    difficulty = state['difficulty']
    if difficulty in state['cleared']:
        return
    state['cleared'].append(difficulty)
    owner = user['local_guild']['owner_id']
    if owner == user['uid']:
        return
    change = user.get('_guild_income')
    if change is None:
        change = _SharedIncome(get_user_manager().read_social_user(owner)['local_guild'])
    shared = _boss_state(change.after, state['cycle'], now)
    if shared['boss'] != state['boss'] or shared['difficulty'] != difficulty:
        raise ValueError('联合攻坚目标已变更')
    if difficulty not in shared['cleared']:
        shared['cleared'].append(difficulty)
        change.after['boss'] = shared
        user['_guild_income'] = change


def _current_boss(guild: dict, cycle: int, now: int) -> dict:
    """按会长当前难度开战, 个人日次数、奖励和最高分仍在各自账号保存."""
    from .user_storage import get_user_manager
    state = _boss_state(guild, cycle, now)
    if 'joined' in guild:
        leader = get_user_manager().read_social_user(guild['owner_id'])
        shared = _boss_state(leader['local_guild'], cycle, now)
        _apply_boss_settings(state, shared)
    return state


def _boss_progress(user: dict, state: dict, now: int) -> tuple:
    """按同一期首领和难度合并个人最高伤害及前置积分, 奖励标记不共享."""
    rows = []
    total = 0
    pre = [dict(row, score=0) for row in state['pre_info']]
    limits = _rules()['limits']
    for member in guild_members(user):
        other = _boss_state(member['local_guild'], state['cycle'], now)
        for row in other['pre_info']:
            slot = row['level_id']
            if 1 <= slot <= len(limits):
                for target in pre:
                    if target['level_id'] == slot and target['stage_id'] == row['stage_id']:
                        target['score'] = min(limits[slot - 1], target['score'] + row['score'])
        if other['difficulty'] != state['difficulty'] or other['boss'] != state['boss']:
            continue
        total += other['damage']
        if other['score']:
            rows.append(dict(id=member['uid'], base_info=public_profile(member), score=other['score'],
                             hero_type_info=other.get('heroes', []), timestamp=other['timestamp'],
                             member_post=_member_post(member['local_guild'], now)))
    rows.sort(key=lambda row: (-row['score'], row['id']))
    return min(total, _rules()['levels'][state['difficulty'] - 1]['hp']), pre, rows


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
    if command != 33004 and request['club_id'] != club_id(guild):
        return dict(result=6029), [], []
    now = int(time.time())
    if _blocked_this_week(user, now):
        return dict(result=6043), [], []
    active, cycle = _window(now)
    if command == 33004 and active != 102:
        return dict(result=6044), [], []
    if not active:
        return dict(result=6045), [], []
    if command == 33004 and guild['owner_id'] != user['uid']:
        return dict(result=6007), [], []
    state = _current_boss(guild, cycle, now)
    levels = _rules()['levels']
    level = levels[state['difficulty'] - 1]
    damage, pre, rows = _boss_progress(user, state, now)
    percent = damage * 100 // level['hp']
    if percent == 100 and state['difficulty'] not in state['cleared']:
        state['cleared'].append(state['difficulty'])
    if command == 33000:
        info = dict(boss_tempalte_id=state['boss'], difficulty=state['difficulty'], total_damage=damage,
                    collective_damage_award=percent, personal_score=state['score'], cleared_difficulty_list=state['cleared'],
                    collective_damage_award_admitted=state['team'], personal_score_award_admitted=state['personal'])
        return dict(result=0, info=info, day_first_clear_prepose=int(state['count'] > 0),
                    day_clear_prepose_times=state['count'], day_first_clear_award_admitted=state['daily'],
                    pre_info=pre, affx_list=state.get('affx_list', [])), [], []
    if command == 33006:
        return dict(result=0, info_list=rows), [], []
    pushes = []
    if command == 33004:
        difficulty = request['difficulty']
        if not 1 <= difficulty <= len(levels) or difficulty != 1 and not any(
                levels[d - 1]['unlock'] == difficulty for d in state['cleared']):
            return dict(result=5), [], []
        bosses = levels[difficulty - 1]['bosses']
        _select_boss(state, difficulty, state['boss'] if state['boss'] in bosses else bosses[0])
    else:
        if request['type'] in (1, 2) and active != 103:
            return dict(result=6045), [], []
        code, pairs = _claim(state, request, level, percent)
        if code:
            return dict(result=code), [], []
        pushes = _grant_guild_rewards(user, pairs, now)
    guild['boss'] = state
    return dict(result=0), [], pushes
