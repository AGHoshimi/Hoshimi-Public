"""旧版多维变量的终端, 信标, 积分奖励和已存对局. 不复用新版进度."""

from functools import lru_cache
from datetime import datetime, timedelta, timezone
import time

from .battle_rewards import grant_rewards, inventory_pushes, spend_items
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .matrix_records import apply_matrix_report, valid_matrix_record, validate_matrix_team
from .matrix_shop import equip_matrix_item, equip_matrix_purchase, matrix_shop_items
from .matrix_adventure import adventure_phase
from .matrix_incident import apply_incident_option


_POINT_REWARD_TIERS = (
    (1, 0, ((28, 10), (34, 750))),
    (2, 0, ((28, 10), (34, 750))),
    (3, 0, ((28, 10), (34, 750))),
    (4, 0, ((28, 10), (34, 750))),
    (5, 0, ((28, 10), (34, 750), (1, 50))),
    (6, 0, ((28, 10), (34, 750))),
    (7, 0, ((28, 10), (34, 750))),
    (8, 0, ((28, 10), (34, 750))),
    (9, 0, ((28, 10), (34, 750))),
    (10, 0, ((28, 10), (34, 750), (1, 50))),
    (11, 0, ((28, 5), (34, 750))),
    (12, 0, ((28, 5), (34, 750))),
    (13, 0, ((28, 5), (34, 750))),
    (14, 0, ((28, 5), (34, 750), (1, 100))),
    (15, 0, ((34, 2000),)),
    (16, 0, ((34, 2000),)),
    (17, 0, ((34, 2000),)),
    (18, 11, ((34, 2000),)),
    (19, 21, ((34, 2000),)),
    (20, 31, ((34, 2000),)),
)


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """加载终端经验阈值, 各级费用, 积分和信标条件."""
    rows = read_client_data("""(function()
    local result={levels={},gifts={},ranks={},beacons={}}
    local levels=require('MatrixTerminalLevelCfg')
    for _,id in ipairs(levels.all) do
        local r=levels[id]
        table.insert(result.levels,{id=id,exp=r.exp,points=r.point,
            difficulties=r.difficulty_open_list,beacons=r.beacon_number})
    end
    local gifts=require('MatrixTerminalGiftCfg')
    for _,id in ipairs(gifts.all) do
        local r=gifts[id]
        table.insert(result.gifts,{id=id,level=r.limit_level,parent=r.pre_id,cost=r.cost})
    end
    local ranks=require('MatrixPointRankCfg')
    for _,id in ipairs(ranks.all) do
        table.insert(result.ranks,{id=id,points=ranks[id].point})
    end
    local beacons=require('MatrixBeaconCfg')
    for _,id in ipairs(beacons.all) do
        local key=beacons[id].new_condition
        local r=key~=0 and require('ConditionCfg')[key]
        table.insert(result.beacons,{id=id,kind=r and r.type or 0,need=r and r.params[1] or 0})
    end
    return result
end)()""")
    return {key: {row['id']: row for row in group} for key, group in rows.items()}


def _default_rewards() -> list:
    """按公开图鉴的 20 档表生成新账号积分奖励, 积分门槛仍读客户端配置."""
    ranks = _catalog()['ranks']
    if any(rank not in ranks for rank, _, _ in _POINT_REWARD_TIERS) or len(ranks) != len(_POINT_REWARD_TIERS):
        raise ValueError('旧版多维积分奖励档位与客户端配置不一致')
    return [dict(rank=rank, need_level=need_level, is_got_reward=0,
                 item_list=[dict(item_id=item_id, item_num=count) for item_id, count in items])
            for rank, need_level, items in _POINT_REWARD_TIERS]


def _monthly_period(now: int) -> tuple[int, int]:
    """计算北京时间每月 1 日 05:00 开始的积分奖励期次及下次刷新时间."""
    from .server_clock import refresh_hour

    local = datetime.fromtimestamp(now, timezone(timedelta(hours=8))) - timedelta(hours=refresh_hour())
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=refresh_hour())
    end = start.replace(year=start.year + int(start.month == 12), month=start.month % 12 + 1)
    return int(start.timestamp()), int(end.timestamp())


def _rewards(state: dict, now: int) -> list:
    """按自然月滚动积分奖励, 跨期重置领取状态并保留旧期审计记录."""
    has_start, has_stop = 'start_time' in state, 'stop_time' in state
    if has_start or has_stop:
        start, stop = state.get('start_time'), state.get('stop_time')
        if (not has_start or not has_stop or type(start) is not int or type(stop) is not int
                or not 0 <= start <= now < stop):
            return []
    period_start, _ = _monthly_period(now)
    rows = state.get('point_reward_list')
    previous = state.get('reward_period_start')
    if previous is not None and type(previous) is not int:
        return []
    if 'reward_history' in state and not isinstance(state['reward_history'], list):
        return []
    if type(previous) is int and previous != period_start:
        history = state.setdefault('reward_history', [])
        if rows:
            history.append(dict(period_start=previous, point_reward_list=rows))
        rows = None
    if rows is None or rows == []:
        rows = _default_rewards()
        state['point_reward_list'] = rows
    state['reward_period_start'] = period_start
    if not isinstance(rows, list) or not rows:
        return []
    seen = set()
    for r in rows:
        if not isinstance(r, dict) or any(type(r.get(k)) is not int for k in ('rank', 'is_got_reward', 'need_level')):
            return []
        if (r['rank'] in seen or r['rank'] not in _catalog()['ranks'] or r['is_got_reward'] not in (0, 1)
                or not 0 <= r['need_level'] <= len(_catalog()['levels'])
                or not isinstance(r.get('item_list'), list) or not r['item_list']):
            return []
        for item in r['item_list']:
            if not isinstance(item, dict) or any(type(item.get(k)) is not int or not 0 < item[k] < 1 << 32
                                                 for k in ('item_id', 'item_num')):
                return []
        seen.add(r['rank'])
    return rows


def _page(state: dict, rewards: list) -> tuple:
    """按 p48 专用物品字段投影旧版未开局页面, 只发送协议字段."""
    rows = [dict(rank=r['rank'], need_level=r['need_level'], is_got_reward=r['is_got_reward'],
                 item_list=[dict(item_id=i['item_id'], item_num=i['item_num']) for i in r['item_list']])
            for r in rewards]
    return 48003, {'user_matrix': dict(game_state=1, point_reward_list=rows,
        terminal={'gift_list': state.get('gift_list', [])},
        unlocked_beacon_id_list=state.get('unlocked_beacon_id_list', []))}


@lru_cache(maxsize=1)
def _run_ids() -> dict:
    """索引旧版角色和道具, 区分商店与有可解析关卡或机遇标题的事件."""
    groups = read_client_data("""(function()
        local tiers=require('MatrixTierCfg')
        local events=require('MatrixEventCfg')
        local chances=require('MatrixChanceCfg').get_id_list_by_title_id
        local stages=require('BattleMatrixStageCfg')
        local heroes=require('HeroStandardSystemCfg')
        local items=require('MatrixItemCfg')
        local affixes=require('ActivityAffixPoolCfg')
        local effects=require('MatrixEffectCfg')
        local result={tiers=tiers.all, floors={}, heroes={}, events=events.all, items={},
            affixes=affixes.all, multiples={}, evaluations=require('MatrixEvaluateCfg').all,
            targets={},shops={},kinds={},gifts={},beacons={},astrolabes={},equips={},ready={},
            refresh=require('GameSetting').matrix_shop_refresh_cost_item_list.value}
        for _,id in ipairs(heroes.all) do result.heroes[tostring(id)]=heroes[id].hero_id end
        for _,id in ipairs(affixes.all) do result.multiples[tostring(id)]=affixes[id].multiple end
        for index,id in ipairs(tiers.all) do
            local row=tiers[id]
            local choices={1000+row.tier,2000+row.tier}
            if row.level==5 or row.level==9 then table.insert(choices,11000+row.tier) end
            if row.level==10 then choices={tiers.all[index+1] and 9000+row.tier or 10001} end
            result.floors[tostring(id)]={level=row.level,choices=choices,score=row.level_reward,
                next=tiers.all[index+1] or 0}
        end
        for _,id in ipairs(items.all) do
            local item=items[id]
            result.items[tostring(id)]=item.matrix_item_type
            if item.matrix_item_type==1 and id<20000 then
                local hero=tostring(math.floor(item.params[1]/1000))
                result.astrolabes[hero]=result.astrolabes[hero] or {}
                table.insert(result.astrolabes[hero],id)
            elseif item.matrix_item_type==2 and id<30000 then
                table.insert(result.equips,id)
            end
        end
        for key in pairs(result.astrolabes) do
            local hero=tonumber(key)
            local standard=heroes[hero*100+1]
            if standard and standard.hero_id==hero and standard.skin_id>0 then
                table.insert(result.ready,{standard.id,standard.skin_id})
            end
        end
        table.sort(result.ready,function(a,b) return a[1]<b[1] end)
        for _,id in ipairs(events.all) do
            local kind=events[id].event_type
            result.kinds[tostring(id)]=kind
            if kind==11 then
                table.insert(result.shops,id)
            else
                local targets={}
                for _,title in ipairs(events[id].params) do
                    if kind==12 and chances[title] and #chances[title]>0 or kind~=12 and stages[title] then
                        table.insert(targets,title)
                    end
                end
                if #targets>0 then result.targets[tostring(id)]=targets end
            end
        end
        local function attributes(name,output)
            local cfg=require(name)
            for _,id in ipairs(cfg.all) do
                local values={}
                for _,key in ipairs(cfg[id].effect_id_list) do
                    local e=effects[key]
                    table.insert(values,e and e.action==1 and e.moment==1 and e.params or {0,0})
                end
                if #values>0 then output[tostring(id)]=values end
            end
        end
        attributes('MatrixTerminalGiftCfg',result.gifts)
        attributes('MatrixBeaconCfg',result.beacons)
        return result
    end)()""")
    result = {name: ({int(key): value for key, value in ids.items()} if isinstance(ids, dict) else
                     ids if name in ('equips', 'refresh', 'ready') else set(ids))
              for name, ids in groups.items()}
    incidents = sorted(key for key, kind in result['kinds'].items()
                       if kind == 12 and result['targets'].get(key))
    if incidents:
        for floor in result['floors'].values():
            # 本地规则在每区第 2/5/8 层加入首个可用复杂机遇.
            if floor.get('next') and floor['level'] % 3 == 2:
                floor['choices'].append(incidents[0])
    return result


@lru_cache(maxsize=1)
def _shop_prices() -> dict:
    """按旧版难度模板的客户端遍历顺序覆盖商品原价, 仅接受多维币."""
    rows = read_client_data("""(function()
        local cfg=require('MatrixPriceTemplateCfg')
        local result={}
        for template,ids in pairs(cfg.get_id_list_by_template_id) do
            for _,id in ipairs(ids) do
                local row=cfg[id]
                local price=row.price[1]
                table.insert(result,{template,row.matrix_item_id,price and price[1]==26 and price[2] or 0})
            end
        end
        return result
    end)()""")
    prices = {}
    for template, item, price in rows:
        prices.setdefault(template, {})[item] = price
    return prices


def _valid_terminal(state: dict) -> bool:
    """验证存档中的天赋等级和信标, 不以当前余额重新计算历史支出."""
    gifts = state.get('gift_list', [])
    beacons = state.get('unlocked_beacon_id_list', [])
    if not isinstance(gifts, list) or not isinstance(beacons, list):
        return False
    learned = set()
    for gift in gifts:
        if not valid_matrix_record('p48_pb', 'matrix_terminal_gift_net_rec', gift):
            return False
        rule = _catalog()['gifts'].get(gift['id'])
        if not rule or gift['id'] in learned or not 1 <= gift['level'] <= len(rule['cost']):
            return False
        learned.add(gift['id'])
    return (all(type(key) is int and key in _catalog()['beacons'] for key in beacons)
            and len(set(beacons)) == len(beacons))


def _run_pages(state: dict) -> list:
    """恢复可显示的局面和结算快照, 进行中与已结束的存档不可混用."""
    status = state.get('game_state', 1)
    if type(status) is not int or status not in (1, 2, 3, 4) or not _valid_terminal(state):
        return []
    page = _page(state, _rewards(state, int(time.time())))
    if status == 1:
        return [] if 'current_progress' in state or 'end_info' in state else [page]
    progress = state.get('current_progress')
    matrix = page[1]['user_matrix']
    matrix.update(game_state=status, current_progress=progress)
    if not valid_matrix_record('p48_pb', 'user_matrix_net_rec', matrix):
        return []
    ids = _run_ids()
    difficulty, phase = progress['difficulty'], progress['phase']
    heroes = progress.get('hero_list', [])
    selected = {ids['heroes'].get(hero['hero_id']) for hero in heroes}
    if (progress['tier_id'] not in ids['tiers'] or difficulty['difficulty'] not in (1, 2, 3)
            or not 1 <= len(heroes) <= 3 or len(selected) != len(heroes) or not all(selected)
            or any(not hero['max_health_point'] or hero['health_point'] > hero['max_health_point'] for hero in heroes)
            or difficulty['difficulty'] == 3 and any('entry_snapshot' not in hero for hero in heroes)
            or any(hero['weapon_servant'] and ids['items'].get(hero['weapon_servant']) != 3 for hero in heroes)
            or any(ids['items'].get(item) != kind for hero in heroes
                   for key, kind in (('astrolabe_list', 1), ('equip_list', 2)) for item in hero.get(key, []))
            or any(ids['items'].get(row['id']) != 5 for row in progress.get('artifact_list', []))
            or any(key not in _catalog()['beacons'] for key in progress.get('beacon_id_list', []))
            or any(key not in ids['affixes'] for key in difficulty.get('regular_affix_list', [])
                   + progress.get('custom_affix_id_list', []))):
        return []
    if status == 2:
        events = phase.get('event_id_list', [])
        rewards = phase.get('reward', {}).get('matrix_item_id_list', [])
        event = phase.get('event', {})
        if phase['phase_id'] == 2 and event.get('event_id') in ids['shops']:
            stock = event.get('params', [])
            if len(stock) < 2 or any(key and not matrix_shop_items().get(key, {}).get('shop') for key in stock[1:]):
                return []
        if ('end_info' in state or phase['phase_id'] not in (1, 2, 3)
                or phase['phase_id'] == 1 and (not events or not set(events) <= ids['events'])
                or phase['phase_id'] == 2 and phase.get('event', {}).get('event_id') not in ids['events']
                or phase['phase_id'] == 3 and (not rewards or any(key not in ids['items'] for key in rewards))):
            return []
        if phase['phase_id'] == 2 and ids['kinds'].get(event.get('event_id')) == 12:
            title = event.get('params')
            if not title or len(title) != 1 or title[0] not in ids['targets'].get(event['event_id'], []):
                return []
        return [page]
    result = state.get('end_info')
    if (not valid_matrix_record('p48_pb', 'matrix_game_end_net_rec', result)
            or not set(result.get('evaluate_id_list', [])) <= ids['evaluations']):
        return []
    return [page, (48005, {'end_info': result})]


def _empty_progress(record: dict) -> bool:
    """识别准备页必填消息解码后的全零占位, 保留任何已有的局内内容."""
    return all(_empty_progress(value) if isinstance(value, dict) else not value for value in record.values())


def _saved_state(user: dict) -> dict | None:
    """兼容旧终端、准备页及缺失阶段子结构的旧档, 读取时不修改来源."""
    state = user.get('matrix_legacy', {})
    if not isinstance(state, dict):
        return None
    if 'terminal' in state:
        state = state.copy()
        terminal = state.pop('terminal')
        if not valid_matrix_record('p48_pb', 'matrix_terminal_net_rec', terminal):
            return None
        state.setdefault('gift_list', terminal.get('gift_list', []))
    progress = state.get('current_progress')
    if (state.get('game_state') == 1 and valid_matrix_record('p48_pb', 'matrix_progress_net_rec', progress)
            and _empty_progress(progress)):
        state = dict(state)
        del state['current_progress']
    elif isinstance(progress, dict):
        phase = progress.get('phase')
        if isinstance(phase, dict) and ('event' not in phase or 'reward' not in phase):
            restored = {**adventure_phase(phase.get('phase_id', 0)), **phase}
            state = dict(state, current_progress=dict(progress, phase=restored))
    return state


def legacy_matrix_pushes(user: dict) -> list:
    """按选人页下发试用模板和两档难度, 再恢复月期奖励, 终端和当前局面."""
    state = _saved_state(user)
    before = ((state.get('reward_period_start'), bool(state.get('point_reward_list')))
              if isinstance(state, dict) else None)
    pages = _run_pages(state) if isinstance(state, dict) else []
    if not pages:
        return []
    now = int(time.time())
    if isinstance(state, dict):
        _rewards(state, now)
    after = (state.get('reward_period_start'), bool(state.get('point_reward_list'))) if isinstance(state, dict) else None
    if isinstance(state, dict) and after != before:
        user['matrix_legacy'] = state
    stop = _monthly_period(now)[1]
    ready = [dict(hero_standard_id=key, skin_id=skin) for key, skin in _run_ids()['ready']]
    difficulties = [dict(difficulty=level, price_template_id=level) for level in (1, 2)]
    system = dict(ready_hero_list=ready, difficulty_list=difficulties, next_refresh_timestamp=stop)
    return [(48001, {'matrix_system': system}), *pages]


def _attributes(progress: dict) -> dict:
    """保留旧档已下发属性, 按本局终端和信标补齐基础槽位及开局加成."""
    rows = progress.setdefault('attribute_list', [])
    values = {row['id']: row['value'] for row in rows}
    if len(values) != len(rows):
        raise ValueError('旧版多维属性重复')
    ids = _run_ids()
    defaults = {2: 3, 3: 3}
    effects = []
    for gift in progress['current_terminal'].get('gift_list', []):
        levels = ids['gifts'].get(gift['id'], [])
        if 1 <= gift['level'] <= len(levels):
            effects.append(levels[gift['level'] - 1])
    for key in progress.get('beacon_id_list', []):
        effects.extend(ids['beacons'].get(key, []))
    for key, value in effects:
        if key:
            defaults[key] = defaults.get(key, 0) + value
    for key in sorted(defaults.keys() - values.keys()):
        values[key] = defaults[key]
        rows.append(dict(id=key, value=defaults[key]))
    return values


def _enter_floor(progress: dict, tier: int) -> None:
    """本地路线在各区第 5 和 9 层增加商店选项, 末层进入首领战."""
    ids = _run_ids()
    choices = [event for event in ids['floors'][tier]['choices']
               if ids['targets'].get(event) or event in ids['shops']]
    if not choices:
        raise ValueError('旧版多维层级没有可用关卡')
    progress.update(tier_id=tier, phase=dict(**adventure_phase(1), event_id_list=choices))


def _reward_choices(progress: dict, kind: int, refresh: int = 0) -> list:
    """按层序轮换本队可用的神格或旧版刻印, 仅下发局内物品编号."""
    ids = _run_ids()
    pool = []
    if kind == 1:
        for hero in progress['hero_list']:
            standard = ids['heroes'][hero['hero_id']]
            equipped = hero.get('astrolabe_list', [])
            items = matrix_shop_items()
            suits = [items[key]['suit'] for key in equipped]
            pool.extend(item for item in ids['astrolabes'].get(standard, []) if suits.count(items[item]['suit']) < 3)
    else:
        pool = ids['equips']
    if not pool:
        return []
    offset = (ids['floors'][progress['tier_id']]['level'] - 1) * 3 + refresh
    return [pool[(offset + i) % len(pool)] for i in range(min(3, len(pool)))]


def _take_reward(progress: dict, params: list) -> None:
    """只允许选择当前候选之一或放弃本层奖励, 成功后立即切换到下一层."""
    reward = progress['phase']['reward']
    items = reward['matrix_item_id_list']
    if params:
        if len(params) != 3 or params[0] not in items:
            raise ValueError('旧版多维选奖无效')
        item, replace, standard = params
        equip_matrix_item(progress, _run_ids()['heroes'], item, standard, replace, _attributes(progress))
    elif reward.get('give_up_matrix_item_id'):
        raise ValueError('旧版多维放弃奖励配置不支持')
    tier = _run_ids()['floors'][progress['tier_id']]['next']
    if not tier:
        raise ValueError('旧版多维没有后续层级')
    _enter_floor(progress, tier)


def _battle_event(state: dict, common: dict) -> tuple:
    """核对正在进行的关卡与完整出战模板, 允许调序和空槽."""
    if not isinstance(state, dict) or state.get('game_state') != 2 or not _run_pages(state):
        raise ValueError('旧版多维对局无效')
    progress = state['current_progress']
    phase = progress['phase']
    event = phase.get('event', {})
    key = event.get('event_id')
    ids = _run_ids()
    kind = ids['kinds'].get(key)
    if (phase['phase_id'] != 2 or kind not in (1, 2, 9, 10) or event.get('params') != [common['dest']]
            or common['dest'] not in ids['targets'].get(key, []) or common.get('battle_times', 0) not in (0, 1)
            or progress['difficulty']['difficulty'] == 3):
        raise ValueError('旧版多维关卡或出战模板无效')
    validate_matrix_team(progress, common)
    return progress, kind


def bind_legacy_matrix_battle(user: dict, battle: dict) -> None:
    """在局内绑定场次, 结算时再核对关卡和层级, 防止放弃重开后旧战报生效."""
    state = _saved_state(user)
    progress, _ = _battle_event(state, battle['common'])
    user['matrix_legacy'] = state
    _attributes(progress)
    state['pending_battle'] = battle['id']
    battle['matrix_tier'] = progress['tier_id']


def _counter(state: dict, key: str, increase: int = 0) -> int:
    """校验存档计数, 旧档缺省值从零开始."""
    value = state.get(key, 0)
    if type(value) is not int or value < 0 or not 0 <= value + increase < 1 << 32:
        raise ValueError('旧版多维对局计数无效')
    return value + increase


def _restore_clear_counts(state: dict) -> None:
    """合并旧档分难度计数与累计值, 结算页的次数已包含本局, 只取较大值."""
    if state.get('game_state') in (3, 4):
        level = state['current_progress']['difficulty']['difficulty']
        key = f'clears_{level}'
        end = state['end_info']
        state[key] = max(_counter(state, key), _counter(end, 'difficulty_complete_times'))
        best = _counter(end, 'min_clear_time')
        time_key = f'best_seconds_{level}'
        previous = _counter(state, time_key)
        if best and (not previous or best < previous):
            state[time_key] = best
    hard = max(_counter(state, 'clears_2'), _counter(state, 'hard_success_times'))
    total = _counter(state, 'clears_1', hard + _counter(state, 'clears_3'))
    if hard:
        state['clears_2'] = state['hard_success_times'] = hard
    if total:
        state['success_times'] = max(total, _counter(state, 'success_times'))


def _finish_run(state: dict, cleared: bool) -> None:
    """按难度保存通关次数, 仅完整通关更新最快时间和单局最高分队伍."""
    level = state['current_progress']['difficulty']['difficulty']
    _restore_clear_counts(state)
    count_key, time_key = f'clears_{level}', f'best_seconds_{level}'
    count, best = _counter(state, count_key, int(cleared)), _counter(state, time_key)
    seconds = _counter(state, 'run_seconds')
    if cleared:
        state[count_key] = count
        if state.get('run_history_incomplete') is not True:
            best = min(best, seconds) if best else seconds
            state[time_key] = best
            score = _counter(state, 'run_score')
            if score > state.get('rank_best', {}).get('score', 0):
                heroes = [hero['hero_id'] for hero in state['current_progress']['hero_list']]
                state['rank_best'] = dict(score=score, difficulty=level, clear_time=seconds, heroes=heroes)
        state['success_times'] = _counter(state, 'success_times', 1)
        if level == 2:
            state['hard_success_times'] = _counter(state, 'hard_success_times', 1)
    state.pop('pending_battle', None)
    state.pop('run_history_incomplete', None)
    state['game_state'] = 3 if cleared else 4
    state['end_info'] = dict(clear_time=seconds, difficulty_complete_times=count, score=_counter(state, 'run_score'))
    if best:
        state['end_info']['min_clear_time'] = best


def settle_legacy_matrix_battle(user: dict, battle: dict, result: int, info: dict) -> list:
    """仅胜利时累计本层分数, 普通战进入选奖, 首领跨区或结束本局."""
    state = _saved_state(user)
    progress, kind = _battle_event(state, battle['common'])
    if state.get('pending_battle') != battle['id'] or battle.get('matrix_tier') != progress['tier_id']:
        raise ValueError('旧版多维战斗状态已改变')
    user['matrix_legacy'] = state
    del state['pending_battle']
    if result != 1:
        return []
    ids = _run_ids()
    apply_matrix_report(progress, info, ids['heroes'])
    floor = ids['floors'][progress['tier_id']]
    difficulty = progress['difficulty']
    affixes = difficulty.get('regular_affix_list', []) + progress.get('custom_affix_id_list', [])
    bonus = _attributes(progress).get(17, 0) + sum(ids['multiples'][key] for key in affixes)
    score = floor['score'][difficulty['difficulty'] - 1] * (1000 + bonus) // 1000
    duration = info.get('2', 0)
    if type(duration) is not int or not 0 <= duration < 1 << 32 or score < 0:
        raise ValueError('旧版多维用时或分数无效')
    state['run_seconds'] = _counter(state, 'run_seconds', duration // 1000)
    state['run_score'] = _counter(state, 'run_score', score)
    choices = _reward_choices(progress, kind) if kind in (1, 2) else []
    if not floor['next']:
        _finish_run(state, True)
    elif choices:
        progress['phase'] = adventure_phase(3, items=choices)
    else:
        _enter_floor(progress, floor['next'])
    pages = _run_pages(state)
    if not pages:
        raise ValueError('旧版多维战后进度无效')
    return pages


def _select_event(progress: dict, params: list) -> None:
    """按本层序号轮换可用关卡或机遇标题, 不覆盖未结算的事件及奖励."""
    phase = progress['phase']
    choices = phase.get('event_id_list', [])
    event = phase.get('event', {})
    reward = phase.get('reward', {})
    if (phase['phase_id'] != 1 or event.get('event_id') or event.get('params')
            or reward.get('matrix_item_id_list') or reward.get('give_up_matrix_item_id')
            or not isinstance(params, list) or len(params) != 1 or params[0] not in choices
            or len(set(choices)) != len(choices)):
        raise ValueError('旧版多维事件选择无效')
    ids = _run_ids()
    if params[0] in ids['shops']:
        progress['phase'] = adventure_phase(2, params[0], _shop_stock(progress, 0))
        return
    targets = ids['targets'].get(params[0])
    if not targets:
        raise ValueError('旧版多维事件没有可用关卡或机遇')
    level = ids['floors'][progress['tier_id']]['level']
    target = targets[(level - 1) % len(targets)] if ids['kinds'][params[0]] in (1, 2) else targets[0]
    progress['phase'] = adventure_phase(2, params[0], [target])


def _shop_stock(progress: dict, refresh: int) -> list:
    """本地商店按层和刷新次数轮换神格与刻印, 已售货位保留为零."""
    stock = [refresh]
    for kind in (1, 2):
        stock.extend(_reward_choices(progress, kind, refresh))
    if len(stock) == 1 or any(not matrix_shop_items()[item]['shop'] for item in stock[1:]):
        raise ValueError('旧版多维商店没有可用库存')
    return stock


def _refresh_shop(progress: dict, attributes: dict) -> int:
    """按本局上限和免费次数刷新, 付费次数超过价目表时沿用末档."""
    event = progress['phase']['event']
    count = event['params'][0]
    free = attributes.get(10, 0)
    if not 0 <= count < attributes.get(9, 0) or free < 0:
        raise ValueError('旧版多维商店刷新次数无效')
    cost = 0
    if count >= free:
        prices = _run_ids()['refresh']
        if not prices:
            raise ValueError('旧版多维商店刷新费用缺失')
        currency, cost = prices[min(count - free, len(prices) - 1)]
        if currency != 26 or cost <= 0:
            raise ValueError('旧版多维商店刷新费用无效')
    event['params'] = _shop_stock(progress, count + 1)
    return cost


def _shop_request(user: dict, progress: dict, params: list, attributes: dict) -> list:
    """按客户端参数离店, 刷新或购买, 仅实际消耗多维币后推送库存."""
    phase = progress['phase']
    reward = phase.get('reward', {})
    rules = _run_ids()
    if (phase.get('event_id_list') or phase['event']['event_id'] not in rules['shops']
            or reward.get('matrix_item_id_list') or reward.get('give_up_matrix_item_id')
            or not isinstance(params, list) or any(type(value) is not int for value in params)):
        raise ValueError('旧版多维商店操作无效')
    if params == [0]:
        tier = rules['floors'][progress['tier_id']]['next']
        if not tier:
            raise ValueError('旧版多维商店没有后续层级')
        _enter_floor(progress, tier)
        return []
    if params == [1]:
        cost = _refresh_shop(progress, attributes)
    elif len(params) == 4 and params[0] == 2:
        template = progress['difficulty'].get('price_template_id', 0)
        prices = _shop_prices().get(template)
        if template and prices is None:
            raise ValueError('旧版多维商店价格模板无效')
        cost = equip_matrix_purchase(progress, params, rules['heroes'], build_currency_balances(user)[26], prices)
    else:
        raise ValueError('旧版多维商店操作无效')
    if not cost:
        return []
    spend_items(user, [{'id': 26, 'num': cost}])
    return inventory_pushes(user)


def _gifts(rows: list, terminal: dict) -> list:
    """整套替换天赋, 先核对所有等级, 再按整套选择校验前置和总费用."""
    chosen = {r['id']: r['level'] for r in rows}
    if len(chosen) != len(rows):
        raise ValueError('多维终端天赋重复')
    cost = 0
    for key, level in chosen.items():
        rule = _catalog()['gifts'].get(key)
        if (not rule or not 1 <= level <= len(rule['cost']) or rule['level'] > terminal['id']
                or rule['parent'] and rule['parent'] not in chosen):
            raise ValueError('多维终端天赋等级或前置条件无效')
        cost += sum(rule['cost'][:level])
    if cost > terminal['points']:
        raise ValueError('多维终端点数不足')
    return [dict(id=key, level=chosen[key]) for key in sorted(chosen)]


def _terminal(experience: int) -> dict:
    """按终端经验查找当前开放的难度, 信标槽位和可用点数."""
    return max((row for row in _catalog()['levels'].values() if row['exp'] <= max(0, experience)),
               key=lambda row: row['exp'])


def _start_run(state: dict, req: dict, terminal: dict) -> list:
    """按终端等级和通关记录校验难度及信标, 固定本局终端配置."""
    from copy import deepcopy

    level = req['difficulty']
    team = req.get('hero_id_list', [])
    beacons = req.get('beacon_id_list', [])
    if (state.get('game_state', 1) != 1 or 'end_info' in state or 'current_progress' in state
            or not _valid_terminal(state) or level not in (1, 2) or level not in terminal['difficulties']
            or level == 2 and not _counter(state, 'success_times')
            or len(beacons) > terminal['beacons'] or level not in _shop_prices()
            or not 1 <= len(team) <= 3 or req.get('custom_affix_id_list')
            or len(set(beacons)) != len(beacons) or not set(beacons) <= set(state.get('unlocked_beacon_id_list', []))):
        raise ValueError('旧版多维开局条件无效')
    ids = _run_ids()
    bases = {ids['heroes'].get(key) for key in team}
    if not ids['tiers'] or not all(bases) or len(bases) != len(team):
        raise ValueError('旧版多维角色或事件无效')
    heroes = [dict(hero_id=key, health_point=1000, max_health_point=1000, weapon_servant=0,
                   total_damage=0, total_heal=0, total_injured=0) for key in team]
    progress = dict(hero_list=heroes, difficulty=dict(difficulty=level, price_template_id=level),
                    beacon_id_list=list(beacons), current_terminal=dict(gift_list=deepcopy(state.get('gift_list', []))))
    _attributes(progress)
    _enter_floor(progress, min(ids['tiers']))
    pending = dict(state, game_state=2, current_progress=progress, run_score=0, run_seconds=0)
    pages = _run_pages(pending)
    if not pages:
        raise ValueError('旧版多维初始进度无效')
    state.update(pending)
    state.pop('pending_battle', None)
    state.pop('run_history_incomplete', None)
    return pages


def legacy_matrix_request(user: dict, command: int, req: dict) -> tuple:
    """开局, 选点, 选奖或购买后先推送可恢复的完整局面."""
    state = _saved_state(user)
    if not isinstance(state, dict) or type(state.get('game_state', 1)) is not int:
        raise ValueError('旧版多维变量存档无效')
    user['matrix_legacy'] = state
    status = state.get('game_state', 1)
    if status == 1 and command in (48012, 48018):
        _restore_clear_counts(state)
    if command == 48012:
        terminal = _terminal(build_currency_balances(user)[34])
        return {'result': 0}, _start_run(state, req, terminal), []
    if command == 48010:
        pages = _run_pages(state) if status == 2 else []
        if not pages:
            raise ValueError('旧版多维对局状态无效')
        progress = state['current_progress']
        if progress['phase']['phase_id'] == 3:
            _take_reward(progress, req.get('params', []))
            return {'result': 0}, pages, []
        attributes = _attributes(progress)
        if progress['phase']['phase_id'] == 2:
            event = progress['phase'].get('event', {})
            if _run_ids()['kinds'].get(event.get('event_id')) == 12:
                title, params = event.get('params', []), req.get('params', [])
                if len(title) != 1 or not isinstance(params, list) or len(params) != 1:
                    raise ValueError('旧版多维机遇选项无效')
                before = build_currency_balances(user).get(26, 0)
                apply_incident_option(progress, user, 'legacy', event['event_id'], title[0], params[0])
                after = build_currency_balances(user).get(26, 0)
                tier = _run_ids()['floors'][progress['tier_id']]['next']
                if not tier:
                    raise ValueError('旧版多维机遇没有后续层级')
                _enter_floor(progress, tier)
                pages = _run_pages(state)
                if not pages:
                    raise ValueError('旧版多维机遇进度无效')
                pushes = inventory_pushes(user) if before != after else []
                return {'result': 0}, pages, pushes
            after = _shop_request(user, progress, req.get('params', []), attributes)
            return {'result': 0}, pages, after
        _select_event(progress, req.get('params', []))
        return {'result': 0}, pages, []
    if command in (48020, 48024):
        allowed = (2,) if command == 48024 else (3, 4)
        if status not in allowed or not _run_pages(state):
            raise ValueError('旧版多维变量对局状态无效')
        if command == 48024:
            _finish_run(state, False)
        else:
            _restore_clear_counts(state)
            state['game_state'] = 1
            del state['current_progress'], state['end_info']
            for key in ('run_score', 'run_seconds', 'pending_battle', 'run_history_incomplete'):
                state.pop(key, None)
        pages = _run_pages(state)
        if not pages:
            raise ValueError('旧版多维结束信息无效')
        return {'result': 0}, pages, []
    if status != 1 or not _valid_terminal(state):
        raise ValueError('当前旧版多维变量进度不支持修改')
    cfg = _catalog()
    balances = build_currency_balances(user)
    terminal = _terminal(balances[34])
    rows = _rewards(state, int(time.time()))
    after = []
    if command == 48022:
        state['gift_list'] = _gifts(req['gift_list'], terminal)
    elif command == 48018:
        key = req['beacon_id']
        rule = cfg['beacons'].get(key)
        unlocked = state.setdefault('unlocked_beacon_id_list', [])
        progress = {0: 0, 2003: state.get('success_times', 0), 2004: state.get('hard_success_times', 0),
                    2005: terminal['id']}
        value = progress.get(rule['kind']) if rule else None
        if type(value) is not int or value < rule['need'] or key in unlocked:
            raise ValueError('多维信标条件不足或已解锁')
        unlocked.append(key)
    elif command in (48014, 48016):
        ids = [req['rank']] if command == 48014 else req['rank_list']
        by_rank = {r['rank']: r for r in rows}
        if (not ids or len(set(ids)) != len(ids) or any(
                i not in by_rank or by_rank[i]['is_got_reward'] or by_rank[i]['need_level'] > terminal['id']
                or cfg['ranks'][i]['points'] > balances[29] for i in ids)):
            raise ValueError('旧版多维变量积分奖励无效或已领取')
        gains = [dict(id=item['item_id'], num=item['item_num']) for i in ids for item in by_rank[i]['item_list']]
        grant_rewards(user, gains)
        for i in ids:
            by_rank[i]['is_got_reward'] = 1
        after = inventory_pushes(user)
    else:
        raise ValueError('未知旧版多维变量请求')
    return {'result': 0}, [_page(state, rows)], after
