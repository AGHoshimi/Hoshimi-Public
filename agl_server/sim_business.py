"""模拟经营的店铺布局、货架升级、商品解锁与波次结算。"""

from functools import lru_cache
import math
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

_MAIN = 283181
_STARTER = 1001


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从经营等级表索引货架及商品，按关卡读取前置、客人、预算和首通奖励。"""
    rules = read_client_data("""(function()
        local activity=283181
        local cfg=require('SimBusinessCfg')[activity]
        local result={coin=cfg.coin_id,shelves={},goods={},stages={}}
        local stages=require('SimBusinessStageCfg')
        local levels=require('SimBusinessPlayerLevelCfg')
        local shelves=require('SimBusinessShelfCfg')
        local goods=require('SimBusinessGoodsCfg')
        for _,id in ipairs(levels.all) do
            local row=levels[id]
            if row.activity_id==activity then
                for _,key in ipairs(row.unlock_goods_list) do
                    local item=goods[key]
                    table.insert(result.goods,{id=key,level=row.level,cost=item.unlock_cost,kind=item.type})
                end
                for _,key in ipairs(row.unlock_shelf_list) do
                    local shelf=shelves[key]
                    table.insert(result.shelves,{id=key,level=row.level,cost=shelf.cost,
                        upgrades=shelf.up_cost,types=shelf.sell_type})
                end
            end
        end
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            if row.activity_id==2831901 or row.activity_id==2831902 then
                table.insert(result.stages,{id=id,activity=row.activity_id,kind=row.type,pre=row.pre,
                    level=row.level_limit,limit=row.cost_limit,wave=row.wave,rewards=row.reward_list})
            end
        end
        return result
    end)()""")
    for key in ('shelves', 'goods', 'stages'):
        rules[key] = {row['id']: row for row in rules[key]}
    return rules


def _schedule(activities: list) -> set:
    """校验主活动和两期关卡各自的模板、归属及开放时间。"""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities if row['activity_id'] in (_MAIN, 2831901, 2831902)
              and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if _MAIN not in opened or opened[_MAIN]['template'] != 318:
        return set()
    return {_MAIN} | {key for key in opened[_MAIN]['sub_activity_id_list']
                      if key in opened and opened[key]['template'] == 319}


def _unlock_shelves(state: dict) -> None:
    """每次普通关首次通关解锁一级，新货架从一级开始，保留原有升级进度。"""
    level = 1 + len(state['wave_stage'])
    state['business_level'] = level
    owned = {row['id'] for row in state['shelf_list']}
    for key, row in _rules()['shelves'].items():
        if key not in owned and row['level'] <= level:
            state['shelf_list'].append({'id': key, 'level': 1})
    state['shelf_list'].sort(key=lambda row: row['id'])


def _layout_cost(state: dict, layout: dict) -> int:
    """按配置核算部署总价，拒绝重复格点、越界坐标、未解锁和不相容的陈列。"""
    rows = layout.get('shelf_pos_list') if isinstance(layout, dict) else None
    if not isinstance(rows, list):
        raise ValueError('货架布局无效')
    rules = _rules()
    shelves = {entry['id'] for entry in state['shelf_list']}
    occupied = set()
    total = 0
    for row in rows:
        if not isinstance(row, dict) or type(row.get('id')) is not int or row['id'] not in shelves:
            raise ValueError('货架未解锁')
        shelf = rules['shelves'][row['id']]
        goods = row.get('goods_id')
        if type(goods) is not int or goods and (goods not in state['goods_id_list']
                                               or rules['goods'][goods]['kind'] not in shelf['types']):
            raise ValueError('商品无法陈列')
        for key, limit in (('x', 48), ('y', 48), ('rotation', 360)):
            value = row.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > limit:
                raise ValueError('货架坐标或方向无效')
        position = row['x'], row['y']
        if position in occupied:
            raise ValueError('货架位置重复')
        occupied.add(position)
        total += shelf['cost']
    return total


def _stage(state: dict, key: int, opened: set | None = None) -> dict:
    """按章节、前置通关和经营等级判断关卡资格，读取旧记录时不要求当前排期。"""
    stage = _rules()['stages'].get(key)
    if not stage or opened is not None and stage['activity'] not in opened:
        raise ValueError('经营关卡未开放')
    if (stage['level'] > state['business_level']
            or stage['pre'] and not any(row['id'] == stage['pre'] for row in state['wave_stage'])):
        raise ValueError('经营关卡未解锁')
    return stage


def _validate(state: dict) -> None:
    """校验旧存档的首通、布局和解锁凭据，防止损坏存档重置奖励或虚构退款。"""
    rules = _rules()
    for name in ('shelf_list', 'wave_stage', 'challenge_stage_list'):
        rows = state.get(name)
        if (not isinstance(rows, list) or any(not isinstance(row, dict) or type(row.get('id')) is not int for row in rows)
                or len({row['id'] for row in rows}) != len(rows)):
            raise ValueError('经营记录无效')
    level = state.get('business_level')
    if type(level) is not int or level != len(state['wave_stage']) + 1:
        raise ValueError('经营等级无效')
    for kind, rows in enumerate((state['wave_stage'], state['challenge_stage_list'])):
        for row in rows:
            stage = _stage(state, row['id'])
            if row.get('is_clear') is not True or stage['kind'] != kind:
                raise ValueError('经营通关记录无效')
            if kind and (type(row.get('cost_min_coin')) is not int or not 0 < row['cost_min_coin'] <= stage['limit']):
                raise ValueError('经营最低费用无效')
    unlocked = {key for key, row in rules['shelves'].items() if row['level'] <= level}
    if {row['id'] for row in state['shelf_list']} != unlocked:
        raise ValueError('货架解锁记录无效')
    for row in state['shelf_list']:
        if type(row.get('level')) is not int or not 1 <= row['level'] <= 1 + len(rules['shelves'][row['id']]['upgrades']):
            raise ValueError('货架等级无效')
    goods = state.get('goods_id_list')
    if (not isinstance(goods, list) or _STARTER not in goods
            or any(type(key) is not int or key not in rules['goods'] or rules['goods'][key]['level'] > level for key in goods)
            or len(goods) != len(set(goods))):
        raise ValueError('商品解锁记录无效')
    _layout_cost(state, state.get('layout'))
    layouts = state.get('challenge_layouts')
    if not isinstance(layouts, dict):
        raise ValueError('挑战布局存档无效')
    for key, layout in layouts.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or key != str(int(key)):
            raise ValueError('挑战关卡无效')
        stage = _stage(state, int(key))
        if stage['kind'] != 1 or _layout_cost(state, layout) > stage['limit']:
            raise ValueError('挑战布局超出预算')


def _state(user: dict) -> tuple[dict, bool]:
    """首次参与时保留既有资金，余额不足一座基础货架才一次性补足。"""
    if 'sim_business' in user:
        state = user['sim_business']
        if not isinstance(state, dict):
            raise ValueError('经营存档无效')
        _validate(state)
        return state, False
    state = dict(shelf_list=[], goods_id_list=[_STARTER], layout={'shelf_pos_list': []},
                 wave_stage=[], challenge_stage_list=[], challenge_layouts={})
    _unlock_shelves(state)
    rules = _rules()
    coin = rules['coin']
    minimum = rules['shelves'][_STARTER]['cost']
    funded = build_currency_balances(user)[coin] < minimum
    if funded:
        user.setdefault('currencies', {})[str(coin)] = minimum
    user['sim_business'] = state
    return state, funded


def sim_business_pushes(user: dict, activities: list) -> list:
    """在登录余额快照之前恢复店铺，只下发普通布局和已通关的记录。"""
    if _MAIN not in _schedule(activities):
        return []
    try:
        state, _ = _state(user)
    except ValueError:
        return []
    page = {key: state[key] for key in ('shelf_list', 'goods_id_list', 'layout', 'wave_stage',
                                       'challenge_stage_list', 'business_level')}
    return [(83131, dict(activity_id=_MAIN, **page))]


def _deploy(state: dict, request: dict, opened: set) -> int:
    """普通布局按差额扣还经营资金，挑战布局使用单关预算且不替换普通店铺。"""
    layout = request.get('layout')
    cost = _layout_cost(state, layout)
    key = request.get('stage_id', 0)
    if key:
        stage = _stage(state, key, opened)
        if stage['kind'] != 1 or cost > stage['limit']:
            raise ValueError('挑战布局无效或费用超出预算')
        state['challenge_layouts'][str(key)] = layout
        return 0
    previous = _layout_cost(state, state['layout'])
    state['layout'] = layout
    return cost - previous


def _upgrade(state: dict, request: dict) -> int:
    """货架每次升一级，撤销时必须完整退回一级，只返还已消耗的升级费。"""
    key, delta = request.get('id'), request.get('add_level')
    shelf = next((row for row in state['shelf_list'] if row['id'] == key), None)
    if not shelf:
        raise ValueError('经营货架未解锁')
    prices = _rules()['shelves'][key]['upgrades']
    current = shelf['level']
    if delta == 1 and current <= len(prices):
        shelf['level'] += 1
        return prices[current - 1]
    if current > 1 and delta == 1 - current:
        shelf['level'] = 1
        return -sum(prices[:current - 1])
    raise ValueError('货架等级变化无效')


def _goods(state: dict, request: dict) -> int:
    """批量核价后统一解锁或退还商品，撤销时清除所有布局中的对应陈列。"""
    keys = request.get('goods_id_list', [])
    unlock = request.get('is_unlock')
    if not keys or len(keys) != len(set(keys)) or type(unlock) is not bool:
        raise ValueError('商品列表无效')
    owned = set(state['goods_id_list'])
    total = 0
    for key in keys:
        goods = _rules()['goods'].get(key)
        if (not goods or goods['level'] > state['business_level'] or key == _STARTER
                or (key in owned) == unlock):
            raise ValueError('经营商品不可解锁或撤销')
        total += goods['cost']
    if unlock:
        owned.update(keys)
    else:
        owned.difference_update(keys)
        for layout in (state['layout'], *state['challenge_layouts'].values()):
            for row in layout['shelf_pos_list']:
                if row['goods_id'] in keys:
                    row['goods_id'] = 0
    state['goods_id_list'] = sorted(owned)
    return total if unlock else -total


def _finish(user: dict, state: dict, request: dict, opened: set) -> dict:
    """按波次核对未满足的顾客和部署成本，首次通关才发奖，挑战保留最低花费。"""
    key = request.get('id')
    stage = _stage(state, key, opened)
    challenge = stage['kind'] == 1
    layout = state['challenge_layouts'].get(str(key)) if challenge else state['layout']
    cost = _layout_cost(state, layout)
    if request.get('use_seconds', 0) <= 0 or request.get('cost_coin', cost) != cost:
        raise ValueError('经营用时或费用不符')
    guests = request.get('guest_list', [])
    remaining = dict(stage['wave'])
    for guest in guests:
        maximum = remaining.pop(guest.get('guest_id'), 0)
        if not 0 < guest.get('remain_hp', 0) <= maximum:
            raise ValueError('经营顾客统计无效')
    rewards = []
    if not guests:
        if not any(row['goods_id'] for row in layout['shelf_pos_list']):
            raise ValueError('通关缺少商品陈列')
        records = state['challenge_stage_list'] if challenge else state['wave_stage']
        record = next((row for row in records if row['id'] == key), None)
        if record is None:
            record = dict(id=key, is_clear=True)
            records.append(record)
            records.sort(key=lambda row: row['id'])
            _unlock_shelves(state)
            rewards = give_items(user, [dict(id=item, num=num) for item, num in stage['rewards']])
        if challenge:
            record['cost_min_coin'] = min(cost, record.get('cost_min_coin', cost))
    return dict(result=0, is_clear=not guests, item_list=rewards, new_business_level=state['business_level'])


def sim_business_request(user: dict, command: int, request: dict) -> tuple:
    """在请求副本上结算经营操作，余额或奖励变化时同步完整库存。"""
    opened = _schedule(build_available_activities())
    if _MAIN not in opened or command != 83132 and request.get('activity_id') != _MAIN:
        raise ValueError('模拟经营未开放')
    coin = _rules()['coin']
    state, funded = _state(user)
    if command == 83132:
        result = _finish(user, state, request, opened)
        return result, inventory_pushes(user) if funded or result['item_list'] else []
    if command == 83134:
        cost = _deploy(state, request, opened)
    elif command == 83136:
        cost = _upgrade(state, request)
    elif command == 83138:
        cost = _goods(state, request)
    else:
        raise ValueError('模拟经营请求无效')
    if cost > 0:
        spend_items(user, [dict(id=coin, num=cost)])
    elif cost < 0:
        give_items(user, [dict(id=coin, num=-cost)])
    return {'result': 0}, inventory_pushes(user) if funded or cost else []
