"""战域拟合的活动目标映射、首次通关奖励资格与进度恢复."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def artifact_battle_catalog() -> list[dict]:
    """保留客户端 GetDest 使用的子活动编号及对应真实地图."""
    return read_client_data('''(function() local result={};local c=require('ActivityArtifactLevelCfg')
        local parent=require('ActivityConst').SUMMER_ARTIFACT
        for _,id in ipairs(c.all) do local row=c[id]
            result[#result+1]={child=id,parent=parent,stage=row.stage_id}
        end
        return result end)()''')


def artifact_battle_stage_id(entry: int) -> int:
    """只接受活动表入口, 不把原始地图编号当成客户端目标."""
    return next((r['stage'] for r in artifact_battle_catalog() if r['child'] == entry), 0)


def _progress(user: dict, child: int) -> dict:
    """首次奖励依赖有效通关次数, 坏档必须拒绝而不是重新发奖."""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('战域拟合记录无效')
    saved = records.get(f'25:{child}', {})
    if (not isinstance(saved, dict) or type(saved.get('clear_times', 0)) is not int
            or not 0 <= saved.get('clear_times', 0) < 2**32):
        raise ValueError('战域拟合记录无效')
    return saved


def _opened(activities: list[dict]) -> set[int]:
    """主活动和子关卡均须处于本次有效开放窗口."""
    now = int(time.time())
    return {r['activity_id'] for r in activities if r.get('state', 1) == 1
            and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}


def prepare_artifact_battle(user: dict, common: dict) -> dict:
    """校验真实入口、父子活动及单次挑战, 不虚构按顺序通关前置."""
    row = next((r for r in artifact_battle_catalog() if r['child'] == common['dest']
                and r['parent'] == common.get('activity_id')), None)
    if row is None or common['type'] != 25:
        raise ValueError('战域拟合活动或关卡不匹配')
    opened = _opened(build_available_activities())
    if row['parent'] not in opened or row['child'] not in opened:
        raise ValueError('战域拟合活动未开放')
    if (common.get('battle_times') or 1) != 1:
        raise ValueError('战域拟合不支持多倍')
    _progress(user, row['child'])
    return row


def validate_artifact_battle(user: dict, battle: dict) -> None:
    """结算和重放之前核对入口所属地图和当前活动开放状态."""
    row = prepare_artifact_battle(user, battle['common'])
    if battle['config'].get('id') != row['stage']:
        raise ValueError('战域拟合战斗快照不匹配')


def artifact_battle_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按 60051 恢复已通关子活动, 不将地图编号误写为活动编号."""
    opened = _opened(activities)
    pages = {}
    for row in artifact_battle_catalog():
        if row['parent'] not in opened or row['child'] not in opened:
            continue
        page = pages.setdefault(row['parent'], dict(activity_id=row['parent'],
            already_clear_activity_id_list=[], sub_activity_id_list=[]))
        page['sub_activity_id_list'].append(row['child'])
        if _progress(user, row['child']).get('clear_times'):
            page['already_clear_activity_id_list'].append(row['child'])
    return [(60051, dict(artifact=page)) for page in pages.values()]
