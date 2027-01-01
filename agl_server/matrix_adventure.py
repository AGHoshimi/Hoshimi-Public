"""活动和策略多维共用的局内道具, 战斗绑定及结算."""

from functools import lru_cache

from .gameplay_protocol import read_client_data
from .matrix_records import apply_matrix_report, validate_matrix_team
from .matrix_shop import buy_matrix_equipment, equip_matrix_item, matrix_shop_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按模板读取开局属性和货币, 复用相同角色或刻印配置的活动共用道具池."""
    return read_client_data("""(function()
        local result={initial={},pools={},refresh=require('GameSetting').matrix_shop_refresh_cost_item_list.value}
        local templates=require('ActivityMatrixInitEffectTemplateCfg')
        local effects=require('MatrixEffectCfg')
        for _,key in ipairs(templates.all) do
            local stats={coins=0,attributes={}}
            for _,id in ipairs(templates[key].effect_list) do
                local effect=effects[id]
                if effect and effect.moment==1 then
                    local args=effect.params
                    if effect.action==1 then
                        local field=tostring(args[1])
                        stats.attributes[field]=(stats.attributes[field] or 0)+args[2]
                    elseif effect.action==7 and args[1][1]==26 then
                        stats.coins=stats.coins+args[1][2]
                    end
                end
            end
            result.initial[tostring(key)]=stats
        end
        local items=require('MatrixItemCfg')
        for _,group in ipairs({0,2,3,4,5,6,7}) do
            local pool={astrolabes={},equips={}}
            local astroGroup=group==4 and 3 or group
            local equipGroup=(group==3 or group==4) and 2 or group
            local currency=items[group==0 and 40001 or astroGroup*100000+40101]
            if currency and currency.matrix_item_type==4 and currency.params[1][1]==26 then
                pool.coins=currency.params[1][2]
            end
            for _,id in ipairs(items.all) do
                local row=items[id]
                local prefix=math.floor(id/100000)
                if row.matrix_item_type==1 and prefix==astroGroup then
                    local hero=tostring(math.floor(row.params[1]/1000))
                    pool.astrolabes[hero]=pool.astrolabes[hero] or {}
                    table.insert(pool.astrolabes[hero],id)
                elseif row.matrix_item_type==2 and prefix==equipGroup then
                    table.insert(pool.equips,id)
                end
            end
            if #pool.equips>0 then result.pools[tostring(group)]=pool end
        end
        return result
    end)()""")


def adventure_initial(template: int) -> dict:
    """将开局效果写入独立的局内属性和余额, 每个新局只初始化一次."""
    cfg = _catalog()['initial'][str(template)]
    stats = sorted((int(k), v) for k, v in cfg['attributes'].items())
    return dict(attribute_list=[dict(id=k, value=v) for k, v in stats],
                stackable_item_list=[dict(stackable_item_type=1, stackable_item_num=cfg['coins'])])


def adventure_phase(phase: int, event: int = 0, params: list | None = None, items: list | None = None) -> dict:
    """保留客户端重进阶段时需要的空事件与奖励结构."""
    return dict(phase_id=phase, event=dict(event_id=event, params=params or []),
                reward=dict(matrix_item_id_list=items or [], give_up_matrix_item_id=0))


def _coins(progress: dict) -> dict:
    """只读写本局唯一的宝藏币记录, 兼容旧档未初始化余额."""
    rows = progress.setdefault('stackable_item_list', [])
    coins = [row for row in rows if row['stackable_item_type'] == 1]
    if len(coins) > 1:
        raise ValueError('多维局内币重复')
    if coins:
        return coins[0]
    rows.append(dict(stackable_item_type=1, stackable_item_num=0))
    return rows[-1]


def _choices(progress: dict, standards: dict, group: int, kind: int, level: int, refresh: int = 0) -> list:
    """按层和刷新次数轮换本队神格或刻印, 略过已满级的神格套系."""
    pool = _catalog()['pools'][str(group)]
    if kind == 1:
        items = matrix_shop_items()
        candidates = []
        for hero in progress['hero_list']:
            base = standards[hero['hero_id']]
            suits = [items[key]['suit'] for key in hero.get('astrolabe_list', [])]
            candidates.extend(key for key in pool['astrolabes'].get(str(base), [])
                              if suits.count(items[key]['suit']) < 3)
    else:
        candidates = pool['equips']
    offset = (level - 1) * 3 + refresh
    return [candidates[(offset + i) % len(candidates)] for i in range(min(3, len(candidates)))]


def adventure_stock(progress: dict, standards: dict, group: int, level: int, count: int = 0) -> list:
    """商店参数首位为刷新次数, 随后是保持购买索引的商品编号."""
    stock = [count]
    for kind in (1, 2):
        stock.extend(_choices(progress, standards, group, kind, level, count))
    if len(stock) == 1:
        raise ValueError('多维商店无可用商品')
    return stock


def adventure_shop(progress: dict, standards: dict, group: int, level: int, params: list) -> bool:
    """处理离店, 刷新或购买, 只有离店时才推进层级."""
    if params == [0]:
        return True
    if len(params) == 4 and params[0] == 2:
        buy_matrix_equipment(progress, params, standards)
        return False
    if params != [1]:
        raise ValueError('多维商店操作无效')
    event = progress['phase']['event']
    count = event['params'][0]
    stats = {row['id']: row['value'] for row in progress.get('attribute_list', [])}
    free = stats.get(10, 0)
    if len(stats) != len(progress.get('attribute_list', [])) or free < 0 or count >= stats.get(9, 0):
        raise ValueError('多维商店刷新次数无效')
    if count >= free:
        prices = _catalog()['refresh']
        if not prices:
            raise ValueError('多维刷新费用缺失')
        currency, cost = prices[min(count - free, len(prices) - 1)]
        coins = _coins(progress)
        if currency != 26 or not 0 < cost <= coins['stackable_item_num']:
            raise ValueError('多维刷新费用无效或余额不足')
        coins['stackable_item_num'] -= cost
    event['params'] = adventure_stock(progress, standards, group, level, count + 1)
    return False


def take_adventure_reward(progress: dict, standards: dict, params: list) -> None:
    """仅接受已下发的候选及有效替换目标, 空参数放弃无额外补偿的奖励."""
    reward = progress['phase']['reward']
    if not params and not reward.get('give_up_matrix_item_id'):
        return
    if len(params) != 3 or params[0] not in reward.get('matrix_item_id_list', []):
        raise ValueError('多维选奖无效')
    item, replace, standard = params
    equip_matrix_item(progress, standards, item, standard, replace)


def _battle(user: dict, common: dict) -> tuple:
    """按战斗类型读取排期内的对局, 校验本层节点, 关卡和出战队伍."""
    if common['type'] == 31:
        from .activity_matrix import activity_matrix_battle
        context = activity_matrix_battle(user, common)
    else:
        from .strategy_matrix import strategy_matrix_battle
        context = strategy_matrix_battle(user, common)
    state, progress, standards, group, floor, kind = context
    phase = progress['phase']
    if (phase['phase_id'] != 2 or kind not in (1, 2, 5, 9, 10) or common.get('battle_times', 0) not in (0, 1)
            or phase['event'].get('params') != [common['dest']] or phase.get('reward', {}).get('matrix_item_id_list')):
        raise ValueError('多维战斗阶段或关卡无效')
    validate_matrix_team(progress, common)
    return context


def bind_adventure_battle(user: dict, battle: dict) -> None:
    """绑定场次与层级, 重开后旧战报失效."""
    state, progress, *_ = _battle(user, battle['common'])
    state['pending_battle'] = battle['id']
    battle['matrix_tier'] = progress['tier_id']


def _increase(row: dict, key: str, amount: int) -> int:
    """校验并增加局内计数, 防止异常旧档或战报溢出协议整数."""
    previous = row.get(key, 0)
    if type(previous) is not int or previous < 0 or amount < 0 or previous + amount >= 1 << 32:
        raise ValueError('多维计数无效')
    if amount:
        row[key] = previous + amount
    return previous + amount


def finish_adventure(state: dict, *, activity: bool, cleared: bool) -> dict:
    """通关和放弃都展示本局战绩, 只有通关才累计积分和次数, 缺失历史时保留最快纪录."""
    matrix = state if activity else state['matrix']
    best = state if activity else matrix['best_performance']
    seconds = _increase(state, 'run_seconds', 0)
    score = _increase(state, 'run_score', 0) if activity else 0
    count = _increase(best, 'success_times', int(cleared))
    previous = best.get('min_clear_time', 0)
    if type(previous) is not int or not 0 <= previous < 1 << 32:
        raise ValueError('多维最短用时无效')
    if cleared:
        if score:
            _increase(state, 'point', score)
        if state.get('run_history_incomplete') is not True:
            best['min_clear_time'] = min(previous, seconds) if previous else seconds
    end = dict(activity_id=state['activity_id'], item_list=[], clear_time=seconds, point=score, success_times=count)
    if 'min_clear_time' in best:
        end['min_clear_time'] = best['min_clear_time']
    state.pop('pending_battle', None)
    state.pop('run_history_incomplete', None)
    matrix['game_state'] = 3 if cleared else 4
    state['end_info'] = end
    return end


def confirm_adventure(state: dict, matrix: dict) -> None:
    """确认终局后清理本局数据, 保留活动成绩与领奖记录."""
    matrix['game_state'] = 1
    del matrix['progress'], state['end_info']
    for key in ('run_score', 'run_seconds', 'pending_battle', 'run_history_incomplete'):
        state.pop(key, None)


def settle_adventure_battle(user: dict, battle: dict, result: int, info: dict) -> list:
    """胜利后推进局面并结算本地战报, 断点前的用时缺失时不刷新历史最佳."""
    common = battle['common']
    state, progress, standards, group, floor, kind = _battle(user, common)
    if state.get('pending_battle') != battle['id'] or battle.get('matrix_tier') != progress['tier_id']:
        raise ValueError('多维战斗状态已改变')
    del state['pending_battle']
    if result != 1:
        return []
    apply_matrix_report(progress, info, standards)
    duration = info.get('2', 0)
    if type(duration) is not int or not 0 <= duration < 1 << 32:
        raise ValueError('多维战斗用时无效')
    _increase(state, 'run_seconds', duration // 1000)
    if kind == 5:
        _increase(_coins(progress), 'stackable_item_num', _catalog()['pools'][str(group)]['coins'])
    choices = _choices(progress, standards, group, kind, floor['level']) if kind in (1, 2) else []
    if common['type'] == 31:
        from .activity_matrix import activity_matrix_score, enter_activity_floor
        _increase(state, 'run_score', activity_matrix_score(progress, floor))
    else:
        from .strategy_matrix import advance_strategy_floor
    if not floor['next']:
        finish_adventure(state, activity=common['type'] == 31, cleared=True)
    elif choices:
        progress['phase'] = adventure_phase(3, items=choices)
    elif common['type'] == 31:
        enter_activity_floor(progress, floor['next'])
    else:
        advance_strategy_floor(progress, floor['next'])
    if common['type'] == 31:
        from .activity_matrix import activity_matrix_pages
        return activity_matrix_pages(state)
    from .strategy_matrix import strategy_matrix_pages
    return strategy_matrix_pages(state)
