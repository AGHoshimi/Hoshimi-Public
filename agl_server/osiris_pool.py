"""无限奖池的有限箱子、核心奖励解锁及末期重置；奖励清单须由可信存档提供。"""

from collections import Counter
from copy import deepcopy
from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import decode_message, encode_message, read_client_data
from .item_catalog import give_items, item_catalog
from .user_storage import get_user_manager


@lru_cache(maxsize=1)
def osiris_pool_catalog() -> dict:
    """只读取客户端实际提供的期次和成本，不推造服务端专有奖励。"""
    return read_client_data("""(function()
        local cfg=require('ActivityInfinityPoolCfg')
        local result={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            local ordered=cfg.get_id_list_by_activity_id[row.activity_id]
            assert(ordered[row.phase]==id, '无限奖池期次配置不一致')
            local previous={}
            for phase=1,row.phase-1 do previous[#previous+1]=ordered[phase] end
            result[tostring(id)]={id=id,activity=row.activity_id,phase=row.phase,
                cost=row.cost_item,previous=previous,last=ordered[#ordered]==id}
        end
        return result
    end)()""")


def _uint(value) -> int:
    """在请求与存档边界拒绝非整数及超出 protobuf 范围的值。"""
    if type(value) is not int or not 0 <= value <= 4_294_967_295:
        raise ValueError('无限奖池整数无效')
    return value


def _item(value: dict, optional: bool = False) -> dict:
    """验证可信快照中的实际物品；零物品只表示没有核心奖励。"""
    if not isinstance(value, dict):
        raise ValueError('无限奖池奖励记录无效')
    item, number = _uint(value.get('id')), _uint(value.get('num'))
    if optional and item == number == 0:
        return {'id': 0, 'num': 0}
    if item not in item_catalog() or not 0 < number <= 2_000_000_000:
        raise ValueError('无限奖池奖励物品或数量无效')
    return {'id': item, 'num': number}


def _remaining(pool: dict) -> list[dict]:
    """按奖励对的重数扣除已开箱，拒绝超额或不属于奖池的存档奖励。"""
    rewards = list(pool['item_list'])
    if pool['core_item']['id']:
        rewards.append(pool['core_item'])
    consumed = Counter((box['item']['id'], box['item']['num']) for box in pool['box_list'])
    remaining = []
    for item in rewards:
        key = (item['id'], item['num'])
        if consumed[key]:
            consumed[key] -= 1
        else:
            remaining.append(item)
    if any(consumed.values()):
        raise ValueError('无限奖池已开奖励超出清单')
    return remaining


def _pool(user: dict, pool_id: int) -> dict:
    """读取 sc_11017 形状的服务端快照，缺少奖励来源时拒绝初始化。"""
    pools = user.get('osiris_pool', {})
    row = pools.get(str(pool_id)) if isinstance(pools, dict) else None
    if not isinstance(row, dict):
        raise ValueError('无限奖池缺少可信奖励清单')
    if _uint(row.get('id')) != pool_id:
        raise ValueError('无限奖池存档编号不匹配')
    items, boxes = row.get('item_list'), row.get('box_list')
    if not isinstance(items, list) or not isinstance(boxes, list):
        raise ValueError('无限奖池奖励或箱子列表无效')
    pool = {'id': pool_id, 'item_list': [_item(item) for item in items],
            'core_item': _item(row.get('core_item', {'id': 0, 'num': 0}), True),
            'is_got_core_item': _uint(row.get('is_got_core_item')), 'box_list': []}
    core = pool['core_item']
    if core['id'] and core in pool['item_list']:
        raise ValueError('无限奖池核心奖励与普通奖励无法区分')
    capacity = len(items) + int(bool(core['id']))
    if not capacity:
        raise ValueError('无限奖池奖励清单为空')
    opened = set()
    for box in boxes:
        if not isinstance(box, dict):
            raise ValueError('无限奖池箱子记录无效')
        index = _uint(box.get('index'))
        if not 1 <= index <= capacity or index in opened:
            raise ValueError('无限奖池已开箱位置无效或重复')
        opened.add(index)
        pool['box_list'].append({'index': index, 'item': _item(box.get('item'))})
    got_core = int(bool(core['id']) and any(box['item'] == core for box in pool['box_list']))
    if pool['is_got_core_item'] != got_core:
        raise ValueError('无限奖池核心领取标记不一致')
    _remaining(pool)
    return pool


def _active(activities: list[dict]) -> set[int]:
    """按同一时刻校验活动状态与起止时间。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def osiris_pool_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录仅投影具有完整可信清单的开放活动，不生成空奖池。"""
    active = _active(activities)
    candidates = {row['activity_id'] for row in activities if row['template'] == 106} & active
    if not candidates:
        return []
    saved = user.get('osiris_pool', {})
    if not isinstance(saved, dict):
        raise ValueError('无限奖池存档无效')
    pools = []
    catalog = osiris_pool_catalog()
    for activity in sorted(candidates):
        games = sorted((game for game in catalog.values() if game['activity'] == activity),
                       key=lambda game: game['phase'])
        if games and all(str(game['id']) in saved for game in games):
            pools.extend(_pool(user, game['id']) for game in games)
    return [(11017, {'pool_list': pools})] if pools else []


def osiris_pool_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """在账号副本中整批开箱或重置；已开位置不可重复扣费发奖。"""
    if command not in (11024, 11026):
        raise ValueError('无限奖池指令未支持')
    pool_id = _uint(request.get('pool_id'))
    game = osiris_pool_catalog().get(str(pool_id))
    if not game or game['activity'] not in _active(build_available_activities()):
        raise ValueError('无限奖池活动未开放')
    pool = _pool(user, pool_id)
    if any(not _pool(user, previous)['is_got_core_item'] for previous in game['previous']):
        raise ValueError('无限奖池前置核心奖励未领取')
    remaining = _remaining(pool)
    if command == 11026:
        if not game['last'] or remaining:
            raise ValueError('仅可重置已抽空的末期奖池')
        pool['box_list'] = []
        pool['is_got_core_item'] = 0
        user['osiris_pool'][str(pool_id)] = pool
        return {'result': 0, 'pool': deepcopy(pool)}, []
    indices = request.get('index')
    if not isinstance(indices, list) or not indices:
        raise ValueError('无限奖池开箱次数无效')
    indices = [_uint(index) for index in indices]
    capacity = len(pool['item_list']) + int(bool(pool['core_item']['id']))
    opened = {box['index'] for box in pool['box_list']}
    if (len(indices) > len(remaining) or len(set(indices)) != len(indices)
            or any(not 1 <= index <= capacity or index in opened for index in indices)):
        raise ValueError('无限奖池开箱位置无效、重复或已经领取')
    boxes = [{'index': index, 'item': deepcopy(remaining.pop(secrets.randbelow(len(remaining))))}
             for index in indices]
    cost = _item({'id': game['cost'][0], 'num': game['cost'][1]})
    cost['num'] *= len(indices)
    if cost['num'] > 2_000_000_000:
        raise ValueError('无限奖池消耗超过上限')
    spend_items(user, [cost])
    give_items(user, [box['item'] for box in boxes])
    pool['box_list'].extend(boxes)
    pool['is_got_core_item'] = int(bool(pool['core_item']['id'])
                                 and any(box['item'] == pool['core_item'] for box in pool['box_list']))
    user['osiris_pool'][str(pool_id)] = pool
    return {'result': 0, 'box_list': deepcopy(boxes)}, inventory_pushes(user)


def osiris_pool_command(session, command: int, payload: bytes) -> tuple[bytes, list]:
    """全部协议编码及写盘成功后提交会话；失败只返回 result=1。"""
    try:
        if not session or not session.user_id or not session.user_data:
            raise ValueError('未登录')
        user = deepcopy(session.user_data)
        values, pushes = osiris_pool_request(user, command, decode_message(command, payload))
        response = encode_message(command + 1, values)
        encoded = [(code, encode_message(code, data), 0, 0.0) for code, data in pushes]
        get_user_manager().save_user(user)
        session.user_data = user
        return response, encoded
    except (ValueError, OSError) as error:
        print(f'[无限奖池拒绝] 指令={command} {error}')
        return encode_message(command + 1, {'result': 1}), []
