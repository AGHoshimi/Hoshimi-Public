"""嬉闹团雪单人设备和各关卡独立的积分奖励进度."""

import hashlib
import json
import time

from .activity_battle import (activity_battle_millis, activity_battle_period,
                              activity_battle_report, single_trial_hero)
from .activity_data import build_available_activities
from .resident_catalog import resident_config, resident_rows
from .resident_points import activity_point_claims, point_reward_history
from .task_progress import advance_activity_task

_MAIN, _SOLO = 222581, 222591
SNOWBALL_STAGES = {222611: 261, 222612: 261, 222621: 262, 222622: 262, 222631: 263, 222632: 263}
TASK_ACTIVITIES = (220041, 220042, 220043, 220044)
DEVICE_UNLOCK_RULES = {
    11102: (1, 1),
    11103: (3, 2),
    11104: (6, 3),
}
_TASK_CONDITIONS = (
    2233, 2202, 2203, 2211, 2212, 2213,
    2221, 2222, 2223, 2224, 2204, 2214,
)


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


def _progress(user: dict) -> dict:
    """恢复累计局数, 分数与 14/15 列表和值, 拒绝损坏的旧字段."""
    state = user.get('push_snowball', {})
    if not isinstance(state, dict):
        raise ValueError('团雪存档无效')
    progress = state.get('progress', {})
    if not isinstance(progress, dict):
        raise ValueError('团雪累计进度无效')
    result = {}
    for key in ('N', 'CS', 'BS', 'CA', 'CB'):
        value = progress.get(key, 0)
        if type(value) is not int or not 0 <= value <= 0xffffffff:
            raise ValueError('团雪累计进度无效')
        result[key] = value
    return result


def push_snowball_progress(user: dict) -> dict:
    """供状态查询和 GM 查看当前累计进度及已永久解锁设备."""
    progress = _progress(user)
    devices = _equipment(user)
    return {**progress, 'unlocked_devices': list(devices[1]) if devices else []}


def _task_rules() -> list[dict]:
    """读取细分站任务条件及其父任务关联, 不从其他活动推导."""
    rules = []
    for row in resident_rows('AssignmentCfg'):
        if row.get('activity_id') not in TASK_ACTIVITIES:
            continue
        condition = row.get('condition')
        if condition not in (*_TASK_CONDITIONS, 2234):
            continue
        rules.append({'id': row['id'], 'condition': condition, 'need': row['need'],
                      'children': list(row.get('additional_parameter') or [])})
    return rules


def _condition_met(condition: int, progress: dict) -> bool:
    """D29 本地映射: 设备与任务阈值只读取已持久化的有效团雪累计."""
    tests = {
        2233: progress['N'] >= 1,
        2202: progress['BS'] >= 100,
        2203: progress['CA'] >= 10,
        2211: progress['CB'] >= 10,
        2212: progress['N'] >= 3,
        2213: progress['BS'] >= 300,
        2221: progress['CA'] >= 30,
        2222: progress['CB'] >= 30,
        2223: progress['CS'] >= 500,
        2224: progress['BS'] >= 500,
        2204: progress['CA'] >= 50 and progress['CB'] >= 50,
        2214: progress['CS'] >= 1000,
    }
    return tests.get(condition, False)


def _advance_tasks(user: dict, progress: dict) -> bool:
    """单调推进单人团雪任务, 父任务只在对应三个子条件全部达成后完成."""
    rules = _task_rules()
    tasks = user.setdefault('tasks', {})
    changed = False
    for rule in rules:
        if rule['condition'] in _TASK_CONDITIONS and _condition_met(rule['condition'], progress):
            changed |= advance_activity_task(tasks, rule['id'], rule['need'])
    for rule in rules:
        if rule['condition'] != 2234:
            continue
        done = sum(1 for key in rule['children']
                   if isinstance(tasks.get(str(key)), dict)
                   and tasks[str(key)].get('progress', 0) >= 1)
        changed |= advance_activity_task(tasks, rule['id'], min(rule['need'], done))
    return changed


def _report_key(battle: dict, snapshot: dict, info: dict) -> str:
    """优先使用服务端战斗号去重, 缺失时以规范化完整战报作为兜底键."""
    battle_id = battle.get('id')
    if type(battle_id) is int and battle_id > 0:
        return f'battle:{battle_id}'
    raw = json.dumps({'battle': battle_id, 'snapshot': snapshot, 'info': info},
                     ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return 'report:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _report_stats(info: dict, hero: int) -> tuple[int, int, int, int]:
    """按 D29 取 66 分数及 14/15 非负数和, 角色字段存在时必须与队长一致."""
    millis = activity_battle_millis(info)
    if info.get('characters'):
        activity_battle_report(info, [hero])
    keys, values = info.get('14'), info.get('15')
    if (not isinstance(keys, list) or not isinstance(values, list) or len(keys) != len(values)
            or any(type(value) is not int for value in keys + values)
            or any(value < 0 for value in keys) or len(set(keys)) != len(keys)):
        raise ValueError('团雪战报统计无效')
    records = dict(zip(keys, values))
    score = records.get(66)
    if type(score) is not int or score < 0:
        raise ValueError('团雪战报缺少有效分数')
    return millis // 1000, score, sum(value for value in keys if value >= 0), sum(value for value in values if value >= 0)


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
    """胜利战报按 66 计分并累计 14/15 列表, 设备与任务按本地阈值单调推进."""
    snapshot = prepare_snowball_battle(user, battle['common'])
    if snapshot != battle.get('push_snowball') or battle['config']['id'] != snapshot['stage']:
        raise ValueError('团雪关卡或出战状态已变化')
    if not won:
        return []
    seconds, score, gained_a, gained_b = _report_stats(info, snapshot['hero'])
    if gained_a > 0xffffffff or gained_b > 0xffffffff:
        raise ValueError('团雪统计累计超出协议范围')
    state = user.setdefault('push_snowball', {})
    devices = _equipment(user)
    if devices is None:
        raise ValueError('团雪设备存档无效')
    progress = _progress(user)
    report_key = _report_key(battle, snapshot, info)
    seen = state.setdefault('seen_reports', {})
    if not isinstance(seen, dict):
        raise ValueError('团雪战报去重记录无效')
    if report_key in seen:
        return []
    scores = state.setdefault('scores', {})
    if not isinstance(scores, dict):
        raise ValueError('团雪关卡成绩无效')
    next_progress = {
        'N': progress['N'] + 1,
        'CS': progress['CS'] + score,
        'BS': max(progress['BS'], score),
        'CA': progress['CA'] + gained_a,
        'CB': progress['CB'] + gained_b,
    }
    if any(value > 0xffffffff for value in next_progress.values()):
        raise ValueError('团雪累计进度超出协议范围')
    key = str(snapshot['activity'])
    scores[key] = max(scores.get(key, 0), score)
    state['progress'] = next_progress
    seen[report_key] = {'activity_id': snapshot['activity'], 'score': score}
    unlocked = list(devices[1])
    new_devices = []
    for condition, (threshold, device) in DEVICE_UNLOCK_RULES.items():
        if next_progress['N'] >= threshold and device not in unlocked:
            unlocked.append(device)
            new_devices.append(device)
    state['unlock_equip'] = unlocked
    pushes = [(78005, dict(activity_id=snapshot['activity'], score=score, use_seconds=seconds))]
    if new_devices:
        pushes.append((78009, dict(activity_id=_MAIN, unlock_equip_list=list(unlocked))))
    if _advance_tasks(user, next_progress):
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return pushes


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
