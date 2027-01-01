"""刺桐与春节箱庭的主支线、脚本参数和玩法进度持久化."""

import calendar
from copy import deepcopy
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, drop_config, roll_drops
from .resident_catalog import resident_rows, resident_config, append_unique
from .spring_stamp import spring_progress

WORLD_COMMANDS = {28820, 28822, 28830, 28832}
WORLD_ACTIVITY = 323641


def world_activity_open(activity: int) -> bool:
    """刺桐常驻, 春节地图和任务共用同一活动窗口."""
    if activity != 313641:
        return activity == WORLD_ACTIVITY
    now = int(time.time())
    return any(row['activity_id'] == activity and row.get('template') == 364
               and row.get('state') == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in build_available_activities())


def world_catalog() -> tuple[dict, dict]:
    """春节箱庭开放时加载本期任务, 关闭时保留旧档."""
    return _world_catalog(world_activity_open(313641))


@lru_cache(maxsize=2)
def _world_catalog(spring: bool) -> tuple[dict, dict]:
    """按箱庭活动号缓存主线、支线和隐藏任务, 依配置保持先后顺序."""
    mains = {c['main_task_id']: c for c in resident_rows('SandplayTaskMainCfg')
             if c['activity_id'] == WORLD_ACTIVITY or spring and c['activity_id'] == 313641}
    tasks = {c['task_id']: c for c in resident_rows('SandplayTaskCfg') if c['main_task_id'] in mains}
    return mains, tasks


def world_state(user: dict) -> dict:
    """建立箱庭独立任务记录；任务前置由实际完成记录决定。"""
    state = user.setdefault('resident_world', {})
    state.setdefault('quests', {})
    state.setdefault('parameters', {})
    state.setdefault('sea_stages', [])
    return state


def world_condition(state: dict, condition_id: int) -> bool:
    """读取箱庭配置中的主任务完成条件，不以入口解锁代替任务完成。"""
    cfg = resident_config('ConditionCfg', condition_id)
    return cfg['type'] == 100 and state['quests'].get(str(cfg['params'][0]), {}).get('status') == 9


def world_refresh(user: dict) -> dict:
    """根据前置开放任务, 春节时间和小游戏进度仅从时间表与已保存的实绩恢复."""
    state = world_state(user)
    mains, tasks = world_catalog()
    for main_id, cfg in mains.items():
        conditions = [world_condition(state, i) for i in cfg['unlock_param']]
        if conditions and not (all(conditions) if cfg['unlock_operation'] == 2 else any(conditions)):
            continue
        main = state['quests'].setdefault(str(main_id), {'id': main_id,
            'status': 2 if cfg['receive_npc'] else 3, 'task_list': [], 'expired_timestamp': 0})
        if main['status'] != 3:
            continue
        finished = {r['id'] for r in main['task_list'] if r['status'] == 1}
        for task_id, task in tasks.items():
            if task['main_task_id'] != main_id:
                continue
            previous = task['pre_task_id']
            unlocked = not previous or (all(i in finished for i in previous) if task['pre_operation'] == 2
                                         else any(i in finished for i in previous))
            if unlocked and not any(r['id'] == task_id for r in main['task_list']):
                main['task_list'].append({'id': task_id, 'progress': 0, 'status': 0})
            if not unlocked or cfg['activity_id'] != 313641 or task['condition'] == 60:
                continue
            row = next(entry for entry in main['task_list'] if entry['id'] == task_id)
            params = task['additional_parameter']
            if task['condition'] == 61:
                progress = int(time.time() >= calendar.timegm(params) - 8 * 3600)
            elif task['condition'] == 50103:
                from .resident_music import music_grade_task
                progress = music_grade_task(user, params) if user.get('resident', {}).get('music') else 0
            else:
                progress = spring_progress(user, task['condition'], params[0] if params else 0)
            row['progress'] = max(row['progress'], min(progress, task['need']))
    return state


def world_data(user: dict) -> dict:
    """首次和重新登录用 28801 恢复任务；操作使用 28803 增量更新。"""
    state = world_refresh(user)
    mains, _ = world_catalog()
    return {'quest_list': deepcopy([state['quests'][str(i)] for i in mains if str(i) in state['quests']])}


def spring_world_pushes(user: dict, *quests: int) -> list:
    """小游戏结算只推送已开放且进行中的相关箱庭任务."""
    if not world_activity_open(313641):
        return []
    state = world_refresh(user)['quests']
    mains, _ = _world_catalog(True)
    rows = [state[str(key)] for key in quests if mains.get(key, {}).get('activity_id') == 313641
            and state.get(str(key), {}).get('status') == 3]
    return [(28803, {'quest_list': deepcopy(rows)})] if rows else []


def world_task(user: dict, task_id: int) -> tuple[dict, dict]:
    """校验子任务属于当前活动且已开始，不允许跳过前置。"""
    _, tasks = world_catalog()
    cfg = tasks.get(task_id)
    if cfg is None:
        raise ValueError('箱庭子任务不存在')
    main = world_refresh(user)['quests'].get(str(cfg['main_task_id']))
    row = next((r for r in main['task_list'] if r['id'] == task_id), None) if main else None
    if main is None or main['status'] != 3 or row is None:
        raise ValueError('箱庭子任务尚未开放')
    return cfg, row


def world_sea_data(user: dict) -> dict:
    """船战关卡完成与船员技能根据已提交的箱庭子任务恢复。"""
    state = world_refresh(user)
    done = {r['id'] for q in state['quests'].values() for r in q['task_list'] if r['status'] == 1}
    return {'data': {'stage_id_list': list(state['sea_stages']),
        'affix': [c['id'] for c in resident_rows('SeaWarfareSkillCfg') if not c['task_id'] or c['task_id'] in done]}}


def world_battle_complete(user: dict, kind: int, stage: int) -> list:
    """只更新本期目录中的船战或箱庭战斗条件，保留已关闭活动的进度。"""
    condition = {84: 330001, 85: 330002}.get(kind)
    if condition is None:
        return []
    _, tasks = world_catalog()
    state = world_refresh(user)
    rewards = []
    if kind == 84:
        for cfg in resident_rows('SeaWarfareStageCfg'):
            if cfg['stage_id'] == stage and append_unique(state['sea_stages'], cfg['id']):
                rewards.extend(sorted(roll_drops(drop_config(cfg['reward']), 1), key=lambda r: r['id']))
    for main in state['quests'].values():
        if main['status'] != 3:
            continue
        for row in main['task_list']:
            cfg = tasks.get(row['id'])
            if cfg and row['status'] == 0 and cfg['condition'] == condition and stage in cfg['additional_parameter']:
                row['progress'] = min(cfg['need'], row['progress'] + 1)
    return rewards


def world_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按当前目录处理脚本、提交和领奖, 完成加成前置后立即结算饭堂旧速率."""
    state = world_refresh(user)
    mains, _ = world_catalog()
    response = {'result': 0}
    if command == 28832:
        task_id, value = request['param'], request['value']
        if task_id == 0:
            if value != 1:
                raise ValueError('箱庭刷新参数无效')
        else:
            cfg, row = world_task(user, task_id)
            if cfg['condition'] != 60 or value > cfg['need']:
                raise ValueError('箱庭任务不能用脚本参数完成或进度溢出')
            row['progress'] = max(row['progress'], value)
            state['parameters'][str(task_id)] = row['progress']
    elif command == 28822:
        ids = request['quest_task_id']
        if not ids or len(set(ids)) != len(ids):
            raise ValueError('箱庭子任务列表为空或重复')
        rows = []
        for task_id in ids:
            cfg, row = world_task(user, task_id)
            if row['progress'] < cfg['need']:
                raise ValueError('箱庭子任务尚未完成')
            rows.append(row)
        for row in rows:
            row['status'] = 1
        response['reward_list'] = []
    elif command == 28820:
        ids = request['quest_id_list']
        if not ids or len(set(ids)) != len(ids):
            raise ValueError('箱庭主任务列表为空或重复')
        rewards = []
        for main_id in ids:
            cfg, main = mains.get(main_id), state['quests'].get(str(main_id))
            if cfg is None or main is None:
                raise ValueError('箱庭主任务尚未开放')
            if main['status'] == 9:
                continue
            end = next((r for r in main['task_list'] if r['id'] == cfg['end_task_id']), {})
            if main['status'] != 3 or end.get('status') != 1:
                raise ValueError('箱庭主任务尚未完成')
            rewards.extend({'id': item, 'num': amount} for item, amount in cfg['reward'])
        for main_id in ids:
            state['quests'][str(main_id)]['status'] = 9
        grant_rewards(user, rewards)
        response['reward_list'] = rewards
    elif command == 28830:
        main = state['quests'].get(str(request['quest_id']))
        if request['quest_id'] not in mains or main is None or main['status'] not in (2, 3):
            raise ValueError('箱庭主任务不能接取')
        main['status'] = 3
    else:
        raise ValueError('未知箱庭任务请求')
    pushes = [(28803, world_data(user)), (86035, world_sea_data(user))]
    if command == 28820 and any(mains[key]['activity_id'] == 313641 for key in ids):
        from .auto_cook import auto_cook_pushes, _rules
        if any(not boost['stage'] and boost['target'] in ids for boost in _rules()['boosts']):
            pushes.extend(auto_cook_pushes(user, build_available_activities()))
    return response, pushes
