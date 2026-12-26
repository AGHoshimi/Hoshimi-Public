"""嬉闹团雪单人设备和各关卡独立的积分奖励进度."""

import time

from .activity_battle import activity_battle_period, single_trial_hero, single_trial_record
from .activity_data import build_available_activities
from .resident_catalog import resident_config, resident_rows
from .resident_points import activity_point_claims, point_reward_history

_MAIN, _SOLO = 222581, 222591
SNOWBALL_STAGES = {222611: 261, 222612: 261, 222621: 262, 222622: 262, 222631: 263, 222632: 263}


def _open(activities: list) -> dict[int, tuple[int, int, int]] | None:
    """校验主入口与单人入口的开放窗口, 按已开放的单人关卡记录三层期次."""
    now = int(time.time())
    rows = {row['activity_id']: row for row in activities
            if (row['activity_id'] in (_MAIN, _SOLO) or row['activity_id'] in SNOWBALL_STAGES)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent, solo = rows.get(_MAIN, {}), rows.get(_SOLO, {})
    if (parent.get('template') != 258 or _SOLO not in parent.get('sub_activity_id_list', ())
            or solo.get('template') != 259):
        return None
    period = activity_battle_period(parent), activity_battle_period(solo)
    return {key: (*period, activity_battle_period(rows[key])) for key, template in SNOWBALL_STAGES.items()
            if key in solo.get('sub_activity_id_list', ())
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


def _scores(user: dict, opened: dict | None) -> dict:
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


def prepare_snowball_battle(user: dict, common: dict) -> dict:
    """类型 63 以真实关卡为目标, 按单人子活动锁定模式、试用队长和三层期次."""
    activity = common.get('activity_id', 0)
    opened = _open(build_available_activities())
    if not opened or activity not in _scores(user, opened) or not _equipment(user):
        raise ValueError('单人团雪未开放或存档无效')
    game = resident_config('PushSnowBallCfg', activity, 'activityId')
    if game['stageId'] != common['dest'] or game['mode'] != SNOWBALL_STAGES[activity] - 260:
        raise ValueError('团雪关卡或单人模式不符')
    hero = single_trial_hero(user, common, game['hero_list'])
    main, solo, start = opened[activity]
    return dict(activity=activity, stage=game['stageId'], hero=hero, main_start=main, solo_start=solo, start=start)


def settle_snowball_battle(user: dict, battle: dict, won: bool, info: dict) -> list[tuple]:
    """胜利按团雪统计 66 记录单关最高分, 本场用时取原生毫秒数, 不用周任务统计推断解锁."""
    snapshot = prepare_snowball_battle(user, battle['common'])
    if snapshot != battle.get('push_snowball') or battle['config']['id'] != snapshot['stage']:
        raise ValueError('团雪关卡或出战状态已变化')
    if not won:
        return []
    seconds, score = single_trial_record(info, snapshot['hero'], 66)
    key = str(snapshot['activity'])
    scores = user.setdefault('push_snowball', {}).setdefault('scores', {})
    scores[key] = max(scores.get(key, 0), score)
    return [(78005, dict(activity_id=snapshot['activity'], score=score, use_seconds=seconds))]


def push_snowball_request(user: dict, command: int, request: dict) -> tuple:
    """新旧团雪协议都只接受当前单人入口和已解锁的设备, 零表示卸下."""
    if command not in (77202, 78002) or request.get('activity_id') != _SOLO or _open(build_available_activities()) is None:
        raise ValueError('单人团雪未开放')
    devices = _equipment(user)
    equip = request['equip']
    if not devices or equip and equip not in devices[1]:
        raise ValueError('团雪设备未解锁或存档无效')
    user.setdefault('push_snowball', {})['equip'] = equip
    return dict(result=0), []
