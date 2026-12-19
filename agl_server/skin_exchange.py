"""夏日活动换装兑换和独立皮肤库存同步。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .hero_preferences import hero_info_data
from .item_catalog import give_items
from .skin_scene_data import usable_skin_catalog


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """取客户端配置中的兑换材料和永久皮肤奖励。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivitySkinExchangeCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            rows[#rows+1]={id=id,cost=cfg[id].cost,reward=cfg[id].reward}
        end
        return rows
    end)()""")
    return {row['id']: row for row in rows}


def _opened(activities: list[dict]) -> list[int]:
    """只下发模板、时间窗和换装资源均有效的兑换活动。"""
    now = int(time.time())
    opened = []
    for row in activities:
        if row['template'] != 9002 or row.get('state', 1) != 1:
            continue
        if not row.get('start_time', 0) <= now < row.get('stop_time', now + 1):
            continue
        offer = _catalog().get(row['activity_id'])
        if offer and offer['cost'] and offer['reward'] and all(item in usable_skin_catalog() for item, _ in offer['reward']):
            opened.append(row['activity_id'])
    return opened


def skin_exchange_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按兑换记录恢复领取标志，限时试用不会消耗兑换资格。"""
    saved = user.get('skin_exchange', {})
    return [(60069, {'activity_id': key, 'received_state': saved.get(str(key), 0)}) for key in _opened(activities)]


def skin_exchange_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """在账号副本上扣除材料并解锁永久换装，未拥有的修正者仍保持锁定。"""
    key = request['activity_id']
    if command != 60066 or key not in _opened(build_available_activities()):
        raise ValueError('换装兑换未开放')
    saved = user.setdefault('skin_exchange', {})
    if saved.get(str(key)):
        raise ValueError('活动换装已兑换')
    offer = _catalog()[key]
    spend_items(user, [{'id': item, 'num': num} for item, num in offer['cost']])
    gains = give_items(user, [{'id': item, 'num': num} for item, num in offer['reward']])
    saved[str(key)] = 1
    return {'result': 0, 'reward_list': gains}, [*inventory_pushes(user), (14009, hero_info_data(user))]
