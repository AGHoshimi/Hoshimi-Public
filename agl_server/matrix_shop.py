"""多维商店共用的货位, 价格和装备规则."""

from functools import lru_cache

from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def matrix_shop_items() -> dict:
    """索引多维道具类型, 局内币价格和神格套系, 不缓存对局库存."""
    items = read_client_data("""(function()
        local result={}
        local items=require('MatrixItemCfg')
        for _,id in ipairs(items.all) do
            local item=items[id]
            local price=item.price[1]
            local shop=type(price)=='table'
            result[tostring(id)]={kind=item.matrix_item_type,shop=shop,
                cost=shop and price[1]==26 and price[2] or 0,
                suit=item.matrix_item_type==1 and item.params[1] or 0}
        end
        return result
    end)()""")
    return {int(key): row for key, row in items.items()}


def buy_matrix_equipment(progress: dict, params: list, standards: dict) -> None:
    """活动和策略多维只使用当前对局的唯一局内币余额."""
    coins = [row for row in progress.get('stackable_item_list', []) if row['stackable_item_type'] == 1]
    if len(coins) != 1:
        raise ValueError('多维局内币无效')
    cost = equip_matrix_purchase(progress, params, standards, coins[0]['stackable_item_num'])
    coins[0]['stackable_item_num'] -= cost


def equip_matrix_purchase(progress: dict, params: list, standards: dict, balance: int, prices: dict | None = None) -> int:
    """按原货位和模板价校验余额, 装备刻印或神格后返回应扣金额."""
    event = progress['phase']['event']
    stock = event['params']
    _, index, standard, replace = params
    items = matrix_shop_items()
    if not 1 <= index < len(stock):
        raise ValueError('多维商店货位无效')
    item = stock[index]
    cfg = items.get(item, {})
    price = (prices or {}).get(item, cfg.get('cost', 0))
    if price <= 0:
        raise ValueError('多维商品价格无效')
    attributes = _attributes(progress)
    discount = attributes.get(11, 1) if index == 1 else 0
    if not 0 <= discount <= 1000:
        raise ValueError('多维商店折扣无效')
    cost = price * (1000 - discount) // 1000
    if balance < cost:
        raise ValueError('多维局内币不足')
    equip_matrix_item(progress, standards, item, standard, replace, attributes)
    stock[index] = 0
    return cost


def _attributes(progress: dict) -> dict:
    """按属性编号读取单一容量与折扣, 拒绝冲突的存档."""
    rows = progress.get('attribute_list', [])
    values = {row['id']: row['value'] for row in rows}
    if len(values) != len(rows):
        raise ValueError('多维属性重复')
    return values


def equip_matrix_item(progress: dict, standards: dict, item: int, standard: int, replace: int,
                      attributes: dict | None = None) -> None:
    """商店和战斗奖励共用神格归属, 容量与替换目标检查."""
    items = matrix_shop_items()
    cfg = items.get(item, {})
    hero = next((row for row in progress['hero_list'] if row['hero_id'] == standard), None)
    if not hero or cfg.get('kind') not in (1, 2):
        raise ValueError('多维装备或目标角色无效')
    if attributes is None:
        attributes = _attributes(progress)
    astrolabe = cfg['kind'] == 1
    field = 'astrolabe_list' if astrolabe else 'equip_list'
    equipped = hero.get(field, [])
    limit = attributes.get(3 if astrolabe else 2, 0)
    if (limit <= 0 or len(equipped) > limit or (len(equipped) == limit) != bool(replace)
            or replace and replace not in equipped):
        raise ValueError('多维装备容量或替换目标无效')
    if astrolabe:
        suit = cfg['suit']
        if (suit // 1000 != standards.get(standard)
                or sum(items[key]['suit'] == suit for key in equipped) >= 3
                or replace and items[replace]['suit'] == suit):
            raise ValueError('多维神格归属或等级无效')
    if replace:
        equipped[equipped.index(replace)] = item
    else:
        hero[field] = [*equipped, item]
