"""GM 全局固定周期设置及账号到期重置，不使用查询时滑动的截止时间。"""

from copy import deepcopy
import time

from . import user_storage

PERIOD_NAMES = {'dream': '梦境再构', 'core': '迭代校验',
                'polyhedron': '多维变量', 'neural': '神经矩阵·并发序列', 'mythic': '黑区净化'}
DEFAULT_ANCHOR = 334800  # 1970-01-05 北京时间 05:00，周一业务日。
NEURAL_ACTIVITY_IDS = (4443301, 4443302, 4443303, 4443304)
NEURAL_ALL_IDS = tuple(activity for main in NEURAL_ACTIVITY_IDS
                       for activity in (main, main + 100, main + 200))
PERIOD_ACTIVITIES = {'polyhedron': (4407301, 4407302),
                     'neural': (111, *NEURAL_ALL_IDS)}


def period_settings(manager=None) -> dict:
    """旧配置的黑区沿用周一和周四 05:00 刷新, 其他玩法默认每周刷新."""
    manager = manager or user_storage.get_user_manager()
    saved = manager._load_json(user_storage.DATA_DIR / 'gm' / 'activity-periods.json', {})
    return {key: saved.get(key, {'hours': 0 if key == 'mythic' else 168, 'anchor': DEFAULT_ANCHOR})
            for key in PERIOD_NAMES}


def period_window(activity: str, settings=None, now=None) -> tuple[int, int]:
    """按黑区自然周排期或固定小时数计算起止时间, 查询和重启不会延后截止时间."""
    cfg = (settings or period_settings())[activity]
    now = int(time.time()) if now is None else now
    if activity == 'mythic' and cfg['hours'] == 0:
        from .mythic_advance import mythic_period_start, mythic_next_start
        return mythic_period_start(now), mythic_next_start(now)
    duration = cfg['hours'] * 3600
    start = cfg['anchor'] + max(0, (now - cfg['anchor']) // duration) * duration
    return start, start + duration


def mythic_period(settings=None, now=None) -> tuple[int, int]:
    """从同一配置计算黑区期次和截止时间, 调整间隔时接续当前词缀和终末路线."""
    from .mythic_advance import mythic_cycle
    settings = settings or period_settings()
    cfg = settings['mythic']
    start, end = period_window('mythic', settings, now)
    if cfg['hours'] == 0:
        cycle = mythic_cycle(start)
    else:
        cycle = (start - cfg['anchor']) // (cfg['hours'] * 3600)
    return cycle + cfg.get('cycle_offset', 0), end


def neural_period(settings=None, now=None) -> tuple[int, int]:
    """按神经矩阵周期在四期并发序列中轮换，当前期由周期起点决定。"""
    settings = settings or period_settings()
    start, _ = period_window('neural', settings, now)
    cfg = settings['neural']
    index = ((start - cfg['anchor']) // (cfg['hours'] * 3600)) % len(NEURAL_ACTIVITY_IDS)
    return NEURAL_ACTIVITY_IDS[index], start


def period_options(manager=None) -> dict:
    """返回 GM 编辑值及下一次刷新时刻，不包含账号或敏感配置。"""
    settings = period_settings(manager)
    return {key: {'name': name, **settings[key], 'next_refresh': period_window(key, settings)[1]}
            for key, name in PERIOD_NAMES.items()}


def save_period_settings(manager, values: dict) -> None:
    """完整校验后原子保存, 旧版四项请求保留当前黑区排期."""
    if not isinstance(values, dict) or (values.keys() | {'mythic'}) != PERIOD_NAMES.keys():
        raise ValueError('请提供完整的玩法刷新周期')
    for key, hours in values.items():
        minimum = 0 if key == 'mythic' else 1
        if type(hours) is not int or not minimum <= hours <= 8760:
            raise ValueError(f'{PERIOD_NAMES[key]}刷新周期须为 {minimum} 至 8760 的整数小时')
    with manager._lock:
        settings, now = period_settings(manager), int(time.time())
        for key, hours in values.items():
            if settings[key]['hours'] == hours:
                continue
            updated = {'hours': hours, 'anchor': now}
            if key == 'mythic':
                cycle, _ = mythic_period(settings, now)
                base, _ = mythic_period({'mythic': updated}, now)
                updated['cycle_offset'] = cycle - base
            settings[key] = updated
        path = user_storage.DATA_DIR / 'gm' / 'activity-periods.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        manager._save_json(path, settings)


def reset_period(user: dict, activity: str) -> None:
    """清除当期进度、榜单和领奖记录, 保留永久养成和库存."""
    if activity == 'mythic':
        from .mythic_advance import _clear_mythic_period_progress
        _clear_mythic_period_progress(user)
        return
    from .gm_activity_reset import _reset_core, _reset_polyhedron
    kinds = {'dream': (10, 100), 'core': (67,), 'polyhedron': (52,), 'neural': (93,)}[activity]
    records = user.get('battle_progress', {})
    for key in list(records):
        if key.split(':', 1)[0] in {str(kind) for kind in kinds}:
            del records[key]
    if activity == 'dream':
        user.pop('boss_star_rewards', None)
        user.pop('boss_advance_state', None)
        user.pop('boss_receive_points', None)
        user['boss_mode'] = 0
    elif activity == 'core':
        _reset_core(user)
        claims = user.get('core_verification_claimed')
        if claims:
            user['core_verification_claimed'] = {'0': claims.get('0', [])}
    elif activity == 'polyhedron':
        user.pop('polyhedron_rank', None)
        if user.get('polyhedron'):
            _reset_polyhedron(user)
            user['polyhedron']['decision']['apply_id_list'] = []
    else:
        user.pop('neural_matrix', None)
    battle = user.get('battle_session')
    if battle and battle['common']['type'] in kinds:
        battle['period_expired'] = True


def refresh_periods(user: dict, manager=None, now=None) -> bool:
    """黑区沿用已有期次判断跨期, 其他玩法以原截止时间判断, 离线跨多期只重置一次."""
    from .mythic_advance import mythic_period_state
    settings = period_settings(manager)
    now = int(time.time()) if now is None else now
    markers = user.setdefault('activity_periods', {})
    changed = False
    for key, cfg in settings.items():
        if key == 'mythic':
            cycle, end = mythic_period(settings, now)
            if user.get('mythic_cycle') != cycle:
                mythic_period_state(user, cycle=cycle)
                changed = True
        else:
            _, end = period_window(key, settings, now)
        marker = {'hours': cfg['hours'], 'anchor': cfg['anchor'], 'next': end}
        previous = markers.get(key)
        if previous == marker:
            continue
        if previous and key != 'mythic':
            same = previous['anchor'] == cfg['anchor'] and previous['hours'] == cfg['hours']
            expired = (same and previous['next'] <= now or not same and (
                previous['next'] <= cfg['anchor'] or now >= cfg['anchor'] + cfg['hours'] * 3600))
            if expired:
                reset_period(user, key)
        markers[key] = marker
        changed = True
    from .guild_mail import _settle_assists
    guild = user.get('local_guild')
    if isinstance(guild, dict):
        from .guild_members import _member_post
        from .activity_data import _guild_boss_windows
        if guild.get('post') == 4 and _member_post(guild, now) == 3:
            guild['post'] = 3
            changed = True
        active = next(row for row in _guild_boss_windows(now) if row['state'])
        if markers.get('guild_boss') != active['stop_time']:
            markers['guild_boss'] = active['stop_time']
            changed = True
    return _settle_assists(user, now) or changed


def append_safe_period_pushes(target: list[tuple], user: dict, label: str, build) -> None:
    """单个可选周期页面生成失败时回滚账号改动并跳过, 避免无关协议断线."""
    backup = deepcopy(user)
    try:
        target.extend(build())
    except (StopIteration, KeyError, ValueError, TypeError, IndexError) as error:
        user.clear()
        user.update(backup)
        print(f"[活动周期] 跳过增量推送 周期={label} 原因={error}")


def period_pushes(user: dict, previous: dict) -> list[tuple]:
    """仅下发标记改变的周期活动, 单个不兼容页面跳过并记录, 不阻断当前请求."""
    from .gm_activity_reset import activity_pushes
    current = user.get('activity_periods', {})
    before = previous.get('activity_periods', {})
    changed = [key for key in PERIOD_NAMES if current.get(key) != before.get(key)]
    pushes = []
    if before.get('guild_boss') and current.get('guild_boss') != before['guild_boss']:
        from .activity_data import _guild_boss_windows
        pushes.extend((11003, dict(activity=row)) for row in _guild_boss_windows(int(time.time())))
    if not changed:
        return pushes
    append_safe_period_pushes(pushes, user, '倒计时', lambda: period_activity_pushes(changed))
    for key in changed:
        append_safe_period_pushes(pushes, user, key, lambda key=key: activity_pushes(user, key))
    return pushes


def period_activity_pushes(activities) -> list[tuple]:
    """增量更新周期活动倒计时，避免全量 11001 清空客户端换装缓存。"""
    from .activity_data import build_available_activities
    ids = {aid for key in activities for aid in PERIOD_ACTIVITIES.get(key, ())}
    if not ids:
        return []
    return [(11003, {'activity': row}) for row in build_available_activities() if row['activity_id'] in ids]
