"""下京民俗屋和天禄招财的有限奖池、逐项抽取记录及库存结算。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

_PARENTS = {202411: (202401, 240), 222411: (222661, 266)}


@lru_cache(maxsize=1)
def _pools() -> dict:
    """仅载入模板 241 的两个活动池，按配置保留奖项编号及顺序。"""
    rows = read_client_data("""(function()
        local pools=require('ActivityRewardPoolCfg')
        local prizes=require('ActivityRewardPoolItemCfg')
        local result={}
        for _,id in ipairs(pools.all) do
            local pool=pools[id]
            if pool.activity_id==202411 or pool.activity_id==222411 then
                local entries={}
                for _,key in ipairs(prizes.get_id_list_by_activity_id[id]) do
                    local row=prizes[key]
                    entries[#entries+1]={id=key,total=row.total,item=row.reward[1],amount=row.reward[2]}
                end
                result[#result+1]={id=id,activity=pool.activity_id,coin=pool.cost_once[1],
                    cost=pool.cost_once[2],entries=entries}
            end
        end
        return result
    end)()""")
    for pool in rows:
        pool['entries'] = {entry['id']: entry for entry in pool['entries']}
    return {pool['id']: pool for pool in rows}


def _open(activities: list[dict]) -> set[int]:
    """只有主活动和隶属的奖池均在窗口内才可查询或抽取。"""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities if row['template'] in (240, 241, 266)
              and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    return {key for key, (parent, template) in _PARENTS.items()
            if opened.get(key, {}).get('template') == 241 and opened.get(parent, {}).get('template') == template
            and key in opened[parent]['sub_activity_id_list']}


def _history(user: dict, pool: dict) -> dict[int, int]:
    """已有流水必须是本池唯一的奖项及有效份数，损坏时不重置余量。"""
    saved = user.get('reward_pool_history', {})
    if not isinstance(saved, dict) or not isinstance(rows := saved.get(str(pool['id']), []), list):
        raise ValueError('活动奖池历史无效')
    taken = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('活动奖池记录无效')
        key, count = row.get('id'), row.get('num')
        if (type(key) is not int or key not in pool['entries'] or key in taken
                or type(count) is not int or not 0 < count <= pool['entries'][key]['total']):
            raise ValueError('活动奖池记录归属或数量无效')
        taken[key] = count
    return taken


def _rows(pool: dict, taken: dict[int, int]) -> list:
    """按图鉴顺序生成客户端可直接扣减的累计记录。"""
    return [{'id': key, 'num': taken[key]} for key in pool['entries'] if key in taken]


def limited_pool_pushes(user: dict, activities: list[dict]) -> list:
    """登录分活动恢复历史，一个损坏的奖池不影响另一个。"""
    opened = _open(activities)
    if not opened:
        return []
    pages = {}
    for pool in _pools().values():
        activity = pool['activity']
        if activity not in opened:
            continue
        try:
            taken = _history(user, pool)
        except ValueError:
            continue
        pages.setdefault(activity, []).append({'pool_id': pool['id'], 'reward_history_list': _rows(pool, taken)})
    return [(76101, {'activity_id': key, 'reward_pool_list': rows}) for key, rows in pages.items()]


def limited_pool_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按剩余份数无放回抽取。表情 90006 对应的 143 已由登录 12039 解锁。"""
    pool = _pools().get(request['pool_id'])
    count = request['draw_num']
    if (command != 76102 or not pool or pool['activity'] != request['activity_id']
            or pool['activity'] not in _open(build_available_activities()) or not 1 <= count <= 10):
        raise ValueError('活动奖池未开放或抽取参数无效')
    taken = _history(user, pool)
    remaining = sum(entry['total'] for entry in pool['entries'].values()) - sum(taken.values())
    if count > remaining:
        raise ValueError('活动奖池余量不足')
    spend_items(user, [{'id': pool['coin'], 'num': pool['cost'] * count}])
    draws, items = [], []
    for _ in range(count):
        roll = random.randrange(remaining)
        for key, entry in pool['entries'].items():
            roll -= entry['total'] - taken.get(key, 0)
            if roll < 0:
                taken[key] = taken.get(key, 0) + 1
                remaining -= 1
                draws.append(key)
                if entry['item'] != 90006:
                    items.append({'id': entry['item'], 'num': entry['amount']})
                break
    if items:
        give_items(user, items)
    user.setdefault('reward_pool_history', {})[str(pool['id'])] = _rows(pool, taken)
    return {'result': 0, 'reward_list': draws}, inventory_pushes(user)
