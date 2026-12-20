"""天禄小铺累消积分与春节自选情报奖励."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_preferences import hero_info_data
from .item_catalog import give_items
from .resident_points import activity_point_claims, point_reward_history, point_reward_index


SPRING_SHOP = 313631
_COIN = 54116


def _open(activities: list[dict]) -> bool:
    """活动编号、模板、状态及窗口须同时匹配."""
    now = int(time.time())
    return any(row['activity_id'] == SPRING_SHOP and row['template'] == 363 and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _points(user: dict) -> int:
    """只统计本活动消费, 不用背包余额或共享玩法分数反推."""
    points = user.get('spring_shop_points', 0)
    if type(points) is not int or not 0 <= points <= 0xffffffff:
        raise ValueError('春节商店积分无效')
    return points


def spring_shop_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按领取顺序恢复本活动历史, 缺档或关服时不创建存档."""
    if not _open(activities):
        return []
    state = user.get('resident', {})
    history, _ = point_reward_history(state.get('point_rewards', []) if isinstance(state, dict) else [])
    return [(11103, dict(activity_id=SPRING_SHOP, point=_points(user),
                         reward_list=activity_point_claims(history, SPRING_SHOP)))]


def spring_shop_spend(user: dict, costs: list[dict]) -> list[tuple]:
    """只用本次成功订单的服务端扣款累计原始积分, 客户端自行按千分位显示."""
    spent = sum(row['num'] for row in costs if row['id'] == _COIN)
    if not spent or not _open(build_available_activities()):
        return []
    points = _points(user) + spent
    if spent < 0 or points > 0xffffffff:
        raise ValueError('春节商店积分超出范围')
    user['spring_shop_points'] = points
    return [(11105, dict(activity_id=SPRING_SHOP, point=points))]


@lru_cache(maxsize=8)
def _choices(box: int) -> list:
    """保留配置原始选项顺序, 不使用客户端按拥有状态重排后的显示下标."""
    return read_client_data(f'''(function()
        local box=require('ItemCfg')[{int(box)}]
        if box and box.type==5 and box.sub_type==517 then return box.param end
        return {{}}
    end)()''')


def spring_shop_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """先核对整批档位、唯一性与自选序号, 再发放情报并持久化领取记录."""
    rows = request.get('reward_list', [])
    if command != 60056 or not rows or not _open(build_available_activities()):
        raise ValueError('春节商店未开放或奖励列表为空')
    state = user.setdefault('resident', {})
    if not isinstance(state, dict):
        raise ValueError('积分领奖记录无效')
    history, valid = point_reward_history(state.setdefault('point_rewards', []))
    if not valid:
        raise ValueError('积分领奖记录无效')
    points, tiers = _points(user), point_reward_index()
    seen, selected, items = set(history), [], []
    for row in rows:
        key, indices = row['reward_id'], row['index_list']
        tier = tiers.get(key)
        if (key in seen or not tier or tier['activity_id'] != SPRING_SHOP or points < tier['need']
                or len(tier['reward_item_list']) != 1 or len(indices) != 1):
            raise ValueError('春节商店档位无效、积分不足或重复领取')
        box, count = tier['reward_item_list'][0]
        choices = _choices(box)
        if count != 1 or not 1 <= indices[0] <= len(choices):
            raise ValueError('春节商店自选序号无效')
        item, num = choices[indices[0] - 1]
        items.append(dict(id=item, num=num))
        seen.add(key)
        selected.append(key)
    gains = give_items(user, items)
    history.extend(selected)
    return dict(result=0, reward_list=gains), inventory_pushes(user) + [(14009, hero_info_data(user))]
