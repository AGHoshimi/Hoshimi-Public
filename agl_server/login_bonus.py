"""梵天登录彩蛋的播放阶段与两次选择。"""

import time

from .activity_data import build_available_activities


ACTIVITY = 293391


def _opened(activities: list[dict]) -> bool:
    """只在梵天彩蛋自身的开放窗口内处理进度。"""
    now = int(time.time())
    return any(row['activity_id'] == ACTIVITY and row['template'] == 339
               and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def login_bonus_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """客户端按已进入的阶段列表判断是否播放登录彩蛋。"""
    if not _opened(activities):
        return []
    stage = user.get('login_bonus', {}).get('stage', 0)
    return [(79111, {'activity_id': ACTIVITY, 'stage_list': list(range(1, min(stage, 3) + 1))})]


def login_bonus_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按影片顺序记录进入和选择，超时选择零与尚未选择分别保存。"""
    if request['activity_id'] != ACTIVITY or not _opened(build_available_activities()):
        raise ValueError('梵天彩蛋未开放')
    state = user.setdefault('login_bonus', {})
    current = state.get('stage', 0)
    stage = request['stage']
    choices = state.setdefault('choices', {})
    if command == 79112:
        if not 1 <= stage <= 3 or stage > current + 1:
            raise ValueError('梵天彩蛋阶段无效')
        if stage > current and current and str(current) not in choices:
            raise ValueError('梵天彩蛋上一阶段尚未选择')
        state['stage'] = max(stage, current)
    elif command == 79114:
        behavior = request['behavior']
        if stage not in (1, 2) or stage > current or not 0 <= behavior <= 3 - stage:
            raise ValueError('梵天彩蛋选择无效')
        if choices.setdefault(str(stage), behavior) != behavior:
            raise ValueError('梵天彩蛋选择冲突')
    else:
        raise ValueError('梵天彩蛋指令无效')
    return {'result': 0}, []
