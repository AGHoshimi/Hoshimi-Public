"""常驻积分档位、领取历史和分活动投影。"""

from functools import lru_cache

from .resident_catalog import resident_rows


@lru_cache(maxsize=1)
def point_reward_index() -> dict[int, dict]:
    """只索引静态档位。积分余额、活动排期和领取记录按请求读取。"""
    rows = resident_rows('ActivityPointRewardCfg')
    index = {row['id']: row for row in rows}
    if len(index) != len(rows):
        raise ValueError('积分奖励配置编号重复')
    return index


def point_reward_history(raw) -> tuple[list[int], bool]:
    """有效列表可直接追加。损坏时只返回可编码的编号，禁止用投影覆盖原档。"""
    if not isinstance(raw, list):
        return [], False
    valid = [i for i in raw if type(i) is int and 0 < i <= 0xffffffff]
    return (raw, True) if len(valid) == len(raw) else (valid, False)


def activity_point_claims(history: list[int], activity: int) -> list[int]:
    """按存档顺序筛选本活动的历史，下架编号只在总记录里保留。"""
    if not history:
        return []
    index = point_reward_index()
    return [i for i in history if i in index and index[i]['activity_id'] == activity]
