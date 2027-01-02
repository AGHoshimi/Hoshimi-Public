"""轨道弹珠按期结算首通、重玩、目标增量、无尽热度及天赋材料。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .task_progress import advance_activity_task
from .spring_stamp import MARBLE_STAMP, stamp_task_open


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取关卡、逐关积分目标、可购买天赋和本期活动任务。"""
    seasons = read_client_data("""(function()
        local stages=require('ActivityZumaLevelCfg')
        local talents=require('ActivityZumaTalentCfg')
        local tasks=require('AssignmentCfg')
        local points=require('ActivityPointRewardCfg')
        local result={}
        for _,id in ipairs(require('ActivityCfg').get_id_list_by_activity_template[279]) do
            local season={id=id,stages={},talents={},tasks={}}
            for _,key in ipairs(stages.get_id_list_by_main_activity_id[id] or {}) do
                local row=stages[key]
                local tiers={}
                for _,tier in ipairs(row.activity_point_reward) do
                    local cfg=points[tier]
                    assert(cfg.activity_id==id and #cfg.reward_item_list==1, '弹珠目标配置无效')
                    tiers[#tiers+1]={score=cfg.need,value=cfg.reward_item_list[1][2]}
                end
                season.stages[#season.stages+1]={id=key,child=row.activity_id,previous=row.pre_id,
                    kind=row.difficult,first=row.first_reward,replay=row.repeat_reward,tiers=tiers}
            end
            for _,key in ipairs(talents.get_id_list_by_activity_id[id] or {}) do
                local row=talents[key]
                if row.type==1 then
                    season.talents[#season.talents+1]={id=key,need=row.need,requires=row.pre_id_list}
                end
            end
            for _,key in ipairs(tasks.get_id_list_by_activity_id[id] or {}) do
                local row=tasks[key] or require('AssignmentCfg2')[key]
                local args=row.additional_parameter
                season.tasks[#season.tasks+1]={id=key,kind=row.condition,need=row.need,target=args[1],param=args[2] or 0}
            end
            if #season.stages>0 then result[#result+1]=season end
        end
        return result
    end)()""")
    for season in seasons:
        for key in ('stages', 'talents'):
            season[key] = {row['id']: row for row in season[key]}
    return {season['id']: season for season in seasons}


def _opened(activities: list[dict]) -> dict[int, int]:
    """关卡排期和主活动排期分别校验。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (279, 280)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _projection(user: dict) -> dict:
    """恢复账号当前展示期和切换审计, 拒绝损坏的投影记录."""
    raw = user.get('marble_projection')
    if raw is None:
        return {'activity_id': 0, 'audit': []}
    if not isinstance(raw, dict):
        raise ValueError('轨道弹珠投影记录无效')
    activity = raw.get('activity_id', 0)
    audit = raw.get('audit', [])
    if (type(activity) is not int or activity and activity not in _catalog()
            or not isinstance(audit, list) or any(not isinstance(row, dict) for row in audit)):
        raise ValueError('轨道弹珠投影记录无效')
    return {'activity_id': activity, 'audit': audit}


def _record_projection(user: dict, activity: int, source: str, operator: str | None = None,
                       now: int | None = None) -> int:
    """写入当前投影, 仅在活动编号变化时追加账号级审计."""
    state = _projection(user)
    previous = state['activity_id']
    if previous != activity:
        state['audit'].append({
            'time': int(time.time()) if now is None else now,
            'target_uid': user.get('uid'),
            'from_activity_id': previous or None,
            'to_activity_id': activity,
            'source': source,
            'operator': operator,
        })
        state['activity_id'] = activity
    user['marble_projection'] = state
    return previous


def switch_marble_projection(user: dict, activity_id: int, operator: str,
                             source: str = 'gm', now: int | None = None) -> dict:
    """GM 在已配置期次间切换投影, 不改动任何一期的进度或天赋数据."""
    if type(activity_id) is not int or activity_id not in _catalog():
        raise ValueError('轨道弹珠投影期次无效')
    if not isinstance(operator, str) or not operator.strip():
        raise ValueError('轨道弹珠投影操作人无效')
    if not isinstance(source, str) or not source.strip():
        raise ValueError('轨道弹珠投影来源无效')
    previous = _record_projection(user, activity_id, source.strip(), operator.strip(), now)
    if previous == activity_id or not user['marble_projection']['audit']:
        return {'from_activity_id': previous or None, 'to_activity_id': activity_id,
                'changed': previous != activity_id}
    return {**user['marble_projection']['audit'][-1], 'changed': True}


def select_marble_activity(user: dict, activity_id: int, source: str = 'player',
                           operator: str | None = None, now: int | None = None) -> int:
    """记录玩家进入或操作某一期, 供入口路由和 GM 共用."""
    if type(activity_id) is not int or activity_id not in _catalog():
        raise ValueError('轨道弹珠投影期次无效')
    return _record_projection(user, activity_id, source, operator, now)


def current_marble_activity(user: dict, activities: list[dict], *, persist: bool = False) -> int | None:
    """选最近进入且仍开放的期, 缺失或失效时默认父编号最大的开放期."""
    opened = _opened(activities)
    parents = [key for key, template in opened.items() if template == 279 and key in _catalog()]
    if not parents:
        return None
    state = _projection(user)
    activity = state['activity_id'] if state['activity_id'] in parents else max(parents)
    if persist and state['activity_id'] != activity:
        source = 'fallback' if state['activity_id'] in _catalog() else 'default'
        _record_projection(user, activity, source)
    return activity


def marble_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录消息没有活动编号，按开放期下发该期天赋和各关最高分。"""
    opened = _opened(activities)
    parents = [key for key, template in opened.items() if template == 279 and key in _catalog()]
    if not parents:
        return []
    state = _projection(user)
    activity = state['activity_id'] if state['activity_id'] in parents else max(parents)
    if state['activity_id'] != activity:
        _record_projection(user, activity, 'fallback' if state['activity_id'] in _catalog() else 'default')
    saved = user.get('marble', {}).get(str(activity), {})
    scores = saved.get('scores', {})
    missions = [{'id': stage, 'score': scores[str(stage)]} for stage in _catalog()[activity]['stages']
                if str(stage) in scores]
    return [(79001, {'finish_mission': missions, 'talent_list': saved.get('talents', []),
                     'value': saved.get('value', 0), 'endless_all_score': saved.get('endless', 0)})]


def _tasks(user: dict, season: dict, state: dict) -> bool:
    """以各难度通关次数、单关最高分和无尽累计热度推进活动任务。"""
    changed = False
    tasks = user.setdefault('tasks', {})
    for task in season['tasks']:
        kind, target, param = task['kind'], task['target'], task['param']
        if kind == 51201:
            value = state['counts'].get(str(param), 0)
        elif kind in (51202, 51203):
            value = int(state['scores'].get(str(target), -1) >= param)
        elif kind == 310201:
            value = int(state.get('endless', 0) >= target)
        else:
            continue
        changed |= advance_activity_task(tasks, task['id'], min(task['need'], value))
    return changed


def _settle(user: dict, season: dict, state: dict, request: dict, opened: dict) -> tuple[dict, list]:
    """通关才结算目标、材料和对应的春节盖章进度，退出和失败不推进。"""
    stage = season['stages'].get(request['id'])
    if not stage or opened.get(stage['child']) != 280 or request['result'] not in (1, 2, 3):
        raise ValueError('弹珠关卡未开放或结果无效')
    scores = state.setdefault('scores', {})
    if stage['previous'] and str(stage['previous']) not in scores:
        raise ValueError('弹珠前置关卡未通关')
    if request['result'] != 1:
        return {'result': 0, 'first': 0, 'value': 0}, []
    key, score = str(stage['id']), request['score']
    first = key not in scores
    previous = scores.get(key, 0)
    gain = stage['first'] if first else stage['replay']
    gain += sum(tier['value'] for tier in stage['tiers'] if previous < tier['score'] <= score)
    scores[key] = max(score, previous)
    state['value'] = state.get('value', 0) + gain
    counts, kind = state.setdefault('counts', {}), str(stage['kind'])
    counts[kind] = counts.get(kind, 0) + 1
    if stage['kind'] == 4:
        state['endless'] = state.get('endless', 0) + score
    if max(state['value'], state.get('endless', 0)) > 0xffffffff:
        raise ValueError('弹珠积分超出协议范围')
    pushes = []
    changed = _tasks(user, season, state)
    if request['activity_id'] == 312791 and stage['id'] == 4005 and stamp_task_open(MARBLE_STAMP):
        changed |= advance_activity_task(user['tasks'], MARBLE_STAMP, 1)
    if changed:
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return {'result': 0, 'first': int(first), 'value': gain}, pushes


def marble_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """购买返回剩余材料, 重置退还已付费用, 研习关通关同步箱庭任务."""
    activity = request['activity_id']
    opened = _opened(build_available_activities())
    season = _catalog().get(activity)
    if not season or opened.get(activity) != 279:
        raise ValueError('弹珠活动未开放')
    _projection(user)
    archive = user.setdefault('marble', {})
    state = archive.get(str(activity), {})
    if command == 79002:
        response, pushes = _settle(user, season, state, request, opened)
        if request['result'] == 1:
            archive[str(activity)] = state
            if activity == 312791 and request['id'] == 4005:
                from .resident_world import spring_world_pushes
                pushes.extend(spring_world_pushes(user, 10109))
        _record_projection(user, activity, 'player')
        return response, pushes
    talents = state.get('talents', [])
    available = state.get('value', 0)
    if command == 79004:
        key = request['talent_id']
        talent = season['talents'].get(key)
        if not talent or key in talents or available < talent['need']:
            raise ValueError('弹珠天赋不可激活')
        if any(parent and parent not in talents for parent in talent['requires']):
            raise ValueError('弹珠天赋前置未满足')
        state['talents'] = [*talents, key]
        value = state['value'] = available - talent['need']
    elif command == 79006:
        if len(set(talents)) != len(talents) or any(key not in season['talents'] for key in talents):
            raise ValueError('弹珠天赋记录无效')
        value = sum(season['talents'][key]['need'] for key in talents)
        if not value or available + value > 0xffffffff:
            raise ValueError('没有可退还的天赋材料或超出协议范围')
        state.update(talents=[], value=available + value)
    else:
        raise ValueError('弹珠活动指令无效')
    archive[str(activity)] = state
    _record_projection(user, activity, 'player')
    return {'result': 0, 'value': value}, []
