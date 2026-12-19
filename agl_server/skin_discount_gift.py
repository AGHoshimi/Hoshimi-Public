"""换装特惠包的活动限购、逐件折扣与常规商店库存同步。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .hero_preferences import hero_info_data
from .item_catalog import give_items
from .profile_likes import profile_snapshot
from .shop_transactions import _shop_info, _stock_goods, shop_good
from .skin_draw_progress import owns_unique
from .skin_scene_data import usable_skin_catalog


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """仅映射本地店铺有对应商品的换装和唯一绑定场景，保留原商品编号用于计数。"""
    data = read_client_data("""(function()
    local offers=require('ActivitySkinDiscountCfg')
    local activities=require('ActivityCfg')
    local scenes=require('SkinSceneActionCfg')
    local descriptions=require('RechargeShopDescriptionCfg')
    local result={offers={},scenes={},changes={}}
    for _,name in ipairs({'ItemCfg','ItemCfg2'}) do
        local items=require(name)
        for _,id in ipairs(items.all) do
            local row=items[id]
            if row and row.type==14 then result.changes[tostring(row.param[1])]=id end
        end
    end
    for _,id in ipairs(scenes.all) do
        local row=scenes[id]
        local scene=row.special_scene_id
        local item=descriptions[scene]
        if item and item.type==21 and item.param[1]==scene then
            local key=tostring(row.skin_id)
            result.scenes[key]=result.scenes[key] and 0 or scene
        end
    end
    for _,id in ipairs(offers.all) do
        local row=offers[id]
        if activities[row.activity_id].activity_template==385 then
            table.insert(result.offers,{id=id,activity=row.activity_id,count=row.optional_skin_num,
                limit=row.limit_num,discount=row.discount,goods=row.goods_id})
        end
    end
    return result
end)()""")
    catalog = {}
    for offer in data['offers']:
        goods = {}
        for pair in offer['goods']:
            sale = shop_good(pair[0], 15)
            skin = sale.get('direct_skin')
            if skin not in usable_skin_catalog():
                continue
            goods[pair[0]] = (sale, 0, data['changes'].get(str(skin)))
            if len(pair) == 2:
                scene = data['scenes'].get(str(skin))
                if scene and not shop_good(pair[1], 15):
                    supply = shop_good(900000000 + scene, 15)
                    if supply.get('description') == scene:
                        goods[pair[1]] = (supply, pair[0], None)
        offer['goods'] = goods
        catalog.setdefault(offer['activity'], {})[offer['id']] = offer
    return catalog


def _opened(activities: list[dict]) -> dict:
    """只读取本次排期中活动模板和时间窗均有效的礼包。"""
    now = int(time.time())
    return {row['activity_id']: _catalog()[row['activity_id']] for row in activities
            if row['template'] == 385 and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
            and row['activity_id'] in _catalog()}


def _used(user: dict, offer: dict) -> int:
    """按客户端全局礼包编号恢复次数，损坏的记录按已售罄处理。"""
    history = user.get('skin_discount_gift', {})
    count = history.get(str(offer['id']), 0) if isinstance(history, dict) else None
    return count if type(count) is int and 0 <= count <= offer['limit'] else offer['limit']


def skin_discount_gift_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """补充活动专用场景商品描述，再下发各期使用次数，避免改变普通商店的货架。"""
    pushes, scenes = [], {}
    for activity, offers in _opened(activities).items():
        history = []
        for offer in offers.values():
            history.append({'gift_id': offer['id'], 'used_times': _used(user, offer)})
            for goods_id, (sale, parent, _) in offer['goods'].items():
                if parent:
                    scenes[goods_id] = sale
        pushes.append((84311, {'activity_id': activity, 'gift_used_hitory': history}))
    if scenes:
        rows = [{'goods_id': key, 'description': row['description'], 'shop_sort': index,
                 'cost_id': row['cost_id'], 'cost': row['cost'], 'cheap_cost_id': row['cost_id'],
                 'cheap_cost': row['cost'], 'limit_num': row['limit_num'], 'limit_display': 1}
                for index, (key, row) in enumerate(sorted(scenes.items()), 1)]
        pushes.insert(0, (20003, {'shop_item_cfg_list': {'shop_id': 15, 'goods_list': rows}}))
    return pushes


def _purchase(user: dict, offer: dict, selected: list[int]) -> tuple[list, list, bool]:
    """核验选装数量、场景归属和永久库存；逐件向下取整后再汇总费用。"""
    count = offer['count']
    if not count <= len(selected) <= count * 2 or len(set(selected)) != len(selected):
        raise ValueError('选择的换装数量无效或商品重复')
    shops = user.setdefault('shop_purchases', {})
    purchases = shops.setdefault('15', {}) if isinstance(shops, dict) else None
    if not isinstance(purchases, dict):
        raise ValueError('商店记录异常')
    skins, scenes, totals, rewards = set(), set(), {}, []
    stock = {}
    for goods_id in selected:
        if goods_id not in offer['goods']:
            raise ValueError('商品不属于本期礼包')
        sale, parent, change = offer['goods'][goods_id]
        key, item = str(sale['goods_id']), sale['description']
        bought = purchases.get(key, 0)
        if (type(bought) is not int or bought < 0 or key in stock
                or sale['limit_num'] > 0 and bought >= sale['limit_num']):
            raise ValueError('商品已达限购次数或记录异常')
        if parent:
            scenes.add(parent)
        else:
            skins.add(goods_id)
            if (owns_unique(user, {'id': item, 'type': 8})
                    or change and user.get('materials', {}).get(str(change), 0) > 0):
                raise ValueError('已拥有换装或对应兑换道具')
        price = sale['cost'] * offer['discount'] // 100
        if price:
            currency = sale['cost_id']
            totals[currency] = totals.get(currency, 0) + price
        stock[key] = bought + 1
        rewards.append({'id': item, 'num': 1})
    if len(skins) != count or not scenes <= skins:
        raise ValueError('换装数量不符或场景未搭配对应换装')
    if scenes:
        owned = {row['id'] for row in profile_snapshot(user)['poster_background_list'] if not row['lasted_time']}
        if any(row['id'] in owned for row in rewards):
            raise ValueError('已拥有该场景')
    costs = [{'id': item, 'num': amount} for item, amount in totals.items()]
    if costs:
        spend_items(user, costs)
    gains = give_items(user, rewards)
    purchases.update(stock)
    return gains, costs, bool(scenes)


def skin_discount_gift_request(user: dict, command: int, request: dict) -> tuple[dict, list, list]:
    """在账号副本结算，回调前刷新持有状态，客户端成功回调自行递增礼包次数。"""
    offer = _opened(build_available_activities()).get(request['activity_id'], {}).get(request['gift_id'])
    if command != 84312 or not offer or _used(user, offer) >= offer['limit']:
        raise ValueError('特惠包未开放或已售罄')
    gains, costs, has_scene = _purchase(user, offer, request['buy_id'])
    user.setdefault('skin_discount_gift', {})[str(offer['id'])] = _used(user, offer) + 1
    before = [(14009, hero_info_data(user))]
    if has_scene:
        before.append((32009, profile_snapshot(user)))
    shop = _shop_info(user, 15, _stock_goods()[15], int(time.time()), {})
    before.append((20005, {'changed_shop_info': shop}))
    return {'result': 0, 'give_items': gains, 'cost_items': costs}, before, inventory_pushes(user)
