"""任务进度、周期活跃度与奖励领取的持久化。"""

import time

from .battle_rewards import grant_rewards
from .gameplay_protocol import read_client_data
from .regression import active_regression, advance_regression_tasks, regression_catalog, regression_tasks
from .server_clock import business_day
from .new_server import NEW_SERVER, new_server_login, new_server_open
from .spring_stamp import STAMP_ACTIVITY, stamp_task_open


_CLUE_TASK_ACTIVITIES = {200047, 290044, 3500411, 3900411}
_DAILY_ACTIVITIES = {
    *_CLUE_TASK_ACTIVITIES,
    141931, 190045, 190046, 190047, 202341, 222541,
    270045, 4100401, 4042601, 4042902,
    170045, 222142, 302142, 322142, 3600411, 4100403,
    190044, 280050, 330042, 3800403, 4200409,
}


def advance_activity_task(tasks: dict, task_id: int, value: int) -> bool:
    """用活动的累计事实单调更新任务，保留已领取标记及存档扩展字段。"""
    key = str(task_id)
    entry = tasks.get(key, {})
    if entry.get('complete_flag') or entry.get('progress', 0) >= value:
        return False
    entry.update(progress=value, complete_flag=0)
    tasks[key] = entry
    return True


def refresh_task_periods(user: dict, now: int | None = None) -> None:
    """按业务日与周重置任务和邀约次数, 公会任务跟随周任务重置."""
    from .gameplay_data import _RECALL_TASK_ACTIVITY, client_catalog
    day = business_day(int(time.time()) if now is None else now)
    if 'invite_plot' in user:
        from .invite_plot import refresh_invite_day
        refresh_invite_day(user, day)
    periods = {6: day, 5: (day-4) // 7}
    saved = user.setdefault('task_periods', {})
    tasks = user.setdefault('tasks', {})
    for kind, current in periods.items():
        key = str(kind)
        if key in saved and saved[key] != current:
            if kind == 6 and tasks:
                from .preview_task import preview_task_catalog
                for cfg in preview_task_catalog()['by_id'].values():
                    if cfg['type'] == 401:
                        tasks.pop(str(cfg['id']), None)
            for cfg in client_catalog()['tasks']:
                daily = kind == 6 and cfg['type'] == 3001 and cfg['activity_id'] in _DAILY_ACTIVITIES
                recall = kind == 6 and cfg['type'] == 205 and cfg['activity_id'] == _RECALL_TASK_ACTIVITY
                opening = cfg['activity_id'] == NEW_SERVER and cfg['type'] == (1001 if kind == 6 else 1002)
                swimsuit_weekly = kind == 5 and cfg['type'] == 702 and cfg['activity_id'] == 282951
                if cfg['type'] == kind or daily or recall or opening or swimsuit_weekly or (kind == 5 and cfg['type'] == 11):
                    tasks.pop(str(cfg['id']), None)
            user.setdefault('task_points', {}).pop('1' if kind == 6 else '3', None)
            if kind == 5:
                user['passport_weekly_exp'] = 0
        saved[key] = current


def update_task_progress(user: dict, condition: int, amount: int = 1, parameter: int = 0) -> bool:
    """按配置分发事件, 周登录任务 100009 和公会登录按业务日去重, 采购匹配商店列表, 周任务领取只累计到公会任务."""
    from .gameplay_data import _RECALL_TASK_ACTIVITY, client_catalog, task_data
    active = {row['id'] for row in task_data(user)['assignment_list']}
    changed = False
    opening = None
    for cfg in client_catalog()['tasks']:
        if cfg['id'] not in active or cfg['condition'] != condition:
            continue
        if cfg['activity_id'] == NEW_SERVER:
            if opening is None:
                opening = new_server_login(user) if condition == 1 else new_server_open(user)
            if not opening:
                continue
        params = cfg.get('additional_parameter') or []
        if condition == 500 and cfg['type'] != 11:
            continue
        if cfg['type'] == 11 and condition == 600:
            if parameter not in params[0]:
                continue
        elif params and params[0] not in (0, parameter):
            continue
        entry = user.setdefault('tasks', {}).setdefault(str(cfg['id']), {'progress': 0, 'complete_flag': 0})
        if entry['complete_flag'] == 0:
            increment = amount
            daily_login = condition == 1 and (
                (cfg['type'] == 5 and cfg['id'] == 100009) or cfg['type'] == 11
                or (cfg['activity_id'] == _RECALL_TASK_ACTIVITY and cfg['type'] == 206))
            if daily_login:
                if amount <= 0:
                    continue
                increment = 1
            if daily_login or (condition == 1 and cfg['activity_id'] in _CLUE_TASK_ACTIVITIES):
                day = business_day(int(time.time()))
                if entry.get('login_day', -1) >= day:
                    continue
                entry['login_day'] = day
            progress = min(cfg['need'], entry['progress'] + increment)
            changed |= progress != entry['progress']
            entry['progress'] = progress
    return advance_regression_tasks(user, condition, amount, parameter) or changed


def claim_available_task_points(user: dict, point_id: int) -> list[dict]:
    """领取指定活跃度类型中已达成且未领取的全部奖励。"""
    cfg = read_client_data(f"require('ActivityPtCfg')[{int(point_id)}] or {{}}")
    point = user.setdefault('task_points', {}).setdefault(str(point_id), {'point': 0, 'claimed': []})
    rewards = []
    for target, reward_cfg in zip(cfg.get('target', []), cfg.get('reward', [])):
        if target in point['claimed'] or point['point'] < target:
            continue
        current = [{'id': item, 'num': amount} for item, amount in reward_cfg]
        grant_rewards(user, current)
        point['claimed'].append(target)
        rewards.extend(current)
    return rewards


def claim_tasks(user: dict, ids: list[int], task_type: int = 0) -> dict:
    """整批校验任务资格和盖章前置, 按已领周任务数和金色雨花环数量推进后续任务."""
    from .gameplay_data import client_catalog, task_data
    active = {row['id'] for row in task_data(user)['assignment_list']}
    catalog = {cfg['id']: cfg for cfg in client_catalog()['tasks']}
    regression = active_regression(user)
    if regression:
        catalog.update((cfg['id'], cfg) for cfg in regression_tasks(regression['return_vs_id']))
    if (not ids and task_type not in (6, 5)) or len(set(ids)) != len(ids):
        raise ValueError('任务列表为空或重复')
    rewards = []
    weekly = guild_count = 0
    for task_id in ids:
        cfg = catalog.get(task_id)
        if cfg and cfg['activity_id'] == STAMP_ACTIVITY:
            from .resident_world import world_condition, world_state
            if not stamp_task_open(task_id) or not world_condition(world_state(user), cfg['phase']):
                raise ValueError('春节盖章任务未开放')
        if cfg and cfg['activity_id'] == NEW_SERVER and not new_server_open(user):
            raise ValueError('新服任务未开放')
        progress = user.get('tasks', {}).get(str(task_id), {})
        if task_id not in active or not cfg or progress.get('complete_flag') or progress.get('progress', 0) < cfg['need']:
            raise ValueError('任务尚未完成或奖励已领取')
        weekly += cfg['type'] == 5
        guild_count += cfg['type'] == 11
        rewards.extend({'id': item, 'num': amount} for item, amount in cfg['reward'])
    personal = rewards
    if guild_count or task_type == 11:
        if guild_count != len(ids) or task_type not in (0, 11):
            raise ValueError('公会任务类型不符')
        from .guild_income import _credit_guild_income
        assets = (52001, 52002, 52003)
        income = [row for row in rewards if row['id'] in assets]
        personal = [row for row in rewards if row['id'] not in assets]
        _credit_guild_income(user, income, business_day(int(time.time())))
    for task_id in ids:
        user['tasks'][str(task_id)]['complete_flag'] = 1
    if regression:
        retrieve_id, count = regression_catalog()['retrieve']
        if retrieve_id in ids:
            regression['find_time'] = regression.get('find_time', 0) + count
    grant_rewards(user, personal)
    wreaths = sum(row['num'] for row in personal if row['id'] == 53101)
    if wreaths:
        update_task_progress(user, 302, wreaths, 53101)
    if weekly and 'local_guild' in user:
        update_task_progress(user, 500, weekly, 5)
    update_task_progress(user, 300, sum(r['num'] for r in rewards if r['id'] == 22), 22)
    point_id = {6: 1, 5: 3}.get(task_type)
    if point_id:
        rewards.extend(claim_available_task_points(user, point_id))
    return {'result': 0, 'reward_list': rewards}


def claim_task_points(user: dict, request: dict) -> dict:
    """领取日、周或新手活跃度节点，防止重复领取。"""
    point_id = request.get('activity_pt_id') or 1
    cfg = read_client_data(f"require('ActivityPtCfg')[{int(point_id)}] or {{}}")
    target = request['need_active_point']
    point = user.setdefault('task_points', {}).setdefault(str(point_id), {'point': 0, 'claimed': []})
    if not cfg or target not in cfg['target'] or point['point'] < target or target in point['claimed']:
        raise ValueError('活跃度未达到或奖励已领取')
    rewards = [{'id': item, 'num': amount} for item, amount in cfg['reward'][cfg['target'].index(target)]]
    grant_rewards(user, rewards)
    point['claimed'].append(target)
    return {'result': 0, 'reward_list': rewards}
