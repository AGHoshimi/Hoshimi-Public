"""弹趣乐礼的弹珠消耗、落点奖池和历史记录。"""

from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

PACHINKO = 4042901
_PITY_LIMIT = 3


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """把从三等奖到一等奖排列的挡板宽度转换为按奖级索引的权重。"""
    cfg = read_client_data("""(function()
        local prizes=require('PaChinKoSignCfg')
        local stages=require('PaChinKoStageCfg')
        local result={prizes={},layouts={}}
        for _,id in ipairs(prizes.get_id_list_by_activity_id[4042901]) do
            local row=prizes[id]
            result.ball=result.ball or row.ball_id
            assert(row.ball_id==result.ball and row.level>=1 and row.level<=3 and row.count>0)
            table.insert(result.prizes,{id=id,level=row.level,count=row.count,item=row.reward})
        end
        for _,id in ipairs(stages.get_id_list_by_activity_id[4042901]) do
            local row=stages[id]
            local mask=0
            local weights={}
            for level=1,3 do
                mask=mask+row.prize_left[4-level]*2^(level-1)
                weights[level]=row.prize_distribution[4-level]
            end
            table.insert(result.layouts,{mask=mask,weights=weights})
        end
        return result
    end)()""")
    cfg['prizes'] = {row['id']: row for row in cfg['prizes']}
    cfg['layouts'] = {row['mask']: row['weights'] for row in cfg['layouts']}
    return cfg


def _active(activities: list[dict]) -> bool:
    """仅在弹趣乐礼主活动开放时允许发射。"""
    now = int(time.time())
    return any(row['activity_id'] == PACHINKO and row['template'] == 429
               and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def _pool(user: dict) -> tuple[list, dict]:
    """逐次扣减历史中奖份数，拒绝超发或未知奖项的存档。"""
    history = user.get('pachinko', [])
    if not isinstance(history, list):
        raise ValueError('弹珠记录无效')
    remaining = {key: row['count'] for key, row in _catalog()['prizes'].items()}
    for key in history:
        if type(key) is not int or remaining.get(key, 0) < 1:
            raise ValueError('弹珠奖项记录无效')
        remaining[key] -= 1
    return history, remaining


def _pity_state(user: dict) -> dict:
    """恢复仅由跳过落球模式累计的连续未中一等奖计数."""
    state = user.get('pachinko_state', {})
    misses = state.get('misses', 0) if isinstance(state, dict) else None
    if type(misses) is not int or not 0 <= misses <= _PITY_LIMIT:
        raise ValueError('弹珠保底记录无效')
    return {'misses': misses}


def pachinko_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """保留每次发射顺序和重复奖项，供客户端恢复挡板与连续获奖记录。"""
    if not _active(activities):
        return []
    history, _ = _pool(user)
    return [(84321, {'activity_id': PACHINKO, 'reward_list': history})]


def _choose(weights: dict, rng=None) -> int:
    """按挡板宽度或档内剩余份数随机选择。"""
    total = sum(count for count in weights.values() if count > 0)
    if not total:
        raise ValueError('弹珠奖项已领完')
    rng = secrets.SystemRandom() if rng is None else rng
    position = rng.randrange(total)
    for key, count in weights.items():
        if count <= 0:
            continue
        if position < count:
            return key
        position -= count
    raise ValueError('弹珠奖项配置无效')


def _choose_skipped_level(remaining: dict, prizes: dict, cfg: dict, rng) -> int:
    """type=0 按剩余奖级掩码读取布局权重, 缺项或零权重时改为等权."""
    levels = sorted({prizes[key]['level'] for key, count in remaining.items() if count})
    mask = sum(1 << (level - 1) for level in levels)
    configured = cfg['layouts'].get(mask, [])
    weights = {level: configured[level - 1] for level in levels
               if level <= len(configured) and configured[level - 1] > 0}
    if not weights:
        weights = {level: 1 for level in levels}
    return _choose(weights, rng)


def pachinko_request(user: dict, command: int, request: dict, rng=None) -> tuple[dict, list]:
    """手动发射按落点发奖，跳过动画按剩余挡板宽度选择落点。"""
    requested_type = request['type']
    if request['activity_id'] != PACHINKO or requested_type not in range(4) or not _active(build_available_activities()):
        raise ValueError('弹珠活动或落点无效')
    cfg = _catalog()
    history, remaining = _pool(user)
    pity = _pity_state(user)
    rng = secrets.SystemRandom() if rng is None else rng
    prizes = cfg['prizes']
    if requested_type:
        level = requested_type
        if not any(count and prizes[key]['level'] == level for key, count in remaining.items()):
            raise ValueError('弹珠落点奖级已领完')
    else:
        first_available = any(count and prizes[key]['level'] == 1 for key, count in remaining.items())
        if not first_available:
            level = _choose_skipped_level(remaining, prizes, cfg, rng)
            pity['misses'] = 0
        elif pity['misses'] >= _PITY_LIMIT:
            level = 1
        else:
            level = _choose_skipped_level(remaining, prizes, cfg, rng)
    weights = {key: count for key, count in remaining.items()
               if count and prizes[key]['level'] == level}
    key = _choose(weights, rng)
    item, amount = prizes[key]['item']
    spend_items(user, [{'id': cfg['ball'], 'num': 1}])
    give_items(user, [{'id': item, 'num': amount}])
    user['pachinko'] = [*history, key]
    if requested_type == 0:
        first_remaining = any(count - (1 if current == key else 0) and prizes[current]['level'] == 1
                              for current, count in remaining.items())
        if level == 1 or not first_remaining:
            pity['misses'] = 0
        else:
            pity['misses'] = min(_PITY_LIMIT, pity['misses'] + 1)
        user['pachinko_state'] = pity
    return {'result': 0, 'id': key}, inventory_pushes(user)
