"""活动角色赠礼的单次领取、库存发放与登录恢复。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """从客户端赠礼配置读取奖励，不将礼包替换成未经选择的角色或钥从。"""
    return read_client_data("""(function()
        local result={}
        local gifts=require('ActivityHeroGiftCfg')
        for _,id in ipairs(gifts.all) do result[tostring(id)]=gifts[id].reward end
        return result
    end)()""")


def _opened(activities: list[dict]) -> set[int]:
    """仅在角色赠礼模板的开放时间窗口内接受请求并下发状态。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row['template'] == 9001
            and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def hero_gift_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录恢复未领取的零状态及已经持久化的领取标记。"""
    opened = _opened(activities)
    saved = user.get('hero_gift', {})
    return [(61001, {'activity_id': row['activity_id'],
                     'receive_state': saved.get(str(row['activity_id']), 0)})
            for row in activities if row['activity_id'] in opened
            and str(row['activity_id']) in _catalog()]


def hero_gift_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """校验活动和单次资格，奖励与领取标记由调用方随账号原子保存。"""
    activity = request['activity_id']
    pairs = _catalog().get(str(activity))
    if command != 61002 or pairs is None or activity not in _opened(build_available_activities()):
        raise ValueError('角色赠礼活动未开放')
    saved = user.setdefault('hero_gift', {})
    key = str(activity)
    if saved.get(key, 0):
        raise ValueError('角色赠礼已经领取')
    rewards = give_items(user, [{'id': item, 'num': amount} for item, amount in pairs])
    saved[key] = 1
    return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)
