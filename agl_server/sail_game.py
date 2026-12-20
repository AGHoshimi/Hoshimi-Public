"""丝卡蒂船长的冒险远航. 事件收益暂存到开箱, 建筑收益独立结算."""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

SAIL_ACTIVITY = 182151
_COIN = 54021


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从等级, 建筑, 事件, 掉落及钓鱼档位生成同一期航海规则."""
    rules = read_client_data("""(function()
        local s=require('GameSetting')
        local function cfg(k) return s['activity_skadi_sea_'..k].value end
        local function coin(pair) assert(pair[1]==54021) return pair[2] end
        local data={levels={},buildings={},events={},fish={},shop={},gifts={},lottery={},
            interval=cfg('building_calculate_time')[1]*60,recover=cfg('be_out_num_recover_time')[1]*3600,
            maximum=cfg('be_out_num_max')[1],initial=cfg('be_out_num_initial')[1],count=#cfg('event_time'),
            finish=coin(cfg('be_out_end_reward')),dialog=coin(cfg('osiris_event_reward'))}
        local levels=require('SailGameIslandLevelCfg')
        local conditions=require('ConditionCfg')
        for _,id in ipairs(levels.get_id_list_by_activity_id[182151]) do
            local row=levels[id]
            local entry={level=row.level,building=0,times=0,cost=row.cost[1] and coin(row.cost[1]) or 0,
                items=row.reward_item_list}
            for _,condition in ipairs(row.unlock_level_need) do
                local rule=conditions[condition]
                if rule.type==2508 then entry.building=rule.params[1]
                elseif rule.type==2509 then entry.times=rule.params[1]
                else error('unknown sail condition') end
            end
            table.insert(data.levels,entry)
        end
        local buildings=require('SailGameBuildingCfg')
        for _,id in ipairs(buildings.get_id_list_by_activity_id[182151]) do
            local row=buildings[id]
            table.insert(data.buildings,{id=id,level=row.unlock_level_need,cost=coin(row.cost[1]),
                yield=coin(row.token_get[1]),items=row.reward_item_list})
        end
        local events=require('SailGameEventCfg')
        local stages=require('BattleSailGameStageCfg')
        local drops=require('DropCfg')
        for _,id in ipairs(events.all) do
            local row=events[id]
            if row.activity_id==182151 then
                local gain=0
                if row.type==1 then
                    local drop=drops[stages[row.stage_id].drop_lib_id].random_drop[1]
                    assert(drop[3]==100)
                    gain=coin(drop)
                end
                table.insert(data.events,{id=id,kind=row.type,weight=row.weight,stage=row.stage_id,gain=gain})
            end
        end
        local fish=require('ActivityPointRewardCfg')
        for _,id in ipairs(fish.get_id_list_by_activity_id[182151]) do
            table.insert(data.fish,{fish[id].need,coin(fish[id].reward_item_list[1])})
        end
        for _,row in ipairs(cfg('exchange_event_goods_pool')) do
            table.insert(data.shop,{row[1][1],row[1][2],coin(row[2])})
        end
        for _,pair in ipairs(cfg('gift_event_reward_pool')) do table.insert(data.gifts,coin(pair)) end
        for i,p in ipairs(cfg('gamble_event_win_probability')) do
            table.insert(data.lottery,{p,coin(cfg('gamble_event_win_reward')[i])})
        end
        return data
    end)()""")
    for field, key in (('levels', 'level'), ('buildings', 'id'), ('events', 'id')):
        rules[field] = {row[key]: row for row in rules[field]}
    return rules


def _open(activities: list, now: int) -> bool:
    """仅使用已排期的航海主活动."""
    return any(row['activity_id'] == SAIL_ACTIVITY and row['template'] == 215 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _uint(value) -> bool:
    """存档数值须能编码为协议无符号整数."""
    return type(value) is int and 0 <= value <= 0xffffffff


def _ids(values: list, allowed) -> bool:
    """检查编号归属和重复项, 不丢弃损坏记录."""
    return isinstance(values, list) and all(_uint(i) and i in allowed for i in values) and len(set(values)) == len(values)


def _event_valid(row: dict, status: int) -> bool:
    """校验事件类型对应的互斥字段, 只允许结算配置内的收益."""
    rules = _rules()
    if not isinstance(row, dict) or any(not _uint(row.get(k)) for k in ('id', 'gift', 'wins', 'coins')):
        return False
    cfg = rules['events'].get(row['id'])
    if not cfg or type(row.get('lost')) is not bool or not _ids(row.get('sold'), range(1, len(rules['shop'])+1)):
        return False
    kind, gift, wins, lost = cfg['kind'], row['gift'], row['wins'], row['lost']
    if kind == 5 and not 1 <= gift <= len(rules['gifts']) or kind != 5 and gift != 0:
        return False
    if row['sold'] and (kind != 4 or not status):
        return False
    if wins or lost:
        if (kind != 3 or not status or wins + lost > len(rules['lottery'])
                or status == 1 and (lost or wins == len(rules['lottery']))):
            return False
    amount = row['coins']
    if status != 99:
        return amount == 0
    if kind == 3:
        return amount == (0 if lost else sum(v for _, v in rules['lottery'][:wins]))
    if not amount:
        return True
    if kind == 2:
        return any(amount == value for _, value in rules['fish'])
    return (kind == 1 and amount == cfg['gain'] or kind == 5 and amount == rules['gifts'][gift-1]
            or kind == 6 and amount == rules['dialog'])


def _load(user: dict, now: int) -> dict:
    """恢复本次航程, 校验等级, 计时, 已领取任务和所有暂存事件."""
    rules = _rules()
    if 'sail_game' not in user:
        user['sail_game'] = dict(level=1, serial=0, completed=0, buildings={}, building_claims=[], level_claims=[],
                                 full=now+(rules['maximum']-rules['initial'])*rules['recover'], order=0, events=[])
    s = user['sail_game']
    if (not isinstance(s, dict) or any(not _uint(s.get(k)) for k in ('level', 'serial', 'completed', 'full', 'order'))
            or s['level'] not in rules['levels'] or s['completed'] > s['serial']
            or s['full'] > now + rules['maximum']*rules['recover']
            or not isinstance(s.get('buildings'), dict) or not isinstance(s.get('events'), list)):
        raise ValueError('航海存档无效')
    built = {i for i, row in rules['buildings'].items()
             if str(i) in s['buildings'] and row['level'] <= s['level']}
    if (len(built) != len(s['buildings']) or any(not _uint(t) or not 0 < t <= now for t in s['buildings'].values())
            or not _ids(s.get('building_claims'), built) or not _ids(s.get('level_claims'), range(2, s['level']+1))):
        raise ValueError('岛屿记录无效')
    for level in range(2, s['level']+1):
        if not _eligible(s, rules['levels'][level]):
            raise ValueError('岛屿前置条件无效')
    events, order = s['events'], s['order']
    if not events and not order:
        return s
    if (len(events) != rules['count'] or not 1 <= order <= len(events)+1 or s['completed'] >= s['serial']
            or any(not _event_valid(row, 99 if i < order else int(i == order)) for i, row in enumerate(events, 1))):
        raise ValueError('航程记录无效')
    return s


def _eligible(s: dict, level: dict) -> bool:
    """升级同时满足先决建筑和已完成航程数."""
    return s['completed'] >= level['times'] and (not level['building'] or str(level['building']) in s['buildings'])


def _buildings(s: dict) -> list:
    """68121 会替换整张建筑表, 始终按配置顺序发送全部已建项."""
    return [dict(building_id=i, last_yield_timestamp=s['buildings'][str(i)])
            for i in _rules()['buildings'] if str(i) in s['buildings']]


def _events(s: dict) -> list:
    """从已校验的事件快照还原在途奖励, 贸易货架, 翻牌结果与终点宝箱."""
    out = []
    rules = _rules()
    for i, row in enumerate(s['events'], 1):
        kind = rules['events'][row['id']]['kind']
        event = dict(event_order=i, event_id=row['id'], event_status=99 if i < s['order'] else int(i == s['order']))
        if row['coins']:
            event['event_reward'] = [dict(reward_id=_COIN, reward_num=row['coins'])]
        if kind == 3:
            event['sailing_event_gamble_result'] = [
                dict(gamble_order=j, gamble_result=2 if j <= row['wins'] else 1)
                for j in range(1, row['wins'] + row['lost'] + 1)]
        elif kind == 4:
            event['sailing_event_trade_commodity'] = [
                dict(commodity_order=j, currency_id=item, currency_num=num, commodity_id=_COIN,
                     commodity_num=gain, is_sell_out=int(j in row['sold']))
                for j, (item, num, gain) in enumerate(rules['shop'], 1)]
        elif kind == 5:
            gift = row['gift']
            event['sailing_event_gift'] = dict(gift_order=gift, gift_id=_COIN, gift_num=rules['gifts'][gift-1])
        out.append(event)
    if out:
        order = len(out)+1
        out.append(dict(event_id=0, event_order=order, event_status=int(order == s['order'])))
    return out


def _page(s: dict) -> dict:
    """生成出航次数及当前航程, 恢复时刻由客户端换算为剩余次数."""
    return dict(activity_id=SAIL_ACTIVITY, complete_sailing_time=s['completed'],
                sailing_info=dict(next_reach_max_times_timestamp=s['full'], event_list=_events(s)))


def sail_pushes(user: dict, activities: list) -> list:
    """登录恢复航程和岛屿, 损坏存档不覆盖也不下发."""
    now = int(time.time())
    if not _open(activities, now):
        return []
    try:
        s = _load(user, now)
    except ValueError:
        return []
    return [(68101, dict(**_page(s), island_info=dict(island_level=s['level'], buildings=_buildings(s),
                         building_reward_achive=s['building_claims'], island_reward_achive=s['level_claims'])))]


def _island(s: dict, cmd: int, req: dict, now: int) -> tuple:
    """只结算完整生产周期, 验证建造升级费用和两类独立的一次性奖励."""
    rules, costs, items, before = _rules(), [], [], []
    if cmd == 68102:
        ids = req.get('building_id', [])
        if not ids or not _ids(ids, rules['buildings']) or s['level'] == len(rules['levels']):
            raise ValueError('建筑列表无效或已满级')
        for key in ids:
            start = s['buildings'].get(str(key), now)
            n = (now-start)//rules['interval']
            if n <= 0:
                raise ValueError('建筑未产出')
            s['buildings'][str(key)] = start + n*rules['interval']
            items.append((_COIN, rules['buildings'][key]['yield']*n))
    elif cmd == 68106:
        key, oper = req.get('building_id', 0), req['oper_type']
        if oper == 1 and not key:
            row = rules['levels'].get(s['level']+1)
            if not row or not _eligible(s, row):
                raise ValueError('海域无法升级')
            s['level'] += 1
        elif oper == 2:
            row = rules['buildings'].get(key)
            if not row or row['level'] > s['level'] or str(key) in s['buildings']:
                raise ValueError('建筑不可建造')
            s['buildings'][str(key)] = now
        else:
            raise ValueError('岛屿操作无效')
        costs.append((_COIN, row['cost']))
    else:
        key, kind = req['award_id'], req['award_type']
        if kind == 1 and 2 <= key <= s['level']:
            row, claims = rules['levels'][key], s['level_claims']
        elif kind == 2 and str(key) in s['buildings']:
            row, claims = rules['buildings'][key], s['building_claims']
        else:
            raise ValueError('未完成探索任务')
        if key in claims:
            raise ValueError('已领取探索奖励')
        claims.append(key)
        items = row['items']
    if cmd == 68102 or cmd == 68106 and req['oper_type'] == 2:
        before.append((68121, dict(activity_id=SAIL_ACTIVITY, buildings=_buildings(s))))
    return costs, items, before


def _start(s: dict, now: int) -> None:
    """消耗一次出航次数, 按事件权重生成航程并固定礼物及航次编号."""
    rules = _rules()
    full = max(s['full'], now) + rules['recover']
    if s['events'] or full > now + rules['maximum']*rules['recover'] or s['serial'] == 0xffffffff:
        raise ValueError('已在航行中或次数不足')
    s.update(full=full, order=1, serial=s['serial']+1)
    pool = list(rules['events'].values())
    for event in random.choices(pool, weights=[r['weight'] for r in pool], k=rules['count']):
        gift = random.randint(1, len(rules['gifts'])) if event['kind'] == 5 else 0
        s['events'].append(dict(id=event['id'], gift=gift, coins=0, wins=0, lost=False, sold=[]))


def _trade(s: dict, user: dict) -> tuple:
    """检查整个航程待交易材料是否仍够用, 最终开箱才统一扣除."""
    costs, gain = {}, 0
    for row in s['events']:
        for index in row['sold']:
            item, count, coins = _rules()['shop'][index-1]
            costs[item] = costs.get(item, 0)+count
            gain += coins
    if costs:
        balances = build_currency_balances(user)
        if any(balances.get(i, user.get('materials', {}).get(str(i), 0)) < n for i, n in costs.items()):
            return None, 0
    return list(costs.items()), gain


def _operate(s: dict, user: dict, req: dict) -> None:
    """按当前格处理钓鱼, 翻牌, 贸易, 礼物和对话. 战斗胜利只能由战果结算."""
    rules = _rules()
    row = s['events'][s['order']-1]
    kind = rules['events'][row['id']]['kind']
    op, score = req.get('oper', 0), req.get('score', 0)
    if score and (kind != 2 or op):
        raise ValueError('该操作不能带钓鱼成绩')
    if op == 99:
        if kind == 3:
            row['coins'] = sum(amount for _, amount in rules['lottery'][:row['wins']])
    elif kind == 4 and 1 <= op <= len(rules['shop']) and op not in row['sold']:
        row['sold'].append(op)
        if _trade(s, user)[0] is None:
            raise ValueError('贸易材料不足')
        return
    elif op or kind in (1, 4):
        raise ValueError('事件操作无效')
    elif kind == 2:
        row['coins'] = next(amount for need, amount in reversed(rules['fish']) if score >= need)
    elif kind == 3:
        if random.randrange(100) < rules['lottery'][row['wins']][0]:
            row['wins'] += 1
            if row['wins'] < len(rules['lottery']):
                return
            row['coins'] = sum(value for _, value in rules['lottery'])
        else:
            row['lost'] = True
    elif kind == 5:
        row['coins'] = rules['gifts'][row['gift']-1]
    elif kind == 6:
        row['coins'] = rules['dialog']
    else:
        raise ValueError('未知航海事件')
    s['order'] += 1


def _event_page(s: dict) -> tuple:
    """事件列表变更先于回调送达, 以便客户端直接读取新格子."""
    return 68123, dict(activity_id=SAIL_ACTIVITY, sailing_info=_events(s))


def _voyage(s: dict, user: dict, cmd: int, req: dict, now: int) -> tuple:
    """处理出航, 放弃和开箱. 贸易材料变化导致结算失败时清空航程并返还一次机会."""
    rules, costs, items, before, result = _rules(), [], [], [], 0
    if cmd == 68104:
        _start(s, now)
    elif not s['events']:
        raise ValueError('没有进行中的航程')
    elif cmd == 68112:
        s.update(events=[], order=0)
    elif cmd != 68110 or req['event_order'] != s['order']:
        raise ValueError('航海事件序号无效')
    elif s['order'] <= len(s['events']):
        _operate(s, user, req)
        return [], [], [_event_page(s)], 0
    else:
        if req.get('oper') or req.get('score'):
            raise ValueError('终点操作无效')
        costs, gain = _trade(s, user)
        if costs is None:
            result, costs = 1, []
            s['full'] = max(now, s['full']-rules['recover'])
        else:
            gain += rules['finish'] + sum(row['coins'] for row in s['events'])
            items.append((_COIN, gain))
            s['completed'] += 1
            page = _event_page(s)
            page[1]['sailing_info'][-1].update(event_status=99,
                event_reward=[dict(reward_id=_COIN, reward_num=rules['finish'])])
            before.append(page)
        s.update(events=[], order=0)
    before.append((68125, _page(s)))
    return costs, items, before, result


def sail_request(user: dict, cmd: int, req: dict) -> tuple:
    """统一提交航程和库存, 先同步航海状态再触发客户端成功回调."""
    now = int(time.time())
    if req.get('activity_id') != SAIL_ACTIVITY or not _open(build_available_activities(), now):
        raise ValueError('远航活动未开放')
    s = _load(user, now)
    response = dict(result=0)
    if cmd in (68102, 68106, 68108):
        costs, items, before = _island(s, cmd, req, now)
    else:
        costs, items, before, response['result'] = _voyage(s, user, cmd, req, now)
    if costs:
        bill = [dict(id=i, num=n) for i, n in costs]
        spend_items(user, bill)
        if cmd == 68106:
            response['cost_item_list'] = bill
    if items:
        gains = give_items(user, [dict(id=i, num=n) for i, n in items])
        if cmd in (68102, 68108):
            response['reward_list'] = gains
    return response, before, inventory_pushes(user) if costs or items else []


def sail_battle(user: dict, common: dict) -> tuple:
    """类型 56 的目标是事件序号, 真实关卡由本次出航的事件决定."""
    now = int(time.time())
    if (common.get('activity_id', 0) not in (0, SAIL_ACTIVITY) or common.get('battle_times', 0) not in (0, 1)
            or not _open(build_available_activities(), now)):
        raise ValueError('远航战斗参数无效')
    s = _load(user, now)
    if common['dest'] != s['order'] or not 1 <= s['order'] <= len(s['events']):
        raise ValueError('远航战斗序号无效')
    cfg = _rules()['events'][s['events'][s['order']-1]['id']]
    if cfg['kind'] != 1:
        raise ValueError('当前事件并非战斗')
    return cfg['stage'], s['serial']


def finish_sail_battle(user: dict, battle: dict, win: bool) -> None:
    """核对航次和关卡后暂记战斗奖励, 失败推进但无奖励, 退出航程时一并丢弃."""
    stage, serial = sail_battle(user, battle['common'])
    if battle.get('sail_serial') != serial or battle['config']['id'] != stage:
        raise ValueError('航程已变更')
    s = user['sail_game']
    row = s['events'][s['order']-1]
    if win:
        row['coins'] = _rules()['events'][row['id']]['gain']
    s['order'] += 1


def sail_battle_pushes(user: dict) -> list:
    """战斗结算与重放同步最新事件, 已结束的航程不再重建."""
    if 'sail_game' not in user:
        return []
    try:
        s = _load(user, int(time.time()))
    except ValueError:
        return []
    return [_event_page(s)] if s['events'] else []
