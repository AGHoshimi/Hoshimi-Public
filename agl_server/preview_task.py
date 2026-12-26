"""预览任务的开放活动筛选、进度投影与批量领奖."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .preview_activities import PREVIEW_BATTLES, PREVIEW_COMMANDS, preview_activity_value
from .preview_battle import (RECORD_CONDITIONS, VICTORY_CONDITIONS, preview_growth_value, preview_record_value,
                             preview_reforge_chapter, preview_victory_matches)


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


def _challenge_battle(user: dict):
    """独立预览期同样校验战绩, 非法旧档不影响其他预览任务的展示."""
    from .server_clock import business_day
    from .sp_hero_battle import sp_battle_state
    try:
        return sp_battle_state(user, business_day(int(time.time())), False)
    except ValueError:
        return None


def _all_stages_cleared(user: dict, cfg: dict) -> bool:
    """整组通关只认对应复刻的记录, 迷蝶两项的父编号互换, 以配置关卡集绑定子活动."""
    parent, stages = cfg['additional_parameter']
    if not stages:
        return False
    if cfg['id'] == 150069 and parent == 1061081:
        from .parkour import _catalog
        children = {row['stage']: child for child, row in _catalog().items() if row['parent'] == 1061101}
        records = user.get('battle_progress', {})
        return all(stage in children and records.get(f'24:{children[stage]}', {}).get('clear_times', 0) > 0
                   for stage in stages)
    if cfg['id'] == 150070 and parent == 1061101:
        from .first_pass import _catalog
        children = {row['stage']: child for child, row in _catalog()['games'].items() if row['parent'] == 1061081}
        records = user.get('first_pass', {})
        return isinstance(records, dict) and all(stage in children and records.get(children[stage]) in (2, 3)
                                                 for stage in stages)
    if parent == 282911:
        from .hero_enhance import _catalog, _cleared
        levels = _catalog()['events'].get(parent, [])
        return all(stage in levels and _cleared(user, stage) for stage in stages)
    if parent == 0 and cfg['activity_id'] == 262003:
        combat = _challenge_battle(user)
        return combat is not None and all(stage in combat.story for stage in stages)
    return False


def _challenge_progress(user: dict, cfg: dict, grill: int = 0) -> int:
    """预览条件取已保存的关卡、熟练度、首领分及累计收入, 烧烤难度只取本次成功结算."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    if condition == 302 and params == [53100]:
        queue = user.get('sp_hero_entrust')
        earned = queue.get('earned', 0) if isinstance(queue, dict) else 0
        return earned if type(earned) is int and 0 <= earned <= 2_000_000_000 else 0
    if condition == 302 and params == [53101]:
        from .sp_hero_challenge import _claimed_wreaths
        saved = user.get('tasks', {})
        return max(saved.get('202805', {}).get('progress', 0), _claimed_wreaths(saved))
    if condition == 160004:
        state = user.get('sp_hero_challenge')
        return int(isinstance(state, dict) and params[0] in _as_list(state.get('cleared')))
    if condition == 160006 and grill:
        from .sp_hero_challenge import _rules
        return int(_rules()['grills'][grill]['difficulty'] == params[0])
    if condition in (160007, 160003):
        combat = _challenge_battle(user)
        if combat is None:
            return 0
        if condition == 160007:
            return int(any(row['value'] >= params[0] for row in combat.training.values()))
        return int(any(row['stage_id'] == params[0] and row['score'] >= params[1]
                       for row in combat.boss['score_info_list']))
    return 0


def preview_task_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录和日切按成长、分期活动记录及任务提交历史恢复进度, 不反推战斗次数."""
    from .task_progress import advance_activity_task
    active = _active_rows(activities)
    for activity in active:
        for cfg in preview_task_catalog()['tasks'][activity]:
            if cfg['condition'] == 1:
                value = 1
            elif cfg['condition'] in (2, 102, 218):
                value = preview_growth_value(user, cfg)
            elif cfg['condition'] in RECORD_CONDITIONS:
                value = preview_record_value(user, cfg)
            elif cfg['condition'] == 161009:
                value = preview_reforge_chapter(user, cfg['additional_parameter'][0])
            elif cfg['condition'] == 501:
                value = _assignment_count(user.get('tasks', {}), cfg['additional_parameter'])
            elif cfg['condition'] == 1013:
                value = int(_all_stages_cleared(user, cfg))
            elif activity == 212002 and cfg['condition'] == 19002:
                from .india_nian import india_nian_seals
                value = int(cfg['additional_parameter'][0] in india_nian_seals(user))
            elif activity == 262003:
                value = _challenge_progress(user, cfg)
            else:
                value = preview_activity_value(user, cfg)
            if value > 0:
                advance_activity_task(user.setdefault('tasks', {}), cfg['id'], min(value, cfg['need']))
    return _project(user, active)


_SHARED_ADVANCE_ACTIVITIES = {
    262001: (242241, 242242),
    262003: (242243, 242244, 242245),
    272001: (272241, 272242, 272243),
    282001: (282241, 282242, 282243),
    282002: (282244, 282245, 282246),
}


def _battle_increment(cfg: dict, common: dict, stage: int, clears: int, sweep: bool) -> int:
    """能力增幅复用关卡须匹配任务期次, 其余按单关、子活动和手动出战顺序匹配次数."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    if condition == 402:
        # 150085 还要求联机助力, 单凭关卡编号不能判定.
        if params == [0]:
            return clears
        if (6040124 <= stage <= 6040126
                and common.get('activity_id') not in _SHARED_ADVANCE_ACTIVITIES.get(cfg['activity_id'], ())):
            return 0
        if cfg['id'] != 150085 and stage in params:
            return clears
    elif condition == 407 and common.get('type') == 2 and params == [stage]:
        return clears
    elif condition == 403 and common.get('type') == 1006 and not sweep and len(params) >= 2:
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
                                 order=0, submitted=False, challenge=False, grill=0, battle=None,
                                 training=False, reforge=0, command=0, cook_income=0, duel_win=0) -> list[tuple]:
    """按本次结算推进参与次数、胜场和实领收入, 可恢复的条件读取同一副本的玩法记录."""
    from .task_progress import advance_activity_task
    conditions = PREVIEW_COMMANDS.get(command, ())
    if battle and clears > 0 and not sweep:
        conditions = PREVIEW_BATTLES.get(common['type'], ())
    active = _active_rows(activities if activities is not None else build_available_activities())
    for activity in active:
        for cfg in preview_task_catalog()['tasks'][activity]:
            saved = after.get('tasks', {})
            entry = saved.get(str(cfg['id']), {})
            if entry.get('complete_flag'):
                continue
            current = entry.get('progress', 0)
            condition = cfg['condition']
            if condition == 50411 and command == 76010 and activity == 202002:
                value = current + 1
            elif condition == 54037 and duel_win and cfg['additional_parameter'] == [duel_win]:
                value = current + 1
            elif condition == 310102 and cook_income > 0 and cfg['additional_parameter'] == [54116]:
                value = current + cook_income
            elif condition == 170004 and command == 84222 and cfg['additional_parameter'] == [293361, 0]:
                value = 1
            elif condition in conditions:
                value = preview_activity_value(after, cfg)
            elif (condition == 2 and clears > 0) or (training and condition in (102, 218)):
                value = preview_growth_value(after, cfg)
            elif reforge and condition == 161009 and cfg['additional_parameter'] == [reforge]:
                value = preview_reforge_chapter(after, reforge)
            elif battle and clears > 0 and condition in RECORD_CONDITIONS:
                value = preview_record_value(after, cfg, common['type'])
            elif battle and clears > 0 and not sweep and condition in VICTORY_CONDITIONS:
                value = current + int(preview_victory_matches(after, cfg, battle, stage))
            elif submitted and cfg['condition'] == 501:
                value = _assignment_count(saved, cfg['additional_parameter'])
            elif cfg['condition'] == 1013 and clears > 0 and stage in cfg['additional_parameter'][1]:
                value = int(_all_stages_cleared(after, cfg))
            elif (activity == 212002 and cfg['condition'] == 19002 and clears > 0
                  and common and common.get('type') == 64):
                from .india_nian import india_nian_seals
                value = int(cfg['additional_parameter'][0] in india_nian_seals(after))
            elif activity == 262003 and cfg['condition'] in (302, 160003, 160004, 160006, 160007) and (
                    challenge or submitted or common and common.get('type') == 66 and clears > 0):
                value = _challenge_progress(after, cfg, grill)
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
