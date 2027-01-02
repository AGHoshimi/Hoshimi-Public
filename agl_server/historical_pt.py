"""历史 PT 的活动入口映射、消耗、通关记录和二代页面恢复."""

from copy import deepcopy
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data


PT_STAGE_TYPES = (30, 49, 50, 51)


@lru_cache(maxsize=1)
def historical_pt_catalog() -> dict:
    """按活动模板区分两代关卡, 保留客户端发送的入口编号."""
    rows = read_client_data('''(function()
        local activities=require('ActivityCfg')
        local result={}
        for _,name in ipairs({'ActivityPtRepeatCfg','ActivityPt2Cfg'}) do
            local config=require(name)
            for _,id in ipairs(config.all) do
                local row=config[id]
                local activity=activities[row.activity_id]
                local kind=({[145]=30,[196]=49,[197]=50,[198]=51})[activity.activity_template]
                assert(kind, 'PT activity template missing')
                local cost=row.cost and row.cost[1] or {}
                table.insert(result,{id=id,activity=row.activity_id,kind=kind,stage=row.stage_id,
                    previous=row.pre_stage or 0,difficulty=row.difficulty_id or 0,time=row.time or 0,
                    cost_id=cost[1] or 4,cost_amount=cost[2] or 0})
            end
        end
        return result
    end)()''')
    return {row['id']: row for row in rows}


def historical_pt_stage_id(kind: int, entry: int) -> int:
    """仅将同一模式的活动入口映射到实际战斗配置."""
    row = historical_pt_catalog().get(entry)
    return row['stage'] if row and row['kind'] == kind else 0


@lru_cache(maxsize=1)
def historical_pt_hard_score_settings() -> dict:
    """读取 EX 关卡的最高分和每秒时间扣分, 不改动客户端配置."""
    values = read_client_data("require('GameSetting').activity_pt_ex_point_cal.value")
    if (not isinstance(values, list) or len(values) != 2
            or any(type(value) is not int or value < 0 or value >= 2**32 for value in values)):
        raise ValueError('PT EX 评分配置无效')
    return {'maximum': values[0], 'deduction': values[1]}


def historical_pt_hard_score(info: dict) -> int:
    """按客户端 EX 规则以整秒通关时间递减积分, 耗时过长时归零."""
    elapsed = info.get('2') if isinstance(info, dict) else None
    if type(elapsed) is not int or not 0 <= elapsed <= 2**31 - 1:
        raise ValueError('PT EX 通关时间无效')
    settings = historical_pt_hard_score_settings()
    score = max(0, settings['maximum'] - elapsed // 1000 * settings['deduction'])
    if score >= 2**32:
        raise ValueError('PT EX 分数超出协议范围')
    return score


def _pt_progress(user: dict, row: dict) -> dict:
    """只读取当前入口的通关和最佳用时, 不将其他活动的进度合并."""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('PT 通关记录无效')
    progress = records.get(f"{row['kind']}:{row['id']}", {})
    if (not isinstance(progress, dict) or type(progress.get('clear_times', 0)) is not int
            or not 0 <= progress.get('clear_times', 0) < 2**32
            or type(progress.get('best_time', 0)) is not int
            or not 0 <= progress.get('best_time', 0) < 2**32
            or progress.get('activity_id', row['activity']) != row['activity']):
        raise ValueError('PT 通关记录无效')
    if row['kind'] == 51:
        value = progress.get('score', 0)
        if type(value) is not int or not 0 <= value < 2**32:
            raise ValueError('PT EX 分数记录无效')
    return progress


def _historical_pt_hard_unlocked(user: dict, row: dict) -> bool:
    """按客户端 IsLockEx 规则核对挑战关通关及最佳用时."""
    parent = next((candidate for candidate in historical_pt_catalog().values()
                   if candidate['kind'] == 50 and candidate['id'] == row['previous']), None)
    if parent is None:
        return False
    now = int(time.time())
    parent_open = any(activity['activity_id'] == parent['activity']
                      and activity.get('template') == 197
                      and activity.get('state', 1) == 1
                      and activity.get('start_time', 0) <= now < activity.get('stop_time', now + 1)
                      for activity in build_available_activities())
    if not parent_open:
        return False
    progress = _pt_progress(user, parent)
    return progress.get('clear_times', 0) > 0 and parent.get('time', 0) >= progress.get('best_time', 0)


def prepare_historical_pt(user: dict, common: dict) -> dict:
    """校验模式、活动窗口及首次通关前的战斗倍率."""
    row = historical_pt_catalog().get(common['dest'])
    kind = common['type']
    if (not row or kind not in PT_STAGE_TYPES or row['kind'] != kind
            or common.get('activity_id') != row['activity']):
        raise ValueError('PT 活动或关卡模式不匹配')
    now = int(time.time())
    activity = next((a for a in build_available_activities() if a['activity_id'] == row['activity']
                     and a.get('template') == {30: 145, 49: 196, 50: 197, 51: 198}[kind]
                     and a.get('state', 1) == 1
                     and a.get('start_time', 0) <= now < a.get('stop_time', now + 1)), None)
    if activity is None:
        raise ValueError('PT 活动未开放')
    if kind == 51 and not _historical_pt_hard_unlocked(user, row):
        raise ValueError('PT EX 关卡尚未解锁')
    progress = _pt_progress(user, row)
    times = common.get('battle_times') or 1
    if times < 1 or times > 1 and not progress.get('clear_times'):
        raise ValueError('PT 关卡首次通关前不能多倍挑战')
    return row


def historical_pt_config(user: dict, common: dict, config: dict) -> dict:
    """二代以活动表中的物品费用覆盖战斗表, 旧版沿用战斗表体力."""
    row = prepare_historical_pt(user, common)
    if config.get('id') != row['stage']:
        raise ValueError('PT 战斗配置与入口不匹配')
    result = deepcopy(config)
    if common['type'] != 30:
        result['cost'] = [row['cost_id'], row['cost_amount']]
    return result


def validate_historical_pt(user: dict, battle: dict) -> None:
    """结算和重放前重新核对开放状态及开战时的真实关卡."""
    row = prepare_historical_pt(user, battle['common'])
    if battle['config'].get('id') != row['stage']:
        raise ValueError('PT 战斗快照不匹配')


def complete_historical_pt_hard(user: dict, battle: dict, progress: dict) -> int:
    """胜利时保留 EX 最高分, 返回本场分数供 64111 立即显示."""
    row = prepare_historical_pt(user, battle['common'])
    if row['kind'] != 51:
        raise ValueError('PT EX 关卡模式不匹配')
    report = battle.get('reported')
    if not isinstance(report, dict):
        raise ValueError('PT EX 通关战报无效')
    score = historical_pt_hard_score(report.get('info'))
    progress['score'] = max(progress.get('score', 0), score)
    return score


def historical_pt_replay_hard_score(user: dict, battle: dict) -> int:
    """结算重放返回有效缓存, 缺失或无效时从原胜利战报恢复."""
    row = prepare_historical_pt(user, battle['common'])
    if row['kind'] != 51:
        raise ValueError('PT EX 关卡模式不匹配')
    cached = battle.get('hard_score')
    if type(cached) is int and 0 <= cached < 2**32:
        return cached
    report = battle.get('reported')
    if not isinstance(report, dict) or report.get('result') != 1:
        raise ValueError('PT EX 旧结算缺少胜利战报')
    return historical_pt_hard_score(report.get('info'))


def historical_pt_pushes(user: dict, activities: list[dict], kind: int = 0) -> list[tuple]:
    """按两代活动分别恢复真实通关次数与最佳用时, 未通关不占位."""
    now = int(time.time())
    active = {a['activity_id'] for a in activities if a.get('state', 1) == 1
              and a.get('start_time', 0) <= now < a.get('stop_time', now + 1)}
    pages = {}
    for row in historical_pt_catalog().values():
        if row['kind'] not in PT_STAGE_TYPES or kind not in (0, row['kind']) or row['activity'] not in active:
            continue
        entries = pages.setdefault((row['kind'], row['activity']), [])
        progress = _pt_progress(user, row)
        if progress.get('clear_times'):
            entry = dict(id=row['id'], clear_time=progress['clear_times'])
            if row['kind'] == 50:
                entry['use_time'] = progress.get('best_time', 0)
            elif row['kind'] == 51:
                entry['score'] = progress.get('score', 0)
            entries.append(entry)
    return [({30: 61009, 49: 64105, 50: 64107, 51: 64109}[mode],
             dict(activity_id=activity, pt_challenge_info=entries))
            for (mode, activity), entries in pages.items()]
