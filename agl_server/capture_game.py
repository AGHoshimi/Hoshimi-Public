"""泳装拍照按配置累计打卡，限时和总进度奖励共用积分领取记录。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .resident_points import activity_point_claims, point_reward_history, point_reward_index


COMMON = 283141
MODES = {1: 280422, 2: 280423}
FREE = {1: 2831515, 2: 2831516}
CAPTURE_REWARDS = (280422, 280423, COMMON)


@lru_cache(maxsize=1)
def _sections() -> list[dict]:
    """子关编号和所属景点不连续，以配置列表确定任务归属和开放顺序。"""
    return read_client_data("""(function()
        local sections=require('ActivitySwimSkinSectionCfg')
        local stages=require('ActivitySwimSkinSubSectionCfg')
        local result={}
        for _,id in ipairs(sections.all) do
            local row=sections[id]
            local section={id=id,mode=row.mode,stages={}}
            for _,stage in ipairs(row.sub_section_list) do
                section.stages[#section.stages+1]={id=stage,tasks=stages[stage].task_list}
            end
            result[#result+1]=section
        end
        return result
    end)()""")


def _opened(activities: list[dict]) -> set[int]:
    """按当前时间区分玩法、限时任务和各景点的模板。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities
            if row['template'] == (320 if row['activity_id'] in CAPTURE_REWARDS else 315)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _completed(saved: dict, section: dict) -> int:
    """仅统计该子关的全部任务均达成的打卡。"""
    stages = saved.get('stages', {})
    return sum(all(task in stages.get(str(stage['id']), ()) for task in stage['tasks'])
               for stage in section['stages'])


def capture_scores(user: dict) -> dict[int, int]:
    """单人、多人和总奖励按完成子关数结算，排除自由拍照。"""
    opened = _opened(build_available_activities())
    if COMMON not in opened:
        raise ValueError('拍照活动未开放')
    saved = user.get('capture_game', {})
    scores = dict.fromkeys(CAPTURE_REWARDS, 0)
    for section in _sections():
        count = _completed(saved, section)
        scores[MODES[section['mode']]] += count
        scores[COMMON] += count
    return {key: score for key, score in scores.items() if key in opened}


def capture_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """先恢复各景点拍照记录，再按单人、多人和总奖励分别恢复领取状态。"""
    opened = _opened(activities)
    if COMMON not in opened:
        return []
    saved = user.get('capture_game', {})
    stages = saved.get('stages', {})
    pushes = []
    for section in _sections():
        info = [{'stage_id': stage['id'], 'task_id': stages[str(stage['id'])]}
                for stage in section['stages'] if str(stage['id']) in stages]
        if info or section['id'] in opened:
            pushes.append((83201, {'activity_id': section['id'], 'stage_info': info}))
    for key in FREE.values():
        shots = saved.get('free', {}).get(str(key), [])
        if shots:
            pushes.append((83201, {'activity_id': key, 'stage_info': [{'stage_id': shots[-1], 'task_id': shots}]}))
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    for key in CAPTURE_REWARDS:
        if key in opened:
            pushes.append((83203, {'activity_id': key, 'admitted_reward_list': activity_point_claims(history, key)}))
    return pushes


def record_capture(user: dict, request: dict) -> bool:
    """校验单向上报并合并已达成任务，重复打卡不写盘。自由模式按拍摄次数恢复。"""
    activity, mode = request['activity_id'], request['capture_mode']
    stage_id, tasks = request['stage_info']['stage_id'], request['stage_info']['task_id']
    opened = _opened(build_available_activities())
    saved = user.get('capture_game', {})
    for section in _sections():
        kind = section['mode']
        if activity != (FREE[kind] if mode == 3 else section['id']):
            continue
        stage = next((row for row in section['stages'] if row['id'] == stage_id), None)
        if not stage:
            continue
        if COMMON not in opened or section['id'] not in opened or mode not in (kind, 3):
            raise ValueError('拍照活动或模式无效')
        if kind == 2 and MODES[kind] not in opened:
            raise ValueError('多人拍照未开放')
        for previous in _sections():
            if mode != 3 and previous == section:
                break
            if previous['mode'] == kind and _completed(saved, previous) != len(previous['stages']):
                raise ValueError('拍照前置景点未完成')
        if mode == 3:
            if tasks:
                raise ValueError('自由拍照不接受任务')
            user.setdefault('capture_game', {}).setdefault('free', {}).setdefault(str(activity), []).append(stage_id)
            return True
        if len(set(tasks)) != len(tasks) or not set(tasks).issubset(stage['tasks']):
            raise ValueError('拍照任务与子关不符')
        key = str(stage_id)
        before = saved.get('stages', {}).get(key, [])
        reached = [task for task in stage['tasks'] if task in before or task in tasks]
        if reached == before:
            return False
        user.setdefault('capture_game', {}).setdefault('stages', {})[key] = reached
        return True
    raise ValueError('拍照景点或子关无效')


def capture_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """限制拍照奖励范围，整批领取并在获得新标签时同步个人资料。"""
    from .resident_data import resident_state
    from .resident_minigames import claim_point_rewards
    from .profile_likes import profile_snapshot
    ids = request['point_reward_id_list']
    index = point_reward_index()
    if command != 83206 or any(index.get(key, {}).get('activity_id') not in CAPTURE_REWARDS for key in ids):
        raise ValueError('奖励不属于拍照活动')
    gains = claim_point_rewards(user, resident_state(user), ids, board_only=False)
    pushes = inventory_pushes(user)
    if any(index[key]['activity_id'] == COMMON for key in ids):
        pushes.append((32009, profile_snapshot(user)))
    return {'result': 0, 'reward_list': gains}, pushes
