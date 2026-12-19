"""集成考验各期关卡、无尽模式技能组合和关联任务。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .task_progress import advance_activity_task


@lru_cache(maxsize=1)
def _catalog() -> tuple[dict, int]:
    """展开章节、通关分数和同局技能组合条件，按活动分隔关卡和任务。"""
    data = read_client_data("""(function()
        local chapters=require('ActivityTetrisGameChapterCfg')
        local stages=require('ActivityTetrisGameStageCfg')
        local skills=require('ActivityTetrisGameSkillCfg')
        local conditions=require('ConditionCfg')
        local tasks=require('AssignmentCfg')
        local activities=require('ActivityCfg')
        local result={limit=require('GameSetting').tetris_game_skill_max.value[1],seasons={}}
        local function requirements(ids,season,out)
            for _,id in ipairs(ids) do
                local rule=conditions[id]
                local args=rule.params
                assert(args[1]==season, '集成考验条件跨期')
                if rule.type==11901 then
                    for _,chapter in ipairs(args[2]) do
                        for _,stage in ipairs(chapters[chapter].tetris_stage_list) do
                            out[#out+1]={id=stage}
                        end
                    end
                elseif rule.type==11902 then
                    for _,pair in ipairs(args[2]) do out[#out+1]={id=pair[1],score=pair[2]} end
                elseif rule.type==11903 then
                    out[#out+1]={id=args[2],skills=args[3]}
                else
                    error('集成考验解锁条件未知')
                end
            end
        end
        for _,activity in ipairs(activities.get_id_list_by_activity_template[323]) do
            local season={id=activity,stages={},skills={},tasks={}}
            for _,id in ipairs(stages.all) do
                local stage=stages[id]
                if stage.activity_id==activity then
                    local chapter=chapters[chapters.get_id_list_by_tetris_stage_list[id][1]]
                    local row={id=id,chapter=chapter.activityID,requirements={},special=stage.need_endless}
                    requirements(chapter.unlock_condition,activity,row.requirements)
                    requirements(stage.unlock_condition,activity,row.requirements)
                    if stage.type==1 then
                        season.endless=id
                        for _,skill in ipairs(stage.skill_list) do
                            local cfg=skills[skill]
                            season.skills[#season.skills+1]={id=skill,stages=cfg.unlock_stage_id,excluded=cfg.exclusion}
                        end
                    end
                    season.stages[#season.stages+1]=row
                end
            end
            for _,child in ipairs(activities[activity].sub_activity_list) do
                if activities[child].activity_template==4 then
                    season.assignment=child
                    for _,id in ipairs(tasks.get_id_list_by_activity_id[child] or {}) do
                        local task=tasks[id] or require('AssignmentCfg2')[id]
                        local params=task.additional_parameter
                        season.tasks[#season.tasks+1]={id=id,kind=task.condition,need=task.need,stage=params[1],skills=params[2]}
                    end
                end
            end
            if season.endless then result.seasons[#result.seasons+1]=season end
        end
        return result
    end)()""")
    seasons = {}
    for season in data['seasons']:
        for key in ('skills', 'stages'):
            season[key] = {row['id']: row for row in season[key]}
        seasons[season['id']] = season
    return seasons, data['limit']


def _opened(activities: list[dict]) -> dict[int, int]:
    """按同一时间筛选主活动、章节和任务活动。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities
            if row['template'] in (4, 323, 325) and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _cleared(state: dict, stage: int, score: int = 0, skills=()) -> bool:
    """技能要求必须来自同一次成功结算，不能将多局的技能合并。"""
    row = state.get('missions', {}).get(str(stage), {})
    if not row.get('state') or row.get('max_score', 0) < score:
        return False
    return not skills or any(set(skills).issubset(combo['skill_id']) for combo in row['use_skill_list'])


def _ready(state: dict, stage: dict) -> bool:
    """检查前置章节、指定关卡和技能组合。"""
    return all(_cleared(state, rule['id'], rule.get('score', 0), rule.get('skills', ()))
               for rule in stage['requirements'])


def _page(season: dict, state: dict) -> dict:
    """按配置关卡顺序返回有记录的成绩和特殊解锁列表。"""
    missions = state.get('missions', {})
    return {'mission_list': [missions[str(stage)] for stage in season['stages'] if str(stage) in missions],
            'special_unlock_id_list': state.get('special', [])}


def block_challenge_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """仅为开放的集成考验恢复对应期次的成绩和装备。"""
    parents = [row['activity_id'] for row in activities if row['template'] == 323]
    if not parents:
        return []
    opened = _opened(activities)
    pushes = []
    for activity in parents:
        season = _catalog()[0].get(activity)
        if season and opened.get(activity) == 323:
            state = user.get('block_challenge', {}).get(str(activity), {})
            pushes.append((79101, {'activity_id': activity, 'used_skill_list': state.get('skills', []),
                                   **_page(season, state)}))
    return pushes


def _equip(season: dict, state: dict, skills: list[int], limit: int) -> None:
    """只装备当期可选、满足解锁要求且互不冲突的技能，允许卸下全部。"""
    if len(skills) > limit or len(skills) != len(set(skills)):
        raise ValueError('技能数量超限或重复')
    for skill in skills:
        cfg = season['skills'].get(skill)
        if not cfg or set(cfg['excluded']).intersection(skills):
            raise ValueError('技能不属于本期或发生冲突')
        if not all(_cleared(state, stage) for stage in cfg['stages']):
            raise ValueError('技能尚未解锁')
    state['skills'] = skills


def _tasks(user: dict, season: dict, state: dict) -> bool:
    """通关数、最高分及单局技能目标仅推进未领取任务，不重复累计。"""
    tasks = user.setdefault('tasks', {})
    changed = False
    endless = season['endless']
    for task in season['tasks']:
        if task['kind'] == 171001:
            value = sum(_cleared(state, stage) for stage in season['stages'] if stage != endless)
        elif task['kind'] == 171002:
            value = state['missions'].get(str(endless), {}).get('max_score', 0)
        elif task['kind'] == 171003:
            value = int(_cleared(state, task['stage'], skills=task['skills']))
        else:
            continue
        changed |= advance_activity_task(tasks, task['id'], min(value, task['need']))
    return changed


def block_challenge_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """接收普通关成功或无尽关战果，保留最高分及每种成功技能组合。"""
    activity = request['activity_id']
    opened = _opened(build_available_activities())
    seasons, limit = _catalog()
    season = seasons.get(activity)
    if not season or opened.get(activity) != 323:
        raise ValueError('集成考验未开放')
    state = user.setdefault('block_challenge', {}).setdefault(str(activity), {})
    if command == 79104:
        _equip(season, state, request.get('skill_list', []), limit)
        return {'result': 0}, []
    stage_id = request['id']
    stage = season['stages'].get(stage_id)
    endless = stage_id == season['endless']
    success = request['is_success']
    if command != 79102 or not stage or not (endless or success):
        raise ValueError('集成考验关卡或战果无效')
    if opened.get(stage['chapter']) != (323 if endless else 325) or not _ready(state, stage):
        raise ValueError('章节未开放或前置未满足')
    if stage['special'] and stage_id not in state.get('special', []):
        raise ValueError('特殊关卡未解锁')
    row = state.setdefault('missions', {}).setdefault(str(stage_id), {
        'id': stage_id, 'state': False, 'max_score': 0, 'use_skill_list': []})
    row['max_score'] = max(row['max_score'], request['score'])
    row['state'] = row['state'] or success
    if endless and success:
        skills = state.get('skills', [])
        if skills and not any(set(combo['skill_id']) == set(skills) for combo in row['use_skill_list']):
            row['use_skill_list'].append({'skill_id': skills[:]})
        for target in season['stages'].values():
            if not target['special'] or target['id'] in state.get('special', []):
                continue
            if _ready(state, target) and all(request['score'] >= rule.get('score', 0)
                                             for rule in target['requirements'] if rule['id'] == stage_id):
                state.setdefault('special', []).append(target['id'])
    pushes = []
    if opened.get(season['assignment']) == 4 and _tasks(user, season, state):
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return {'result': 0, **_page(season, state)}, pushes
