"""逆境生存和外勤特派，按章节保存本轮编队锁及历史最高通关数。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """关联每期章节、连续战斗顺序和按历史进度领取的奖励。"""
    rows = read_client_data("""(function()
        local chapters=require('SequentialBattleChapterCfg')
        local rewards=require('SequentialBattleRewardCfg')
        local stages=require('BattleSequentialBattleStageCfg')
        local rows={}
        for _,id in ipairs(chapters.all) do
            local chapter=chapters[id]
            local row={id=id,parent=chapter.main_id,stages=chapter.stage_id,awards={}}
            for _,stage in ipairs(row.stages) do assert(stages[stage].team_type[1]==302) end
            for _,key in ipairs(rewards.all) do
                local reward=rewards[key]
                if reward.activity_id==id then
                    assert(reward.main_activity_id==row.parent and reward.complete_num<=#row.stages)
                    row.awards[#row.awards+1]={id=key,need=reward.complete_num,items=reward.item_list}
                end
            end
            rows[#rows+1]=row
        end
        return rows
    end)()""")
    catalog = {}
    for chapter in rows:
        game = catalog.setdefault(chapter['parent'], {'chapters': {}, 'awards': {}})
        game['chapters'][chapter['id']] = chapter
        for award in chapter['awards']:
            game['awards'][award['id']] = dict(award, child=chapter['id'])
    return catalog


def _opened(activities: list[dict]) -> dict:
    """仅开放排期明确关联的主子活动，在登录时保留配置顺序。"""
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row['template'] in (163, 164)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not active:
        return {}
    result = {}
    for parent, game in _catalog().items():
        row = active.get(parent)
        if row and row['template'] == 163:
            result[parent] = {key: chapter for key, chapter in game['chapters'].items()
                              if key in row['sub_activity_id_list'] and active.get(key, {}).get('template') == 164}
    return result


def _saved(user: dict, parent: int) -> dict:
    """恢复本期档案，已领取的编号必须属于该期且不重复。"""
    archive = user.get('sequential_battle', {})
    saved = archive.get(str(parent), {}) if isinstance(archive, dict) else None
    if not isinstance(saved, dict):
        raise ValueError('连续战斗存档无效')
    claims = saved.get('claimed', [])
    awards = _catalog()[parent]['awards']
    if (not isinstance(claims, list) or any(type(key) is not int or key not in awards for key in claims)
            or len(claims) != len(set(claims))):
        raise ValueError('连续战斗领奖记录无效')
    return dict(saved, claimed=list(claims))


def _progress(saved: dict, chapter: dict) -> dict:
    """本轮队伍锁不能超过历史进度，第四关结束后开启下一轮。"""
    row = saved.get(str(chapter['id']), {})
    if not isinstance(row, dict):
        raise ValueError('连续战斗章节无效')
    best, revision, locked = row.get('best', 0), row.get('revision', 0), row.get('locked', [])
    limit = len(chapter['stages'])
    if (type(best) is not int or not 0 <= best <= limit or type(revision) is not int or revision < 0
            or not isinstance(locked, list) or len(locked) > best or len(locked) >= limit):
        raise ValueError('连续战斗进度无效')
    seen = set()
    for team in locked:
        if not isinstance(team, list) or not 1 <= len(team) <= 3:
            raise ValueError('连续战斗队伍无效')
        for hero in team:
            if type(hero) is not int or hero <= 0 or hero in seen:
                raise ValueError('连续战斗角色冲突')
            seen.add(hero)
    return dict(row, best=best, revision=revision, locked=list(locked))


def sequential_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录区分本轮关卡和历史已过关列表，战后客户端会自行推进一关。"""
    pages = []
    for parent, chapters in _opened(activities).items():
        saved = _saved(user, parent)
        rows = []
        for key, chapter in chapters.items():
            state = _progress(saved, chapter)
            rows.append(dict(activity_id=key, stage_index=len(state['locked']),
                             finished_stage_list=chapter['stages'][:state['best']]))
        pages.append((61071, dict(main_activity_id=parent, activity_info_list=rows,
                                  admitted_reward_list=saved['claimed'])))
    return pages


def _active(user: dict, child: int) -> tuple[dict, dict, dict]:
    """每次开战、结算和重置均复查章节排期与进度。"""
    for parent, chapters in _opened(build_available_activities()).items():
        if child in chapters:
            chapter = chapters[child]
            saved = _saved(user, parent)
            return chapter, saved, _progress(saved, chapter)
    raise ValueError('连续战斗章节未开放')


def _members(team: dict) -> list[tuple]:
    """检查存档中的角色字段，保留出战顺序和试用模板身份。"""
    rows = team.get('hero_list', [])
    if not isinstance(rows, list) or not 1 <= len(rows) <= 3:
        raise ValueError('连续战斗队伍不完整')
    members = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get('hero_id')) is not int or row['hero_id'] < 0:
            raise ValueError('连续战斗角色编号无效')
        if index and not row['hero_id']:
            continue
        if not row['hero_id'] or type(row.get('hero_type')) is not int or row['hero_type'] not in (1, 2):
            raise ValueError('连续战斗角色无效')
        members.append((row['hero_type'], row['hero_id']))
    return members


def validate_sequential_reserve(user: dict, command: int, request: dict) -> None:
    """允许部分编队更新，已出战队伍须先重置本轮才能改编或清空。"""
    from .battle_data import _resolve_battle_hero_id
    if not user.get('sequential_battle'):
        return
    group = request if command == 63002 else request['cont_team']
    for parent, game in _catalog().items():
        chapter = game['chapters'].get(group['cont_id'])
        if not chapter:
            continue
        locked = _progress(_saved(user, parent), chapter)['locked']
        if not locked:
            return
        if command == 63002:
            raise ValueError('清空连续战斗队伍前须先重置本轮')
        for team in group['teams']:
            index = team['team_index'] - 1
            if 0 <= index < len(locked):
                heroes = [_resolve_battle_hero_id(key, kind) for kind, key in _members(team)]
                if heroes != locked[index]:
                    raise ValueError('连续战斗已出战队伍不可改编')
        return


def _lineup(user: dict, chapter: dict, state: dict, common: dict) -> None:
    """读取 302 编队，试用和自有角色按同一实际角色判重。"""
    from .battle_data import _resolve_battle_hero_id
    entries = user.get('reserve', {}).get('teams_info_list', [])
    group = next((group for entry in entries if entry['team_type'] == 302
                  for group in entry['cont_teams'] if group['cont_id'] == chapter['id']), {})
    teams = {team['team_index']: team for team in group.get('teams', [])}
    locked, used = state['locked'], set()
    for index in range(len(chapter['stages'])):
        members = _members(teams.get(index + 1, {}))
        heroes = []
        for kind, key in members:
            hero = _resolve_battle_hero_id(key, kind)
            if kind not in (1, 2) or hero <= 0 or hero in used:
                raise ValueError('连续战斗角色无效或重复')
            if kind == 1 and not any(row['id'] == hero and row.get('unlock', 1) for row in user.get('heroes', [])):
                raise ValueError('连续战斗角色未拥有')
            heroes.append(hero)
            used.add(hero)
        if index < len(locked) and heroes != locked[index]:
            raise ValueError('连续战斗已出战队伍被更改')
        if index == len(locked) and members != _members(common):
            raise ValueError('出战队伍与编队不符')


def prepare_sequential_battle(user: dict, common: dict) -> int:
    """仅接受本轮下一关和单倍战斗，保存重置版本。"""
    chapter, _, state = _active(user, common.get('activity_id'))
    if common['dest'] != chapter['stages'][len(state['locked'])] or common.get('battle_times', 1) not in (0, 1):
        raise ValueError('连续战斗目标或倍率无效')
    _lineup(user, chapter, state, common)
    return state['revision']


def validate_sequential_battle(user: dict, battle: dict) -> None:
    """拒绝重置前战斗，已结算重放不重复推进进度。"""
    common = battle['common']
    chapter, _, state = _active(user, common.get('activity_id'))
    if (battle.get('sequential_revision') != state['revision'] or common['dest'] != battle['config']['id']
            or common['dest'] not in chapter['stages']):
        raise ValueError('连续战斗快照无效')
    if battle.get('settlement') is None:
        if common['dest'] != chapter['stages'][len(state['locked'])]:
            raise ValueError('连续战斗关卡进度不符')
        _lineup(user, chapter, state, common)


def complete_sequential_battle(user: dict, battle: dict) -> None:
    """只在胜利时锁队，通关最后一关后保留历史和奖励资格。"""
    from .battle_data import _resolve_battle_hero_id
    common = battle['common']
    chapter, saved, state = _active(user, common['activity_id'])
    locked = state['locked']
    locked.append([_resolve_battle_hero_id(key, kind) for kind, key in _members(common)])
    state['best'] = max(state['best'], len(locked))
    if len(locked) == len(chapter['stages']):
        locked.clear()
    saved[str(chapter['id'])] = state
    user.setdefault('sequential_battle', {})[str(chapter['parent'])] = saved


def sequential_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按协议原字段重置或批量领奖，清空编队由客户端随后发出的 63002 执行。"""
    if command == 61092:
        chapter, saved, state = _active(user, request['activty_id'])
        if request['reset_type'] not in (0, 1):
            raise ValueError('连续战斗重置方式无效')
        state.update(locked=[], revision=state['revision'] + 1)
        saved[str(chapter['id'])] = state
        user.setdefault('sequential_battle', {})[str(chapter['parent'])] = saved
        return {'result': 0}, []
    parent, ids = request['main_activty_id'], request['award_id_list']
    chapters = _opened(build_available_activities()).get(parent)
    if command != 61072 or not chapters or not ids or len(ids) != len(set(ids)):
        raise ValueError('连续战斗活动或奖励列表无效')
    saved = _saved(user, parent)
    rewards = []
    for key in ids:
        award = _catalog()[parent]['awards'].get(key)
        if not award or award['child'] not in chapters or key in saved['claimed']:
            raise ValueError('连续战斗奖励无效或已领取')
        if _progress(saved, chapters[award['child']])['best'] < award['need']:
            raise ValueError('连续战斗通关数不足')
        rewards.extend({'id': item, 'num': num} for item, num in award['items'])
    gains = give_items(user, rewards)
    saved['claimed'].extend(ids)
    user.setdefault('sequential_battle', {})[str(parent)] = saved
    return {'result': 0, 'reward_list': gains}, inventory_pushes(user)
