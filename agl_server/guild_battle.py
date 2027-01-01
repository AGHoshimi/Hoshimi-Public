"""本机公会战斗的开战快照, 原生战报核验与联合攻坚计分."""

from math import floor
import time

from . import guild_boss, guild_expedition
from .activity_battle import activity_battle_report
from .hero_oath import owned_hero
from .local_guild import _guild, _valid_assists
from .server_clock import business_day
from .user_storage import get_user_manager
from .guild_members import club_id


def _assist_provider(user: dict, owner: int, hero: int) -> dict:
    """仅允许借用同会成员当前展示的助战角色."""
    guild = _guild(user)
    if not guild or not owner or owner == user['uid']:
        raise ValueError('助战成员无效')
    provider = get_user_manager().read_social_user(owner)
    state = _guild(provider) if provider else None
    if (not state or state['owner_id'] != guild['owner_id'] or club_id(state) != club_id(guild)
            or state.get('generation', 0) != guild.get('generation', 0)):
        raise ValueError('助战成员不在本公会')
    ids = state.get('assist_hero_id_list', [])
    if not _valid_assists(provider, ids) or hero not in ids:
        raise ValueError('助战角色未上架')
    return provider


def _team(user: dict, common: dict) -> tuple:
    """仅联合攻坚允许一个助战槽, 结算时按开战快照核对来源."""
    entries = common['hero_list']
    ids = []
    assist = None
    if common.get('battle_times', 1) not in (0, 1) or len(entries) > 3:
        raise ValueError('公会战斗倍率或人数无效')
    for row in entries:
        hero, owner = row['hero_id'], row.get('owner_id', 0)
        if not hero:
            continue
        if hero in ids:
            raise ValueError('公会战斗角色重复')
        if row['hero_type'] == 3 and common['type'] in (32, 33):
            if assist or not owner or owner == user['uid']:
                raise ValueError('助战来源或人数无效')
            assist = dict(uid=owner, hero_id=hero)
        elif row['hero_type'] != 1 or owner not in (0, user['uid']) or not owned_hero(user, hero):
            raise ValueError('公会战斗队伍无效')
        ids.append(hero)
    if not ids:
        raise ValueError('公会战斗队伍为空')
    return ids, assist


def _boss_target(guild: dict, common: dict, now: int) -> tuple:
    """前置关按已排定的槽位找关卡, 挑战关按本期首领配置取实际关卡."""
    active, cycle = guild_boss._window(now)
    kind, dest = common['type'], common['dest']
    expected = 102 if kind == 32 else 103
    if active != expected or common['activity_id'] not in (0, kind, active):
        raise ValueError('联合攻坚未开放')
    rules = guild_boss._rules()
    state = guild_boss._current_boss(guild, cycle, now)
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
    team, assist = _team(user, common)
    now = int(time.time())
    if common['type'] in (32, 33):
        if guild_boss._blocked_this_week(user, now):
            raise ValueError('退会当周无法参加联合攻坚')
        context, _ = _boss_target(guild, common, now)
        if assist:
            provider = _assist_provider(user, assist['uid'], assist['hero_id'])
            hero = owned_hero(provider, assist['hero_id'])
            context['assist'] = dict(assist, skin_id=hero.get('skin_id') or assist['hero_id'])
    else:
        context = guild_expedition.prepare_expedition(user, common, team, now)
    return dict(context, owner=club_id(guild), generation=guild.get('generation', 0), team=team)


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
    assist = context.get('assist', {})
    heroes = []
    for hero in context['team']:
        skin = assist['skin_id'] if hero == assist.get('hero_id') else owned_hero(user, hero).get('skin_id') or hero
        heroes.append(dict(hero_id=hero, skin_id=skin))
    state.update(score=score, timestamp=now, heroes=heroes)


def settle_guild_battle(user: dict, battle: dict, result: int) -> tuple:
    """核对开战快照和战报, 在本次结算的账号副本内提交成绩或暂存进度."""
    common, context = battle['common'], battle.get('guild_battle')
    guild = _guild(user)
    team, assist = _team(user, common)
    if (not guild or not isinstance(context, dict) or context.get('owner') != club_id(guild)
            or context.get('generation', 0) != guild.get('generation', 0)
            or context.get('stage') != battle['config']['id'] or context.get('team') != team):
        raise ValueError('公会战斗快照已失效')
    saved = context.get('assist')
    if assist is not None:
        if (not isinstance(saved, dict) or saved.get('uid') != assist['uid'] or saved.get('hero_id') != assist['hero_id']
                or type(saved.get('skin_id')) is not int or not 0 < saved['skin_id'] < 2**32):
            raise ValueError('助战快照已失效')
    elif saved is not None:
        raise ValueError('助战快照与队伍不符')
    now = int(time.time())
    seconds, damage = (0, 0) if result == 3 else activity_battle_report(battle['reported']['info'], context['team'])
    if common['type'] in (37, 46):
        return guild_expedition.finish_expedition(user, battle, result, seconds, damage, now)
    target, state = _boss_target(guild, common, now)
    if any(context.get(k) != v for k, v in target.items()):
        raise ValueError('联合攻坚关卡已变更')
    if result != 3:
        _finish_boss(user, state, common['dest'], context, result, seconds, damage, now)
        if assist:
            user['_guild_assist'] = (assist['uid'], (business_day(now) - 4) // 7)
        guild['boss'] = state
        total, pre, _ = guild_boss._boss_progress(user, state, now)
        if context['activity'] == 102:
            return [], [(33995, dict(pre_info=pre))]
        limit = guild_boss._rules()['levels'][state['difficulty'] - 1]['hp']
        if total == limit:
            guild_boss._record_clear(user, state, now)
        return [], [(33999, dict(boss_challenge_total_damage=total, boss_challenge_award_admmitted=state['team']))]
    return [], []
