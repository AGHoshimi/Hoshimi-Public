"""本地商店交易、库存和购买次数的持久化。"""

from functools import lru_cache
from datetime import datetime, timedelta, timezone
import time

from .battle_rewards import grant_rewards, inventory_pushes, reward_item, spend_items
from .daily_progress import daily_catalog
from .gameplay_protocol import read_client_data
from .push_data import SHOP_GOODS_NOREFRESH
from .supply_data import build_supply_goods, direct_skin_goods, supply_shops
from .task_progress import update_task_progress
from .server_clock import business_day, refresh_hour
from .skin_draw_catalog import skin_shop_goods
from .skin_draw_progress import owns_unique
from .currency_data import build_currency_balances

DAILY_SHOP = 2


class ShopPurchaseLimitError(ValueError):
    """购买次数超过商品上限，对应客户端提示 ERROR_SHOP_BUY_TIMES_LIMIT。"""


@lru_cache(maxsize=1)
def module_shop_limits() -> dict[int, int]:
    """按角色各段同调所需的专属材料总量计算同调轨迹商品的永久限购次数。"""
    from .hero_training_data import training_catalog
    goods = [cfg for cfg in shop_catalog().values() if cfg['shop_id'] == 14]
    totals = {}
    for module in training_catalog()['WeaponModuleCfg'].values():
        for stage in module['cost']:
            for item_id, amount in stage:
                totals[item_id] = totals.get(item_id, 0) + amount
    return {cfg['goods_id']: totals[cfg['give_id']] // cfg['give'] for cfg in goods
            if cfg['give_id'] in totals and cfg['give'] > 0}


def home_purchase_pushes(user: dict, result: dict) -> list[tuple] | None:
    """游园街购买使用家具/食材通知，不在购买弹窗后重置角色与商店初始化数据。"""
    rewards = result['give_items']
    if not rewards or not all(read_client_data(
            f"(require('ItemCfg')[{r['id']}] or require('ItemCfg2')[{r['id']}]).type") in (15, 16)
            for r in rewards):
        return None
    from .backhome_data import furniture_data
    given = {r['furniture_id']: r['give_num'] for r in furniture_data(user)}
    rows = [{'id': i, 'num': user.get('materials', {}).get(str(i), 0), 'give_num': given.get(i, 0)}
            for i in sorted({r['id'] for r in rewards})]
    return inventory_pushes(user)[:2] + [(17023, {'back_home_list': rows})]


@lru_cache(maxsize=1)
def shop_catalog() -> dict:
    """一次读取交易和库存实际使用的字段, 避免转换数千商品的界面说明."""
    return read_client_data('''(function()
        local r={}
        local fields={'goods_id','shop_id','shop_refresh','refresh_cycle','limit_num',
            'cost_id','cost','cost_id_2','cost_2','cheap_cost_id','cheap_cost',
            'is_limit_time_discount','description','give_id','give','pre_goods_id'}
        for _,name in ipairs({'ShopCfg','ShopCfg2','ShopCfg3','ShopCfg4'}) do
            local c=require(name)
            for _,id in ipairs(c.all or {}) do
                if c[id] then
                    local row={}
                    for _,field in ipairs(fields) do row[field]=c[id][field] end
                    r[tostring(id)]=row
                end
            end
        end
        return r
    end)()''')


@lru_cache(maxsize=1)
def client_filled_shop_ids() -> set[int]:
    """返回客户端按 ShopCfg 自动补货 shop_refresh==2 商品的商店编号。"""
    goods = {sid: list(ids) for sid, ids in SHOP_GOODS_NOREFRESH.items()}
    goods.setdefault(20, [])
    for sid, ids in skin_shop_goods().items():
        goods[sid] = sorted(set(goods.get(sid, [])) | set(ids))
    for sid, items in build_supply_goods().items():
        goods.setdefault(sid, []).extend(item['goods_id'] for item in items)
    return {int(cfg['shop_id']) for cfg in shop_catalog().values()
            if cfg.get('shop_refresh') == 2 and int(cfg['shop_id']) in goods}


@lru_cache(maxsize=8192)
def shop_good(good_id: int, shop_id: int) -> dict:
    """按下发时的店铺归属校验普通补给, 直售皮肤和配套场景."""
    if good_id >= 900000000:
        description = good_id - 900000000
        if supply_shops().get(description) == shop_id:
            return {'goods_id': good_id, 'description': description, 'shop_id': shop_id,
                    'cost_id': 1, 'cost': 1, 'limit_num': -1, 'give': 1}
        return {}
    cfg = shop_catalog().get(str(good_id), {})
    if not cfg:
        if shop_id in (15, 16, 17):
            sale = direct_skin_goods().get(good_id)
            if sale and sale['shop_id'] == shop_id:
                return {**sale, 'direct_skin': sale['description']}
        return {}
    if int(cfg.get('shop_id', 0)) != shop_id \
            and good_id not in SHOP_GOODS_NOREFRESH.get(shop_id, []) \
            and good_id not in skin_shop_goods().get(shop_id, []):
        return {}
    if shop_id == 14 and (limit := module_shop_limits().get(good_id)) is not None:
        return {**cfg, 'limit_num': limit, 'refresh_cycle': 0}
    return cfg


def _stock_goods() -> dict[int, list[int]]:
    """合并本地商店目录，供库存和红点确认使用同一组店铺。"""
    goods = {sid: list(ids) for sid, ids in SHOP_GOODS_NOREFRESH.items()}
    goods.setdefault(20, [])
    for sid, ids in skin_shop_goods().items():
        goods[sid] = sorted(set(goods.get(sid, [])) | set(ids))
    for sid, items in build_supply_goods().items():
        goods.setdefault(sid, []).extend(item['goods_id'] for item in items)
    return goods


def clear_shop_tag(user: dict, shop_id: int) -> bool:
    """清除已下发店铺的上新标记，重复确认不触发保存。"""
    if shop_id not in _stock_goods() and not (shop_id == 14 and user.get('shop_purchases', {}).get('14')):
        raise ValueError('商店不存在')
    tags = user.get('shop_tags', [])
    if shop_id not in tags:
        return False
    user['shop_tags'] = [i for i in tags if i != shop_id]
    return True


def _daily_refresh_count(user: dict, now: int) -> int:
    """旧档和过期记录从零开始，损坏的记录按次数用尽处理，避免重置付费档位。"""
    if 'daily_shop_refresh' not in user:
        return 0
    state = user['daily_shop_refresh']
    day = business_day(now)
    limit = daily_catalog()['shop_refresh_limit']
    if not isinstance(state, dict) or type(state.get('day')) is not int or not 0 <= state['day'] <= day \
            or type(state.get('count')) is not int or not 0 <= state['count'] <= limit:
        return limit
    return state['count'] if state['day'] == day else 0


@lru_cache(maxsize=1)
def _stock_refresh_catalog() -> dict:
    """库存只读取店铺归属和刷新周期, 首次打开无须加载全部商品价格与奖励."""
    return read_client_data('''(function()
        local result={}
        for _,name in ipairs({'ShopCfg','ShopCfg2','ShopCfg3','ShopCfg4'}) do
            local cfg=require(name)
            for _,id in ipairs(cfg.all or {}) do
                local row=cfg[id]
                if row then result[tostring(id)]={row.shop_id or 0,row.refresh_cycle or 0} end
            end
        end
        return result
    end)()''')


def _stock_refresh_cycle(good_id: int, shop_id: int) -> int:
    """按交易目录相同的归属规则取刷新周期, 同调永久限购仍使用累计材料上限."""
    if good_id >= 900000000:
        return 0
    row = _stock_refresh_catalog().get(str(good_id))
    if not row:
        return 0
    if row[0] != shop_id and good_id not in SHOP_GOODS_NOREFRESH.get(shop_id, []) \
            and good_id not in skin_shop_goods().get(shop_id, []):
        return 0
    if shop_id == 14 and good_id in module_shop_limits():
        return 0
    return row[1]


def _shop_info(user: dict, shop_id: int, goods: list[int], now: int, deadlines: dict) -> dict:
    """单店变化与全店初始化共用购买次数和周期, 不加载无关的商品交易配置."""
    counts = user.get('shop_purchases', {}).get(str(shop_id), {})
    return {'shop_id': shop_id, 'is_need_tag': shop_id in user.get('shop_tags', []),
            'refresh_times': _daily_refresh_count(user, now) if shop_id == DAILY_SHOP else 0,
            'goods_list': [{'goods_id': gid, 'buy_times': counts.get(str(gid), 0),
                            'next_refresh_timestamp': deadlines.get(_stock_refresh_cycle(gid, shop_id), 0)}
                           for gid in goods]}


def refresh_daily_shop(user: dict, shop_id: int, now: int) -> dict:
    """按当日档位扣钻，只补回每日采购中允许主动刷新的日限购商品。"""
    if shop_id != DAILY_SHOP:
        raise ValueError('该商店不支持主动刷新')
    cfg = daily_catalog()
    count = _daily_refresh_count(user, now)
    if count >= cfg['shop_refresh_limit'] or count >= len(cfg['exchange']):
        raise ValueError('今日刷新次数已用完')
    cost = cfg['exchange'][count].get('shop_money_refresh')
    goods = _stock_goods().get(shop_id)
    if not goods or type(cost) is not int or cost <= 0:
        raise ValueError('商店刷新配置无效')
    refresh_shop_periods(user, now)
    spend_items(user, [{'id': 1, 'num': cost}])
    counts = user.get('shop_purchases', {}).get(str(shop_id), {})
    for good in counts:
        rule = shop_catalog().get(good, {})
        if rule.get('shop_id') == shop_id and rule.get('shop_refresh') == 1 and rule.get('refresh_cycle') == 4:
            counts[good] = 0
    user['daily_shop_refresh'] = {'day': business_day(now), 'count': count + 1}
    return _shop_info(user, shop_id, goods, now, {cycle: period_end(cycle, now) for cycle in (2, 3, 4)})


def shop_stock(user: dict, now: int | None = None) -> dict:
    """按同一时刻重置限购，恢复每家店的上新标记和商品刷新时间。"""
    if now is None:
        now = int(time.time())
    refresh_shop_periods(user, now)
    deadlines = {cycle: period_end(cycle, now) for cycle in (2, 3, 4)}
    goods = _stock_goods()
    # 静态商品平时由客户端补齐，重登时显式携带已买商品的历史次数。
    bought_modules = user.get('shop_purchases', {}).get('14', {})
    if bought_modules:
        goods[14] = sorted(set(goods.get(14, [])) |
                           {gid for gid in module_shop_limits() if str(gid) in bought_modules})
    return {'shop_item_list': [_shop_info(user, sid, goods[sid], now, deadlines) for sid in sorted(goods)]}


def buy_goods(user: dict, request: dict) -> dict:
    """先校验价格, 限购和永久场景归属, 再整批扣款发货并保存购买计数."""
    refresh_shop_periods(user)
    shop_id = request['shop_id']
    rows = request['buy_goods_list']
    if not rows or len({row['buy_id'] for row in rows}) != len(rows):
        raise ValueError('商品列表为空或重复')
    costs, rewards = [], []
    purchases = user.get('shop_purchases', {}).get(str(shop_id), {})
    for row in rows:
        cfg = shop_good(row['buy_id'], shop_id)
        count = row['buy_num']
        if not cfg or count <= 0:
            raise ValueError('商品无效或数量无效')
        if row['buy_id'] in skin_shop_goods().get(shop_id, []):
            for previous in cfg.get('pre_goods_id') or []:
                prerequisite = shop_good(previous, shop_id)
                if not prerequisite or purchases.get(str(previous), 0) < prerequisite['limit_num']:
                    raise ValueError('请先购完前一档皮肤票券')
        bought = purchases.get(str(row['buy_id']), 0)
        if shop_id == 14 and row['buy_id'] in module_shop_limits():
            if bought + count > cfg['limit_num']:
                raise ShopPurchaseLimitError('超出同调材料累计限购次数')
        elif cfg.get('limit_num', -1) > 0 and bought + count > cfg['limit_num']:
            raise ValueError('超出商品限购次数')
        skin = cfg.get('direct_skin')
        if skin and (owns_unique(user, {'id': skin, 'type': 8}) or any(r['id'] == skin for r in rewards)):
            raise ValueError('已拥有该皮肤')
        price = cfg.get('cost', 0)
        currency = cfg.get('cost_id', 0)
        if cfg.get('cheap_cost_id') and cfg.get('cheap_cost', 0) > 0 and not cfg.get('is_limit_time_discount'):
            price, currency = cfg['cheap_cost'], cfg['cheap_cost_id']
        if price:
            if currency == 32 and row['buy_id'] in skin_shop_goods().get(shop_id, []):
                remaining = price * count
                balances = build_currency_balances(user)
                for item in (32, 31, 30):
                    available = balances[item] - sum(c['num'] for c in costs if c['id'] == item)
                    amount = min(remaining, max(0, available))
                    if amount:
                        costs.append({'id': item, 'num': amount})
                        remaining -= amount
                if remaining:
                    raise ValueError('移转之花不足')
            else:
                costs.append({'id': currency, 'num': price * count})
        if cfg.get('cost_2', 0):
            costs.append({'id': cfg['cost_id_2'], 'num': cfg['cost_2'] * count})
        if cfg.get('description'):
            item = read_client_data(f"require('RechargeShopDescriptionCfg')[{cfg['description']}]")
            if item['type'] == 5:
                rewards.extend({'id': item_id, 'num': amount * count * cfg.get('give', 1)}
                               for item_id, amount in item['param'])
            else:
                item_id = item['param'][0] if item['type'] == 6 else cfg['description']
                rewards.append({'id': item_id, 'num': count * cfg.get('give', 1)})
        else:
            item_id = cfg['give_id']
            item = read_client_data(f"require('ItemCfg')[{item_id}] or require('ItemCfg2')[{item_id}]")
            if item['type'] == 5 and item.get('sub_type') == 501:
                rewards.extend({'id': i, 'num': n * count * cfg.get('give', 1)} for i, n in item['param'])
            else:
                rewards.append({'id': item_id, 'num': count * cfg.get('give', 1)})
    scenes = set()
    for reward in rewards:
        if reward_item(reward['id'])['type'] != 21:
            continue
        if reward['num'] != 1 or reward['id'] in scenes:
            raise ValueError('同一场景只能购买一次')
        scenes.add(reward['id'])
    if scenes:
        from .profile_data import profile_data
        if any(row['id'] in scenes and not row['lasted_time'] for row in profile_data(user)['poster_background_list']):
            raise ValueError('已拥有该场景')
    spend_items(user, costs)
    grant_rewards(user, rewards)
    counts = user.setdefault('shop_purchases', {}).setdefault(str(shop_id), {})
    for row in rows:
        key = str(row['buy_id'])
        counts[key] = counts.get(key, 0) + row['buy_num']
    update_task_progress(user, 600, sum(row['buy_num'] for row in rows), shop_id)
    return {'result': 0, 'give_items': rewards, 'cost_items': costs}


def period_end(cycle: int, now: int | None = None) -> int:
    """按客户端日、周、月限购标记计算下一次北京时间刷新。"""
    hour = refresh_hour()
    current = datetime.fromtimestamp(int(time.time()) if now is None else now, timezone(timedelta(hours=8))) - timedelta(hours=hour)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    if cycle == 4:
        end = midnight + timedelta(days=1)
    elif cycle == 3:
        end = midnight + timedelta(days=7-current.weekday())
    elif cycle == 2:
        end = midnight.replace(year=current.year + int(current.month == 12), month=current.month % 12 + 1, day=1)
    else:
        return 0
    return int((end + timedelta(hours=hour)).timestamp())


def refresh_shop_periods(user: dict, now: int | None = None) -> None:
    """只重置到期的周期限购，永久限购与累计购买记录保持原值。"""
    deadlines = user.setdefault('shop_periods', {})
    for shop, goods in user.get('shop_purchases', {}).items():
        for good in list(goods):
            cycle = shop_good(int(good), int(shop)).get('refresh_cycle', 0)
            end = period_end(cycle, now)
            if not end:
                continue
            key = f'{shop}:{good}'
            if key in deadlines and deadlines[key] != end:
                goods[good] = 0
            deadlines[key] = end
