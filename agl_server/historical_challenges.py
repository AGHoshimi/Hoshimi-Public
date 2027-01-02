"""历史快速特训与逆限模拟的真实入口、计分和积分领奖来源."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .resident_points import point_reward_history, point_reward_index


@lru_cache(maxsize=1)
def historical_challenge_catalog() -> list[dict]:
    """保留两类入口差异及三期逆限难度、权重和前置配置."""
    return read_client_data('''(function()
        local activities=require('ActivityCfg');local result={}
        for _,name in ipairs({'ActivityQuickTrainingCfg','ActivityLimitCalculationCfg'}) do
            local config=require(name)
            for _,id in ipairs(config.all) do
                local row=config[id]
                local parent=assert((activities.get_id_list_by_sub_activity_list[row.activity_id] or {})[1])
                local quick=name=='ActivityQuickTrainingCfg'
                result[#result+1]={kind=quick and 38 or 26,child=row.activity_id,parent=parent,
                    stage=row.stage_id,dest=quick and 0 or row.activity_id,
                    previous=row.pre_activity_id or 0,weight=row.reward_point or 0,
                    monsters=row.monster_id_list or setmetatable({},{json_array=true}),
                    supported=quick or parent==71281 or parent==131281 or parent==231281}
            end
        end
        return result
    end)()''')


@lru_cache(maxsize=1)
def historical_challenge_settings() -> dict:
    """读取已由客户端结算公式引用的时间参数与受伤分档."""
    return read_client_data('''(function() local c=require('GameSetting');return {
        quick_time=c.activity_quick_training_point_calculate_time.value[1],
        quick_bonus=c.quick_training_time_param.value[1],
        limit_time=c.limit_calculation_time_score_args.value,
        limit_hurt=c.limit_calculation_injured_score_args.value} end)()''')


def historical_challenge_stage_id(entry: int) -> int:
    """逆限以难度子活动为 dest, 不接受直接提交战斗配置编号."""
    return next((r['stage'] for r in historical_challenge_catalog()
                 if r['kind'] == 26 and r['dest'] == entry), 0)


def _progress(user: dict, row: dict) -> dict:
    """按真实关卡或难度入口隔离成绩, 拒绝坏档被视为空成绩."""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('历史挑战记录无效')
    target = row['stage'] if row['kind'] == 38 else row['dest']
    saved = records.get(f"{row['kind']}:{target}", {})
    if not isinstance(saved, dict):
        raise ValueError('历史挑战记录无效')
    for field in ('clear_times', 'max_point'):
        value = saved.get(field, 0)
        if type(value) is not int or not 0 <= value < 2**32:
            raise ValueError('历史挑战记录无效')
    if saved.get('activity_id', row['child']) != row['child']:
        raise ValueError('历史挑战记录无效')
    return saved


def _opened(activities: list[dict]) -> set[int]:
    """使用本次活动状态和半开时间窗口, 不缓存开放结果."""
    now = int(time.time())
    return {a['activity_id'] for a in activities if a.get('state', 1) == 1
            and a.get('start_time', 0) <= now < a.get('stop_time', now + 1)}


def prepare_historical_challenge(user: dict, common: dict) -> dict:
    """快速特训以活动选关且 dest 为零, 逆限以父活动和难度选关."""
    row = next((r for r in historical_challenge_catalog()
                if r['kind'] == common['type'] and r['dest'] == common['dest']
                and common.get('activity_id') == (r['child'] if r['kind'] == 38 else r['parent'])), None)
    if row is None or not row['supported']:
        raise ValueError('历史挑战活动或关卡不匹配')
    opened = _opened(build_available_activities())
    if row['child'] not in opened or row['parent'] not in opened:
        raise ValueError('历史挑战活动未开放')
    if (common.get('battle_times') or 1) != 1:
        raise ValueError('历史挑战不支持多倍')
    _progress(user, row)
    if row['previous']:
        previous = next(r for r in historical_challenge_catalog()
                        if r['kind'] == 26 and r['child'] == row['previous'] and r['parent'] == row['parent'])
        if not _progress(user, previous).get('clear_times'):
            raise ValueError('逆限前置难度未通关')
    return row


def validate_historical_challenge(user: dict, battle: dict) -> dict:
    """重放前也核对活动和真实地图, 避免错期或错图快照结算."""
    row = prepare_historical_challenge(user, battle['common'])
    if battle['config'].get('id') != row['stage']:
        raise ValueError('历史挑战战斗快照不匹配')
    return row


def historical_challenge_score(row: dict, report: dict) -> int | None:
    """按原生毫秒、记录编号和首位角色受伤量重现有证据的公式."""
    outcome, info = report.get('result'), report.get('info')
    if outcome not in (1, 2) or row['kind'] == 26 and outcome != 1:
        return None
    if not isinstance(info, dict) or type(info.get('2')) is not int or not 0 <= info['2'] <= 2147483647:
        raise ValueError('历史挑战战报用时无效')
    seconds = info['2'] // 1000
    settings = historical_challenge_settings()
    if row['kind'] == 38:
        ids, amounts = info.get('14', []), info.get('15', [])
        if (not isinstance(ids, list) or not isinstance(amounts, list) or len(ids) != len(amounts)
                or any(type(n) is not int or not 0 <= n <= 2147483647 for n in ids + amounts)
                or len(ids) != len(set(ids))):
            raise ValueError('快速特训击杀统计无效')
        records = dict(zip(ids, amounts))
        kills = sum(records.get(monster, 0) * weight for monster, weight in row['monsters'])
        horizon = settings['quick_time'] // 1000
        score = ((kills * horizon + (horizon - seconds) * settings['quick_bonus']) // horizon
                 if outcome == 1 else kills)
    else:
        characters = info.get('characters')
        if not isinstance(characters, list) or not characters or not isinstance(characters[0], dict):
            raise ValueError('逆限战报缺少主控角色统计')
        hurt = characters[0].get('5', 0)
        if type(hurt) is not int or not 0 <= hurt < 2**63:
            raise ValueError('逆限战报受伤量无效')
        slope, base, lower, upper = settings['limit_time']
        injury = next(points for threshold, points in settings['limit_hurt']
                      if min(hurt, settings['limit_hurt'][-1][0]) <= threshold)
        score = ((slope * max(lower, min(seconds, upper)) + base + injury) * row['weight']) // 100
    if not 0 <= score < 2**32:
        raise ValueError('历史挑战分数超出协议范围')
    return score


def complete_historical_challenge(user: dict, battle: dict, progress: dict) -> None:
    """保留本关最高分, 快速特训战败可记击杀分, 退出不刷新分数."""
    row = validate_historical_challenge(user, battle)
    score = historical_challenge_score(row, battle['reported'])
    if score is not None:
        progress['activity_id'] = row['child']
        progress['max_point'] = max(progress.get('max_point', 0), score)


def historical_challenge_points(user: dict, activity: int) -> int | None:
    """为通用积分领奖提供活动专属最高分, 与其他玩法的 system_key 隔离."""
    rows = [r for r in historical_challenge_catalog()
            if activity == (r['child'] if r['kind'] == 38 else r['parent'])]
    if not rows:
        return None
    opened = _opened(build_available_activities())
    rows = [r for r in rows if r['supported'] and r['child'] in opened and r['parent'] in opened]
    if not rows:
        raise ValueError('历史挑战积分活动未开放')
    return max((_progress(user, r).get('max_point', 0) for r in rows), default=0)


def historical_challenge_pushes(user: dict, activities: list[dict], kind: int = 0) -> list[tuple]:
    """按客户端 64001/60053 恢复活动分数、难度通关与已领奖编号."""
    opened = _opened(activities)
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    index = point_reward_index()
    pages = {}
    for row in historical_challenge_catalog():
        if (not row['supported'] or kind not in (0, row['kind'])
                or row['child'] not in opened or row['parent'] not in opened):
            continue
        activity = row['child'] if row['kind'] == 38 else row['parent']
        claimed = [i for i in history if index.get(i, {}).get('activity_id') == activity]
        saved = _progress(user, row)
        if row['kind'] == 38:
            pages[(38, activity)] = (64001, dict(activity_id=activity,
                point=saved.get('max_point', 0), got_reward_id_list=claimed))
        else:
            _, page = pages.setdefault((26, activity), (60053, dict(calculation=dict(
                activity_id=activity, high_score=0, got_reward_list=claimed, clear_list=[]))))
            page['calculation']['high_score'] = max(page['calculation']['high_score'], saved.get('max_point', 0))
            if saved.get('clear_times'):
                page['calculation']['clear_list'].append(row['child'])
    return list(pages.values())


def historical_challenge_claim_pushes(user: dict, ids: list[int]) -> list[tuple]:
    """领奖后只刷新本次涉及的挑战活动, 保持客户端已领奖列表即时一致."""
    index = point_reward_index()
    claimed = {index[i]['activity_id'] for i in ids if i in index}
    known = {r['child'] if r['kind'] == 38 else r['parent'] for r in historical_challenge_catalog()}
    if not claimed.intersection(known):
        return []
    return [(c, p) for c, p in historical_challenge_pushes(user, build_available_activities())
            if p.get('activity_id', p.get('calculation', {}).get('activity_id')) in claimed]
