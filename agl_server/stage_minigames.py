"""珠绣与文明演算。79511 和 79512 的含义取决于收发方向。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .task_progress import advance_activity_task

SNAKE = 313531
CIVILIZATION = 343731


def _open(activities: list[dict], parent: int) -> set[int] | None:
    """区分主活动未开放与主活动开放但子关均未开放。"""
    template = 353 if parent == SNAKE else 373
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row['template'] in (template, template + 1)
              and row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    main = active.get(parent)
    if not main or main['template'] != template:
        return None
    return {key for key in main['sub_activity_id_list'] if active.get(key, {}).get('template') == template + 1}


@lru_cache(maxsize=1)
def _snake_stages() -> dict:
    """按客户端关卡顺序读取前置、子活动和目标数。"""
    rows = read_client_data("""(function()
        local stages=require('ActivityEatSnakeCfg')
        local rows={}
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            rows[#rows+1]={id=id,child=row.activity_id,previous=row.pre_stage,limit=#row.target_list}
        end
        return rows
    end)()""")
    return {row['id']: row for row in rows}


def _snake_page(user: dict) -> dict:
    """客户端按列表下标读关卡，拒绝跳关、越界或损坏的星级。"""
    saved = user.get('eat_snake', {})
    if not isinstance(saved, dict):
        raise ValueError('珠绣存档无效')
    stages = []
    for key, row in _snake_stages().items():
        if str(key) not in saved:
            continue
        star = saved[str(key)]
        if (type(star) is not int or not 1 <= star <= row['limit']
                or row['previous'] and str(row['previous']) not in saved):
            raise ValueError('珠绣关卡进度无效')
        stages.append({'stage_id': key, 'target': star})
    return {'activity_id': SNAKE, 'stage_list': stages}


@lru_cache(maxsize=1)
def _civilization() -> tuple[dict, dict, dict]:
    """建立关卡、角色与图鉴索引，通用强化与专属强化各自按组校验。"""
    config = read_client_data("""(function()
        local stages=require('ActivityCivilizationStageCfg')
        local days=require('ActivityCivilizationSettingCfg')
        local levels=require('ActivityCivilizationFactorLevelCfg')
        local heroes=require('ActivityCivilizationHeroCfg')
        local book=require('ActivityCivilizationIlluCfg')
        local result={stages={},heroes={},book={}}
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            local pools={}
            for _,key in ipairs(levels.get_id_list_by_type[row.type]) do
                local pool=levels[key].factor_pool
                if #pool>0 then pools[#pools+1]=pool end
            end
            result.stages[#result.stages+1]={id=id,child=row.activity_id,pools=pools,
                days=#days.get_id_list_by_type[row.type]}
        end
        for _,id in ipairs(heroes.all) do
            local row=heroes[id]
            result.heroes[#result.heroes+1]={id=id,pools={row.hex_skill_1,row.hex_skill_2,row.hex_skill_3}}
        end
        for _,id in ipairs(book.all) do
            local row=book[id]
            result.book[#result.book+1]={id=id,target=row.target_id,group=row.group_id}
        end
        return result
    end)()""")
    return tuple({row['id']: row for row in config[key]} for key in ('stages', 'heroes', 'book'))


def _civilization_page(user: dict) -> dict:
    """恢复已胜关卡与已收集图鉴，保持首次入手顺序。"""
    stages, _, book = _civilization()
    saved = user.get('civilization', {})
    if not isinstance(saved, dict):
        raise ValueError('文明演算存档无效')
    page = {'activity_id': CIVILIZATION}
    for field, catalog in (('stage_list', stages), ('illustrations_list', book)):
        rows = saved.get(field, [])
        if (not isinstance(rows, list) or any(type(key) is not int or key not in catalog for key in rows)
                or len(rows) != len(set(rows))):
            raise ValueError('文明演算记录无效')
        page[field] = list(rows)
    return page


def stage_minigame_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按下行协议分别恢复珠绣和文明演算，不在登录时写档。"""
    pushes = []
    if _open(activities, SNAKE) is not None:
        pushes.append((79510, _snake_page(user)))
    if _open(activities, CIVILIZATION) is not None:
        pushes.append((79511, _civilization_page(user)))
    return pushes


def _snake_result(user: dict, request: dict, opened: set[int]) -> tuple[list, dict]:
    """只按各关历史最高星级推进任务，低星重玩后纠正客户端覆盖的星数。"""
    key, star = request['stage_id'], request['star']
    row = _snake_stages().get(key)
    if not row or row['child'] not in opened or not 1 <= star <= row['limit']:
        raise ValueError('珠绣关卡未开放或星级无效')
    page = _snake_page(user)
    saved = user.setdefault('eat_snake', {})
    if row['previous'] and str(row['previous']) not in saved:
        raise ValueError('珠绣前置关卡未完成')
    best = saved.get(str(key), 0)
    saved[str(key)] = max(best, star)
    total = sum(stage['target'] for stage in page['stage_list']) + max(0, star - best)
    return ([(79510, page)] if star < best else []), {(170003, SNAKE): total}


def _selections(ids: list[int], pools: list[list[int]]) -> set[int]:
    """检查选择属于本局配置，禁止同组多选。"""
    groups = {key: index for index, pool in enumerate(pools) for key in pool}
    if any(key not in groups for key in ids) or len({groups[key] for key in ids}) != len(ids):
        raise ValueError('文明演算强化来源无效或同组重复')
    return set(ids)


def _civilization_result(user: dict, request: dict, opened: set[int]) -> tuple[list, dict]:
    """战败可收录图鉴，只有胜利才记录关卡并推进对应角色的通关任务。"""
    stages, heroes, book = _civilization()
    key, hero = request['stage_id'], request['hero_id']
    stage = stages.get(key)
    if not stage or stage['child'] not in opened or hero not in heroes or request['age'] > stage['days']:
        raise ValueError('文明演算关卡、角色或天数无效')
    if request['sign'] and request['age'] < stage['days'] - 1:
        raise ValueError('文明演算尚未达到决胜日')
    selected = _selections(request['collect_skill'], stage['pools'])
    selected.update(_selections(request['hero_materials'], heroes[hero]['pools']))
    page = _civilization_page(user)
    entries = page['illustrations_list']
    for item in request['illustrations_list']:
        row = book.get(item)
        if not row or (row['group'] != 1 and row['target'] not in selected):
            raise ValueError('文明演算图鉴与本场强化不符')
        if item not in entries:
            entries.append(item)
    stages_won = page['stage_list']
    first = request['sign'] and key not in stages_won
    if first:
        stages_won.append(key)
    user.setdefault('civilization', {}).update(stage_list=stages_won, illustrations_list=entries)
    progress = {(2305, 0): 0, (2306, 1): 0, (2306, 2): 0}
    for item in entries:
        group = book[item]['group']
        if group == 4:
            progress[2305, 0] += 1
        elif group in (2, 3):
            progress[2306, group - 1] += 1
    if request['sign'] and key == 1:
        progress[2304, hero] = 1
    return ([(79511, page)] if first else []), progress


def stage_minigame_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """珠绣按最高星数推进箱庭和盖章任务, 奖励由普通任务领取事务统一处理."""
    from .gameplay_data import client_catalog, task_data
    parent = SNAKE if command == 79511 else CIVILIZATION
    opened = _open(build_available_activities(), parent)
    if opened is None or request['activity_id'] != parent:
        raise ValueError('小游戏活动未开放')
    handler = _snake_result if command == 79511 else _civilization_result
    pushes, progress = handler(user, request, opened)
    changed = False
    tasks = user.setdefault('tasks', {})
    for task in client_catalog()['tasks']:
        if task['activity_id'] != parent:
            continue
        params = task.get('additional_parameter') or [0]
        value = progress.get((task['condition'], params[0]), 0)
        changed |= advance_activity_task(tasks, task['id'], min(value, task['need']))
    if command == 79511:
        from .resident_world import spring_world_pushes
        from .spring_stamp import update_stamp_tasks
        pushes.extend(spring_world_pushes(user, 10113))
        changed |= update_stamp_tasks(user, build_available_activities())
    if changed:
        pushes.append((28001, task_data(user)))
    return {'result': 0}, pushes
