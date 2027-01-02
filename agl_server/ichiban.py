"""玄素相映的礼箱奖券、奖位与无放回抽取。"""

from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

ICHIBAN = 4042501
_LEVEL_WEIGHTS = {1: 2, 2: 8, 3: 20, 4: 70}
_PITY_COUNT = 19


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按客户端奖级和一基序号区分奖励内容相同的不同奖位。"""
    data = read_client_data("""(function()
        local cfg=require('IchiBanTeaserCfg')
        local result={prizes={}}
        for level,id in ipairs(cfg.get_id_list_by_activity_id[4042501]) do
            local row=cfg[id]
            result.ticket=result.ticket or row.lottery_id
            assert(level==row.level and result.ticket==row.lottery_id)
            for seq,item in ipairs(row.reward) do
                table.insert(result.prizes,{level=level,seq=seq,item=item})
            end
        end
        return result
    end)()""")
    data['prizes'] = {(row['level'], row['seq']): row['item'] for row in data['prizes']}
    return data


def _active(activities: list[dict]) -> bool:
    """核对礼箱模板和有效排期。"""
    now = int(time.time())
    return any(row['activity_id'] == ICHIBAN and row['template'] == 425 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _pool(user: dict) -> tuple[list, dict]:
    """恢复奖位顺序并排除已抽位置，损坏记录不重建奖池。"""
    history = user.get('ichiban', [])
    remaining = _catalog()['prizes'].copy()
    if not isinstance(history, list):
        raise ValueError('礼箱记录无效')
    for row in history:
        if not isinstance(row, dict) or type(row.get('level')) is not int or type(row.get('seq')) is not int:
            raise ValueError('礼箱奖位无效')
        if remaining.pop((row['level'], row['seq']), None) is None:
            raise ValueError('礼箱奖位未知或重复')
    return history, remaining


def _pity_state(user: dict) -> dict:
    """恢复连续未中一等奖的计数, 旧存档缺少该字段时按零处理."""
    state = user.get('ichiban_state', {})
    misses = state.get('misses', 0) if isinstance(state, dict) else None
    if type(misses) is not int or not 0 <= misses <= _PITY_COUNT:
        raise ValueError('礼箱保底记录无效')
    return {'misses': misses}


def _choose_level(remaining: dict, misses: int, rng) -> int:
    """按 2:8:20:70 选奖级, 连续 19 次未中一等奖后强制一等奖."""
    counts = {}
    for level, _ in remaining:
        counts[level] = counts.get(level, 0) + 1
    if not counts:
        raise ValueError('奖池已空')
    if counts.get(1) and misses >= _PITY_COUNT:
        return 1
    weights = {level: _LEVEL_WEIGHTS[level] for level in counts if level in _LEVEL_WEIGHTS}
    if not weights:
        raise ValueError('礼箱奖级配置无效')
    roll = rng.randrange(sum(weights.values()))
    for level in sorted(weights):
        if roll < weights[level]:
            return level
        roll -= weights[level]
    raise ValueError('礼箱权重无效')


def _choose_prize(remaining: dict, misses: int, rng) -> tuple[int, int]:
    """先选奖级, 再在剩余奖位中无放回等概率选择具体序号."""
    level = _choose_level(remaining, misses, rng)
    positions = sorted(seq for current, seq in remaining if current == level)
    return level, positions[rng.randrange(len(positions))]


def ichiban_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按抽取顺序恢复各奖级的实际序号。"""
    if not _active(activities):
        return []
    history, _ = _pool(user)
    return [(89511, {'activity_id': ICHIBAN, 'seq_list': history})]


def ichiban_request(user: dict, command: int, request: dict, rng=None) -> tuple[dict, list]:
    """单抽或按券数抽完可用奖位，逐张返回坐标与奖励，库存统一入账。"""
    if request['activity_id'] != ICHIBAN or request['count'] not in (0, 1) or not _active(build_available_activities()):
        raise ValueError('礼箱活动或抽取方式无效')
    history, remaining = _pool(user)
    pity = _pity_state(user)
    rng = secrets.SystemRandom() if rng is None else rng
    ticket = _catalog()['ticket']
    amount = user.get('materials', {}).get(str(ticket), 0)
    if not remaining or type(amount) is not int or amount <= 0:
        raise ValueError('奖券不足或奖池已空')
    count = request['count'] or min(amount, len(remaining))
    result, items = [], []
    for _ in range(count):
        level, seq = _choose_prize(remaining, pity['misses'], rng)
        key, num = remaining[level, seq]
        entry = {'level': level, 'seq': seq}
        item = {'id': key, 'num': num}
        result.append({'seq': entry, 'reward': [item]})
        items.append(item)
        remaining.pop((level, seq))
        history.append(entry)
        if level == 1 or not any(current == 1 for current, _ in remaining):
            pity['misses'] = 0
        else:
            pity['misses'] = min(_PITY_COUNT, pity['misses'] + 1)
    spend_items(user, [{'id': ticket, 'num': count}])
    give_items(user, items)
    user['ichiban'] = history
    user['ichiban_state'] = pity
    return {'result': 0, 'reward_list': result}, inventory_pushes(user)
