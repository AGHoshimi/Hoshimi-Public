"""醒岁来信按子活动开放时间领取固定奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, list]:
    """按客户端展示顺序载入每日子活动及其固定掉落。"""
    rows = read_client_data("""(function()
        local gifts=require('ActivitySpringFestivalGive2100Cfg')
        local drops=require('DropCfg')
        local result={}
        for _,id in ipairs(gifts.all) do
            local gift=gifts[id]
            local drop=drops[gift.reward]
            assert(gift.activity_id==4042101 and gift.sub_id==id, '醒岁来信活动归属无效')
            assert(drop.random_drop=='' and drop.weight_drop=='', '醒岁来信奖励存在随机掉落')
            local rewards={}
            for _,item in ipairs(drop.base_drop) do
                assert(item[3]==100, '醒岁来信奖励概率无效')
                rewards[#rewards+1]={item[1],item[2]}
            end
            result[#result+1]={day=id,rewards=rewards}
        end
        return result
    end)()""")
    return {row['day']: row['rewards'] for row in rows}


def _opened(activities: list[dict], day: int = 0) -> bool:
    """登录只检查主活动，领取还要检查指定子活动的独立窗口。"""
    now = int(time.time())
    parent_open = False
    day_open = day == 0
    for row in activities:
        if row['template'] not in (421, 422) or row.get('state', 1) != 1:
            continue
        if not row.get('start_time', 0) <= now < row.get('stop_time', now + 1):
            continue
        if row['template'] == 421 and row['activity_id'] == 4042101:
            parent_open = True
        if row['template'] == 422 and row['activity_id'] == day:
            day_open = True
    return parent_open and day_open


def spring_gift_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """在主活动期间恢复领取过的子活动编号，包括已经结束的日期。"""
    if not _opened(activities):
        return []
    saved = user.get('spring_gift', {})
    return [(89501, {'day_list': [day for day in _catalog() if saved.get(str(day))]})]


def spring_gift_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """只领取已开放且未领取的子活动，将奖励和领取记录一起交给调用方保存。"""
    day = request['day']
    if command != 89502 or not day or not _opened(build_available_activities(), day):
        raise ValueError('醒岁来信未开放')
    pairs = _catalog().get(day)
    saved = user.setdefault('spring_gift', {})
    if not pairs or saved.get(str(day)):
        raise ValueError('醒岁来信日期无效或已经领取')
    rewards = give_items(user, [{'id': item, 'num': amount} for item, amount in pairs])
    saved[str(day)] = 1
    return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)
