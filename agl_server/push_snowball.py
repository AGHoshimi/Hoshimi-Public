"""嬉闹团雪单人设备和各关卡独立的积分奖励进度."""

import time

from .activity_data import build_available_activities
from .resident_catalog import resident_rows
from .resident_points import activity_point_claims, point_reward_history

_MAIN, _SOLO = 222581, 222591
SNOWBALL_STAGES = {222611: 261, 222612: 261, 222621: 262, 222622: 262, 222631: 263, 222632: 263}


def _open(activities: list) -> set | None:
    """校验主入口与单人入口的开放窗口, 仅返回已开放且归属正确的单人关卡."""
    now = int(time.time())
    rows = {row['activity_id']: row for row in activities
            if (row['activity_id'] in (_MAIN, _SOLO) or row['activity_id'] in SNOWBALL_STAGES)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent, solo = rows.get(_MAIN, {}), rows.get(_SOLO, {})
    if (parent.get('template') != 258 or _SOLO not in parent.get('sub_activity_id_list', ())
            or solo.get('template') != 259):
        return None
    return {key for key, template in SNOWBALL_STAGES.items() if key in solo.get('sub_activity_id_list', ())
            and rows.get(key, {}).get('template') == template}


def _equipment(user: dict) -> tuple | None:
    """只恢复已保存的解锁列表, 不从积分猜测单局击杀与道具条件."""
    state = user.get('push_snowball', {})
    if not isinstance(state, dict):
        return None
    equipped, unlocked = state.get('equip', 0), state.get('unlock_equip', [])
    devices = {row['id'] for row in resident_rows('PushSnowBallDeviceCfg')}
    if (type(equipped) is not int or not isinstance(unlocked, list)
            or any(type(i) is not int or i not in devices for i in unlocked)
            or len(set(unlocked)) != len(unlocked) or equipped and equipped not in unlocked):
        return None
    return equipped, unlocked


def push_snowball_scores(user: dict, activities: list) -> dict:
    """为通用领奖入口限定本次有效的团雪关卡."""
    return _scores(user, _open(activities))


def _scores(user: dict, opened: set | None) -> dict:
    """按单人子活动读取可用于领奖的独立分数, 无记录按零分处理."""
    state = user.get('push_snowball', {})
    scores = state.get('scores', {}) if isinstance(state, dict) else None
    if not opened or not isinstance(scores, dict):
        return {}
    return {key: score for key in SNOWBALL_STAGES if key in opened
            and type(score := scores.get(str(key), 0)) is int and 0 <= score <= 0xffffffff}


def push_snowball_pushes(user: dict, activities: list) -> list:
    """主活动初始化使用父编号, 每个单人关卡只附带本关已领档位."""
    opened = _open(activities)
    if opened is None or not (devices := _equipment(user)):
        return []
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    points = [dict(activity_id=key, point=score, reward_list=activity_point_claims(history, key))
              for key, score in _scores(user, opened).items()]
    return [(78001, dict(activity_id=_MAIN, equip=devices[0], unlock_equip=devices[1], activity_point_list=points))]


def push_snowball_request(user: dict, command: int, request: dict) -> tuple:
    """客户端使用单人入口编号切换设备, 设备零表示卸下."""
    if command != 78002 or request.get('activity_id') != _SOLO or _open(build_available_activities()) is None:
        raise ValueError('单人团雪未开放')
    devices = _equipment(user)
    equip = request['equip']
    if not devices or equip and equip not in devices[1]:
        raise ValueError('团雪设备未解锁或存档无效')
    user.setdefault('push_snowball', {})['equip'] = equip
    return dict(result=0), []
