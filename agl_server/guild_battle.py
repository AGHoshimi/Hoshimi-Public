"""本机公会战斗的开战快照, 原生战报核验与联合攻坚计分."""

from math import floor
import time

from . import guild_boss, guild_expedition
from .activity_battle import activity_battle_report
from .hero_oath import owned_hero
from .local_guild import _guild


def _team(user: dict, common: dict) -> list:
    """本机公会只使用本人持有的角色, 保留非空槽的出战顺序."""
    entries = [row for row in common['hero_list'] if row['hero_id']]
    ids = [row['hero_id'] for row in entries]
    if (common.get('battle_times', 1) not in (0, 1) or not 1 <= len(ids) <= 3 or len(set(ids)) != len(ids)
            or any(row['hero_type'] != 1 or row.get('owner_id', 0) not in (0, user['uid'])
                   or not owned_hero(user, row['hero_id']) for row in entries)):
        raise ValueError('公会战斗队伍或倍率无效')
    return ids


def _boss_target(guild: dict, common: dict, now: int) -> tuple:
    """前置关按已排定的槽位找关卡, 挑战关按本期首领配置取实际关卡."""
    active, cycle = guild_boss._window(now)
    kind, dest = common['type'], common['dest']
    expected = 102 if kind == 32 else 103
    if active != expected or common['activity_id'] not in (0, kind, active):
        raise ValueError('联合攻坚未开放')
    rules = guild_boss._rules()
    state = guild_boss._boss_state(guild, cycle, now)
    context = dict(activity=active, cycle=cycle, boss=state['boss'], difficulty=state['difficulty'])
    if kind == 32:
        rows = [row for row in state.get('pre_info', []) if row['level_id'] == dest]
        if not 1 <= dest <= len(rules['limits']) or len(rows) != 1 or state['count'] >= rules['attempts']:
            raise ValueError('联合攻坚前置关或次数无效')
        context.update(stage=rows[0]['stage_id'], day=state['day'])
    else:
        stage = rules['targets'][str(state['boss'])]['stage']
        if dest not in (0, state['boss'], stage):
            raise ValueError('联合攻坚首领不匹配')
        context['stage'] = stage
    return context, state


def prepare_guild_battle(user: dict, common: dict) -> dict:
    """把客户端节点映射为实际关卡并固定本期战斗所需的账号状态."""
    guild = _guild(user)
    if not guild:
        raise ValueError('没有所属公会')
    team = _team(user, common)
    now = int(time.time())
    if common['type'] in (32, 33):
        context, _ = _boss_target(guild, common, now)
    else:
        context = guild_expedition.prepare_expedition(guild, common, team, now)
    return dict(context, owner=guild['owner_id'], team=team)


def _finish_boss(user: dict, state: dict, dest: int, context: dict, result: int, seconds: int, damage: int, now: int) -> None:
    """前置关按剩余时间累计进度, 首领总血量只扣本人最高分的增量."""
    rules = guild_boss._rules()
    if context['activity'] == 102:
        if result == 1:
            base, duration, bonus = rules['prepare']
            score = max(0, floor(base + (1 - seconds / duration) * bonus))
            row = next(row for row in state['pre_info'] if row['level_id'] == dest)
            row['score'] = min(rules['limits'][dest - 1], row['score'] + score)
            state['count'] += 1
        return
    level = state['difficulty'] - 1
    health = rules['targets'][str(state['boss'])]['health'][level]
    base, duration, bonus = rules['challenge']
    time_score = (1 - seconds / duration) * bonus if result == 1 else 0
    score = floor(min(damage / health, 1) * base + time_score)
    if score <= state['score']:
        return
    limit = rules['levels'][level]['hp']
    state['damage'] = min(limit, state['damage'] + score - state['score'])
    state.update(score=score, timestamp=now, heroes=[dict(hero_id=i, skin_id=owned_hero(user, i).get('using_skin') or i)
                                                    for i in context['team']])
    if state['damage'] == limit and state['difficulty'] not in state['cleared']:
        state['cleared'].append(state['difficulty'])


def settle_guild_battle(user: dict, battle: dict, result: int) -> tuple:
    """核对开战快照和战报, 在本次结算的账号副本内提交成绩或暂存进度."""
    common, context = battle['common'], battle.get('guild_battle')
    guild = _guild(user)
    if (not guild or not isinstance(context, dict) or context.get('owner') != guild['owner_id']
            or context.get('stage') != battle['config']['id'] or context.get('team') != _team(user, common)):
        raise ValueError('公会战斗快照已失效')
    now = int(time.time())
    seconds, damage = (0, 0) if result == 3 else activity_battle_report(battle['reported']['info'], context['team'])
    if common['type'] in (37, 46):
        return guild_expedition.finish_expedition(guild, battle, result, seconds, damage, now)
    target, state = _boss_target(guild, common, now)
    if any(context.get(k) != v for k, v in target.items()):
        raise ValueError('联合攻坚关卡已变更')
    if result != 3:
        _finish_boss(user, state, common['dest'], context, result, seconds, damage, now)
        guild['boss'] = state
    return [], []
