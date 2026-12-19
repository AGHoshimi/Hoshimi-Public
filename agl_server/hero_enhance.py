"""角色强化活动的角色开放、关卡前置和分层天赋。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .server_clock import business_day


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按活动与角色建立关卡和天赋索引，使用客户端指定的教学角色与解锁条件。"""
    rows = read_client_data("""(function()
        local heroes=require('ActivityHeroEnhanceCfg')
        local stages=require('BattleHeroEnhanceCfg')
        local talents=require('TalentTreeCfg')
        local conditions=require('ConditionCfg')
        local result={}
        for _,key in ipairs(heroes.all) do
            local row=heroes[key]
            local event=row.activity_id
            local hero={activity=event,id=row.hero_id,day=row.start_day,stages={},talents={}}
            local tutorial=heroes.get_id_list_by_activity_id[event][1]
            if tutorial~=key then hero.tutorial=heroes[tutorial].stage_list end
            for _,id in ipairs(row.stage_list) do
                local stage=stages[id]
                local prior={}
                for _,other in ipairs(row.stage_list) do
                    for _,nextID in ipairs(stages[other].next_unlock_id_list) do
                        if nextID==id then table.insert(prior,other) end
                    end
                end
                assert(stage.hero_list[1][1]==row.hero_id)
                table.insert(hero.stages,{id=id,prior=prior,trial=stage.hero_list[1][2]})
            end
            for _,id in ipairs(row.talent_list) do
                local talent=talents[id]
                local required={}
                for _,condition in ipairs(talent.unlock_condition) do
                    local rule=conditions[condition]
                    assert(rule.type==11401)
                    table.insert(required,rule.params[1])
                end
                table.insert(hero.talents,{id=id,tier=talent.stage,required=required})
            end
            table.insert(result,hero)
        end
        return result
    end)()""")
    catalog = {'events': {}, 'stages': {}, 'talents': {}}
    for hero in rows:
        stages = catalog['events'].setdefault(hero['activity'], [])
        for stage in hero['stages']:
            stages.append(stage['id'])
            catalog['stages'][stage['id']] = (hero, stage)
        for talent in hero['talents']:
            catalog['talents'][talent['id']] = (hero, talent)
    return catalog


def _days(activities: list[dict]) -> dict:
    """以活动开放所在业务日为第零天，先过滤未开放和已结束的活动。"""
    now = int(time.time())
    return {row['activity_id']: business_day(now) - business_day(row.get('start_time', now - 7 * 86400))
            for row in activities if row['template'] == 291 and row['state'] == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _cleared(user: dict, stage: int) -> bool:
    """使用战斗事务已保存的胜场作为关卡和天赋的唯一通关依据。"""
    return user.get('battle_progress', {}).get(f'68:{stage}', {}).get('clear_times', 0) > 0


def _check_hero(user: dict, hero: dict) -> None:
    """非教学角色要求教学关全通，并且活动日达到配置门槛。"""
    day = _days(build_available_activities()).get(hero['activity'], -1)
    if day < hero['day'] or not all(_cleared(user, stage) for stage in hero.get('tutorial', [])):
        raise ValueError('角色强化活动或角色尚未开放')


def _selection(user: dict, activity: int) -> list[int]:
    """保持客户端激活顺序，拒绝跨期、未知或同角色同层重复的存档。"""
    saved = user.get('hero_enhance', {})
    if not isinstance(saved, dict) or not isinstance(saved.get(str(activity), []), list):
        raise ValueError('角色强化天赋存档无效')
    selected = saved.get(str(activity), [])
    seen = set()
    for key in selected:
        row = _catalog()['talents'].get(key) if type(key) is int else None
        if not row or row[0]['activity'] != activity:
            raise ValueError('角色强化天赋归属无效')
        hero, talent = row
        group = hero['id'], talent['tier']
        if group in seen:
            raise ValueError('同层天赋冲突')
        seen.add(group)
    return selected


def hero_enhance_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录和战后恢复本期通关列表、天赋选择和开放天数。"""
    pushes = []
    for activity, day in _days(activities).items():
        stages = _catalog()['events'].get(activity)
        if stages:
            pushes.append((83027, {'activity_id': activity, 'day': day,
                                   'mission_list': [key for key in stages if _cleared(user, key)],
                                   'talent_list': _selection(user, activity)}))
    return pushes


def hero_enhance_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """同角色同层互斥，卸下只移除指定天赋，其他层按各自通关条件解锁。"""
    activity, key = request['activity_id'], request['talent_id']
    talents = _catalog()['talents']
    if key not in talents or talents[key][0]['activity'] != activity:
        raise ValueError('天赋不属于本活动')
    hero, talent = talents[key]
    _check_hero(user, hero)
    selected = _selection(user, activity).copy()
    if command == 83028:
        if request['hero_id'] != hero['id'] or not all(_cleared(user, stage) for stage in talent['required']):
            raise ValueError('天赋未解锁或角色不匹配')
        if key not in selected:
            selected = [other for other in selected if talents[other][0]['id'] != hero['id']
                        or talents[other][1]['tier'] != talent['tier']]
            selected.append(key)
    else:
        if key not in selected:
            raise ValueError('天赋未激活')
        selected.remove(key)
    user.setdefault('hero_enhance', {})[str(activity)] = selected
    return {'result': 0}, []


def check_hero_enhance_battle(user: dict, common: dict, stage_id: int) -> None:
    """开战和结算核对真实关卡、活动、单人队伍、倍率及关卡前置。"""
    if stage_id != common['dest'] or stage_id not in _catalog()['stages']:
        raise ValueError('角色强化关卡不存在')
    hero, stage = _catalog()['stages'][stage_id]
    _check_hero(user, hero)
    if common['activity_id'] not in (0, hero['activity']) or common.get('battle_times', 0) not in (0, 1):
        raise ValueError('角色强化活动或倍率无效')
    if stage['prior'] and not any(_cleared(user, key) for key in stage['prior']):
        raise ValueError('角色强化前置关卡未通过')
    team = [(row['hero_type'], row['hero_id']) for row in common['hero_list'] if row['hero_id']]
    if team not in ([(1, hero['id'])], [(2, stage['trial'])]):
        raise ValueError('角色强化队伍不匹配')
