"""秋夕博礼的六骰判级、分期奖池与连续补偿保底。"""

from array import array
from collections import Counter
from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """同奖级保留每个实际奖位，包括重复物品。"""
    data = read_client_data("""(function()
        local cfg=require('MoonBoCfg')
        local settings=require('GameSetting')
        local data={points=settings.activity_mooncake_gambling_num_get.value,
            pity=settings.activity_mooncake_gambling_lucky_num.value[1],
            miss=settings.activity_mooncake_gambling_get_nothing.value,
            empty=settings.activity_mooncake_gambling_all_received.value,rows={}}
        for _,id in ipairs(cfg.all) do table.insert(data.rows,cfg[id]) end
        return data
    end)()""")
    pools = {}
    for row in data.pop('rows'):
        pools.setdefault(row['activity_id'], {})[row['reward_level']] = row['reward']
    data['pools'] = pools
    return data


def _level(dice: list[int]) -> int:
    """按客户端规则图从状元到秀才匹配，重叠组合取最高档。"""
    counts = Counter(dice)
    fours = counts[4]
    most = max(counts.values())
    if most >= 5 or fours >= 4:
        return 6
    if len(counts) == 6:
        return 5
    if fours == 3:
        return 4
    if most == 4:
        return 3
    return fours


def _dice(code: int) -> list[int]:
    """把等概率的六进制序号还原为六粒骰子。"""
    result = []
    for _ in range(6):
        code, face = divmod(code, 6)
        result.append(face + 1)
    return result


@lru_cache(maxsize=1)
def _outcomes() -> dict:
    """首次保底时按奖级索引可能的骰面序号，避免稀有奖级反复重掷。"""
    rows = {level: array('H') for level in range(1, 7)}
    for code in range(6**6):
        level = _level(_dice(code))
        if level:
            rows[level].append(code)
    return rows


def _roll(eligible: list[int], guaranteed: bool, rng=None) -> tuple[list[int], int]:
    """正常掷六骰，保底时仅从仍有奖品的骰面组合中均匀选择。"""
    rng = secrets.SystemRandom() if rng is None else rng
    if guaranteed and eligible:
        rows = _outcomes()
        index = rng.randrange(sum(len(rows[level]) for level in eligible))
        for level in eligible:
            if index < len(rows[level]):
                return _dice(rows[level][index]), level
            index -= len(rows[level])
    dice = _dice(rng.randrange(6**6))
    return dice, _level(dice)


def _active(activities: list[dict], now: int) -> list[int]:
    """仅接收模板和时间窗匹配的原版与复刻。"""
    return [row['activity_id'] for row in activities if row['template'] == 136 and row['state'] == 1
            and row['activity_id'] in _catalog()['pools']
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)]


def _restore(user: dict, activity: int, now: int) -> tuple[dict, dict]:
    """换日清零次数，独立保留每期的保底进度与已领位置。"""
    cfg = _catalog()
    day = business_day(now)
    saved = user.get('moon_bo', {})
    if not isinstance(saved, dict):
        raise ValueError('博礼存档无效')
    state = saved.get(str(activity), {'day': day, 'today': 0, 'misses': 0, 'drawn': []})
    if (not isinstance(state, dict) or not isinstance(state.get('drawn'), list)
            or any(type(state.get(field)) is not int or not 0 <= state[field] <= limit
                   for field, limit in (('day', day), ('today', len(cfg['points'])), ('misses', cfg['pity'])))):
        raise ValueError('博礼记录无效')
    remaining = {level: dict(enumerate(items, 1)) for level, items in cfg['pools'][activity].items()}
    for pos in state['drawn']:
        if type(pos) is not int or remaining.get(pos // 100, {}).pop(pos % 100, None) is None:
            raise ValueError('博礼奖位无效或已领取')
    if state['day'] != day:
        state = {**state, 'day': day, 'today': 0, 'misses': 0}
    return state, remaining


def moon_bo_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录按奖级恢复所有剩余奖位，空档也保留。"""
    now = int(time.time())
    result = []
    for activity in _active(activities, now):
        try:
            state, remaining = _restore(user, activity, now)
        except ValueError:
            continue
        rows = [{'level': level, 'unclaimed_item': [{'id': key, 'num': num} for key, num in items.values()]}
                for level, items in remaining.items()]
        result.append((61005, {'activity_id': activity, 'today_draw_times': state['today'], 'unclaimed_reward': rows}))
    return result


def moon_bo_request(user: dict, command: int, request: dict, rng=None) -> tuple[dict, list]:
    """逐档计算每日活跃度次数，按骰面发放未领取奖品或补偿。"""
    activity = request['activity_id']
    now = int(time.time())
    if activity not in _active(build_available_activities(), now):
        raise ValueError('博礼活动未开放')
    cfg = _catalog()
    state, remaining = _restore(user, activity, now)
    points = user.get('task_points', {}).get('1', {}).get('point', 0)
    if type(points) is not int or state['today'] >= sum(points >= need for need in cfg['points']):
        raise ValueError('博礼次数已用尽')
    eligible = [level for level, items in remaining.items() if items]
    rng = secrets.SystemRandom() if rng is None else rng
    dice, level = _roll(eligible, state['misses'] >= cfg['pity'], rng)
    if remaining.get(level):
        positions = sorted(remaining[level])
        pos = positions[rng.randrange(len(positions))]
        key, num = remaining[level][pos]
        state['drawn'].append(level * 100 + pos)
        state['misses'] = 0
    else:
        key, num = cfg['empty' if level else 'miss']
        state['misses'] = min(cfg['pity'], state['misses'] + 1)
    item = {'id': key, 'num': num}
    give_items(user, [item])
    state['today'] += 1
    user.setdefault('moon_bo', {})[str(activity)] = state
    return {'result': 0, 'dice_list': dice, 'level': level, 'reward': item}, inventory_pushes(user)
