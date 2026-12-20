"""预览任务的开放活动筛选、进度投影与批量领奖."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


PREVIEW_TASK_TEMPLATE = 200


def _as_list(value) -> list:
    """把 Lua 空数组和空对象统一为 Python 列表."""
    return value if isinstance(value, list) else []


@lru_cache(maxsize=1)
def preview_task_catalog() -> dict:
    """读取模板 200 的活动和 AssignmentCfg 任务, 保留客户端配置顺序."""
    catalog = read_client_data('''(function()
        local result={activities={},tasks={}}
        local activities=require('ActivityCfg')
        local assignments=require('AssignmentCfg')
        local assignments2=require('AssignmentCfg2')
        for _,activity_id in ipairs(activities.get_id_list_by_activity_template[200] or {}) do
            result.activities[#result.activities+1]=activity_id
            local ids=(assignments.get_id_list_by_activity_id or {})[activity_id] or {}
            local rows={}
            for _,id in ipairs(ids) do
                local c=assignments[id] or assignments2[id]
                if c and c.activity_id==activity_id and (c.type==401 or c.type==402) then
                    rows[#rows+1]={id=id,type=c.type,phase=c.phase or 0,need=c.need or 0,
                        activity_id=c.activity_id or activity_id,condition=c.condition or 0,
                        additional_parameter=c.additional_parameter or {},reward=c.reward or {}}
                end
            end
            result.tasks[tostring(activity_id)]=rows
        end
        return result
    end)()''')
    activities = [int(activity) for activity in _as_list(catalog.get('activities'))]
    tasks = {}
    for activity in activities:
        rows = []
        for row in _as_list((catalog.get('tasks') or {}).get(str(activity))):
            row['id'] = int(row['id'])
            row['activity_id'] = int(row.get('activity_id', activity))
            row['need'] = int(row.get('need', 0))
            row['reward'] = _as_list(row.get('reward'))
            rows.append(row)
        tasks[activity] = rows
    return {'activities': activities, 'tasks': tasks,
            'by_id': {cfg['id']: cfg for rows in tasks.values() for cfg in rows}}


def _active_rows(activities: list[dict], now: int | None = None) -> dict[int, dict]:
    """只接受模板、状态和时间窗均有效的预览任务活动."""
    now = int(time.time()) if now is None else now
    default_stop = now + 5 * 365 * 86400
    return {row['activity_id']: {**row, 'stop_time': row.get('stop_time', default_stop)} for row in activities
            if row.get('template') == PREVIEW_TASK_TEMPLATE and row.get('state') == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', default_stop)
            and row.get('activity_id') in preview_task_catalog()['tasks']}


def _visible(entry: dict, need: int) -> tuple[int, int]:
    """只比较协议可见的进度与领取标记, 忽略存档扩展字段."""
    return max(0, min(need, int(entry.get('progress', 0)))), int(entry.get('complete_flag', 0))


def _project(user: dict, active: dict, before: dict | None = None) -> list[tuple]:
    """按配置顺序投影全量或增量, 无变化时省略空帧."""
    if not active:
        return []
    rows = []
    for activity, definitions in preview_task_catalog()['tasks'].items():
        if activity not in active:
            continue
        for cfg in definitions:
            key = str(cfg['id'])
            progress, flag = _visible(user.get('tasks', {}).get(key, {}), cfg['need'])
            if before is not None and (progress, flag) == _visible(before.get('tasks', {}).get(key, {}), cfg['need']):
                continue
            rows.append({'id': cfg['id'], 'progress': progress, 'complete_flag': flag,
                         'expired_timestamp': active[activity]['stop_time']})
    if not rows:
        return []
    if before is None:
        return [(28023, {'assignment_list': rows, 'send_type': 0})]
    return [(28021, {'progress_list': rows})]


def _assignment_count(saved: dict, ids: list) -> int:
    """只统计指定任务的已提交记录."""
    return sum(saved.get(str(task), {}).get('complete_flag') == 1 for task in ids)


def preview_task_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录和日切时更新当日登录与累计提交记录, 下发全量列表."""
    from .task_progress import advance_activity_task
    active = _active_rows(activities)
    for activity in active:
        for cfg in preview_task_catalog()['tasks'][activity]:
            if cfg['condition'] in (1, 501):
                saved = user.setdefault('tasks', {})
                value = 1 if cfg['condition'] == 1 else _assignment_count(saved, cfg['additional_parameter'])
                advance_activity_task(saved, cfg['id'], min(value, cfg['need']))
    return _project(user, active)


def _battle_increment(cfg: dict, common: dict, stage: int, clears: int, sweep: bool) -> int:
    """按已验证的关卡、子活动和手动出战顺序匹配通关任务."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    if condition == 402:
        # 150085 还要求联机助力, 单凭关卡编号不能判定.
        if cfg['id'] != 150085 and (params == [0] or stage in params):
            return clears
    elif condition in (403, 1013) and len(params) >= 2:
        activities = params[0] if isinstance(params[0], list) else [params[0]]
        stages = params[1] if isinstance(params[1], list) else [params[1]]
        if common.get('activity_id') in activities and stage in stages:
            return clears
    elif condition in (1001, 1002) and not sweep:
        from .battle_data import _resolve_battle_hero_id
        team = [hero for hero in common.get('hero_list', []) if hero['hero_id']]
        for hero in (team[:1] if condition == 1001 else team[1:]):
            if _resolve_battle_hero_id(hero['hero_id'], hero['hero_type']) == params[0]:
                return clears
    return 0


def preview_task_progress_pushes(before: dict, after: dict, activities: list[dict] | None = None,
                                 *, common=None, stage=0, clears=0, sweep=False,
                                 order=0, submitted=False) -> list[tuple]:
    """在业务副本上推进通关、订单和任务提交, 只返回本次可见变化."""
    from .task_progress import advance_activity_task
    active = _active_rows(activities if activities is not None else build_available_activities())
    for activity in active:
        for cfg in preview_task_catalog()['tasks'][activity]:
            saved = after.get('tasks', {})
            entry = saved.get(str(cfg['id']), {})
            if entry.get('complete_flag'):
                continue
            current = entry.get('progress', 0)
            if submitted and cfg['condition'] == 501:
                value = _assignment_count(saved, cfg['additional_parameter'])
            elif order and cfg['condition'] == 2235 and cfg['additional_parameter'] == [order]:
                value = current + 1
            elif common and clears > 0:
                value = current + _battle_increment(cfg, common, stage, clears, sweep)
            else:
                continue
            if value > current:
                advance_activity_task(after.setdefault('tasks', {}), cfg['id'], min(cfg['need'], value))
    return _project(after, active, before)


def preview_task_request(user: dict, request: dict, activities: list[dict] | None = None) -> dict:
    """整批校验预览任务的开放状态、进度和幂等标记后发放奖励."""
    ids = list(request.get('id_list') or [])
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('预览任务列表为空或重复')
    rows = _active_rows(activities if activities is not None else build_available_activities())
    definitions = preview_task_catalog()['by_id']
    planned = []
    saved = user.get('tasks', {})
    for task_id in ids:
        cfg = definitions.get(task_id)
        if not cfg or cfg['activity_id'] not in rows or cfg['need'] <= 0 or not cfg['reward']:
            raise ValueError('预览任务未开放或不存在')
        entry = saved.get(str(task_id), {})
        if entry.get('complete_flag') or int(entry.get('progress', 0)) < cfg['need']:
            raise ValueError('预览任务尚未完成或奖励已领取')
        planned.append((task_id, cfg))
    rewards = [{'id': int(item), 'num': int(amount)}
               for _, cfg in planned for item, amount in _as_list(cfg['reward'])]
    values = give_items(user, rewards) if rewards else []
    for task_id, _ in planned:
        user.setdefault('tasks', {}).setdefault(str(task_id), {})['complete_flag'] = 1
    return {'result': 0, 'reward_list': values}
