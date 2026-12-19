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


def confirm_spring_stamp(user: dict, task_id: int) -> dict:
    """只读确认普通任务已领取，重复确认不再写档或发放奖励。"""
    if not stamp_task_open(task_id):
        raise ValueError('春节盖章任务未开放')
    entry = user.get('tasks', {}).get(str(task_id), {})
    if entry.get('complete_flag') != 1:
        raise ValueError('春节盖章任务未领奖')
    return {'result': 0}
