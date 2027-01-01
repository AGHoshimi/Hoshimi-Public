"""春节盖章沿用普通任务的进度和领取标记。"""

import time

from .activity_data import build_available_activities


STAMP_ACTIVITY = 313611
MARBLE_STAMP = 31002007
_CHAPTERS = {
    31002001: 3136201, 31002002: 3136201, 31002003: 3136201, 31002004: 3136201, 31002005: 3136201,
    31002006: 3136202, MARBLE_STAMP: 3136202, 31002008: 3136202,
}


def _open(activities: list[dict], chapter: int = 0) -> bool:
    """主活动下发入口，确认及领奖还要验证任务所属章节。"""
    now = int(time.time())
    parent_open, chapter_open = False, chapter == 0
    for row in activities:
        if row.get('state', 1) != 1 or not row.get('start_time', 0) <= now < row.get('stop_time', now + 1):
            continue
        if row['activity_id'] == STAMP_ACTIVITY and row['template'] == 361:
            parent_open = True
        if row['activity_id'] == chapter and row['template'] == 362:
            chapter_open = True
    return parent_open and chapter_open


def spring_stamp_pushes(activities: list[dict]) -> list[tuple]:
    """登录只通知盖章活动号，页面从常规任务列表读取印章。"""
    return [(84303, {'activity_id': STAMP_ACTIVITY})] if _open(activities) else []


def stamp_task_open(task_id: int) -> bool:
    """仅允许本期八项任务在对应章节开放时申领奖励或确认。"""
    chapter = _CHAPTERS.get(task_id)
    return bool(chapter and _open(build_available_activities(), chapter))


def _count(value: int) -> int:
    """旧档计数只接受协议范围内的非负整数."""
    return value if type(value) is int and 0 <= value <= 0xffffffff else 0


def spring_progress(user: dict, condition: int, target: int = 0) -> int:
    """箱庭和盖章共用本期实绩, 同一玩法的多档任务只取最高记录."""
    tasks = user.get('tasks', {})
    if condition == 310002:
        quest = user.get('resident_world', {}).get('quests', {}).get(str(target), {})
        return int(quest.get('status') == 9)
    if condition == 310103:
        from .auto_cook import completed_dishes
        return completed_dishes(user)
    if condition == 18002:
        # 泰府新秀的七档累计任务和同期开服任务均记录答对题数.
        ids = (31002003, 150350, *range(31004001, 31004008))
        return max(_count(tasks.get(str(key), {}).get('progress')) for key in ids)
    if condition in (54037, 54038):
        from .blood_card_duel import _cleared
        try:
            cleared = _cleared(user)
        except ValueError:
            cleared = []
        if condition == 54038:
            return int(target in cleared)
        if target == 313431:
            return max(len(cleared), _count(user.get('blood_card_wins')),
                       _count(tasks.get('31002004', {}).get('progress')))
    if condition == 170003 and target == 313531 and user.get('eat_snake'):
        from .stage_minigames import _snake_page
        try:
            return sum(row['target'] for row in _snake_page(user)['stage_list'])
        except ValueError:
            return 0
    if condition == 51202 and target == 4005:
        score = user.get('marble', {}).get('312791', {}).get('scores', {}).get(str(target))
        return int(type(score) is int and 0 <= score <= 0xffffffff)
    return 0


def update_stamp_tasks(user: dict, activities: list) -> bool:
    """从本期已保存的玩法进度补齐开放章节, 音游评价沿用常驻任务的曲目和难度校验."""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task
    chapters = {chapter for chapter in set(_CHAPTERS.values()) if _open(activities, chapter)}
    if not chapters:
        return False
    changed = False
    for cfg in client_catalog()['tasks']:
        if cfg['activity_id'] != STAMP_ACTIVITY or _CHAPTERS.get(cfg['id']) not in chapters:
            continue
        params = cfg['additional_parameter']
        value = spring_progress(user, cfg['condition'], params[0] if params else 0)
        if value:
            entry = user.get('tasks', {}).get(str(cfg['id']), {})
            expires = entry.get('expired_timestamp', 0)
            if not expires or expires > time.time():
                changed |= advance_activity_task(user.setdefault('tasks', {}), cfg['id'], min(value, cfg['need']))
    return changed


def confirm_spring_stamp(user: dict, task_id: int) -> dict:
    """只读确认普通任务已领取，重复确认不再写档或发放奖励。"""
    if not stamp_task_open(task_id):
        raise ValueError('春节盖章任务未开放')
    entry = user.get('tasks', {}).get(str(task_id), {})
    if entry.get('complete_flag') != 1:
        raise ValueError('春节盖章任务未领奖')
    return {'result': 0}
