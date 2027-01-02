"""迷失者剧场的开局, 选点, 战斗, 局内物品, 结算和积分领奖."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .matrix_records import valid_matrix_record
from .matrix_adventure import (
    adventure_initial, adventure_phase, adventure_shop, adventure_stock, confirm_adventure,
    finish_adventure, take_adventure_reward,
)
from .matrix_incident import apply_incident_option
from .matrix_shop import matrix_shop_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按客户端主活动配置加载剧场线索, 子活动, 标准角色和局面引用表."""
    rules = read_client_data("""(function()
        local main=require('ActivityConst').VOLUME_MATRIX
        local activities=require('ActivityCfg')
        local matrix=require('ActivityMatrixCfg')
        local templates=require('ActivityMatrixHeroStandardTemplateCfg')
        local standards=require('HeroStandardSystemCfg')
        local heroes=require('HeroCfg')
        local affixes=require('ActivityAffixPoolCfg')
        local rewards=require('ActivityPointRewardCfg').get_id_list_by_activity_id
        local tiers=require('ActivityMatrixTierTemplateCfg')
        local result={main=main,children={},events={},effects=require('MatrixEffectCfg').all,
            tiers=tiers.all,floors={},multiples={},freeOptions={},clues=setmetatable({},{json_array=true})}
        local clues=require('ActivityMatrixClueCfg')
        for _,id in ipairs(clues.all) do
            if clues[id].activity_id==main then table.insert(result.clues,id) end
        end
        for index,id in ipairs(tiers.all) do
            local row=tiers[id]
            local nextID=tiers.all[index+1] or 0
            local choices={1000+row.tier,2000+row.tier,5000+row.tier}
            if row.level==5 or row.level==9 then table.insert(choices,11000+row.tier) end
            if nextID==0 then choices={10001}
            elseif tiers[nextID].tier~=row.tier then choices={9000+row.tier} end
            result.floors[tostring(id)]={level=row.level,next=nextID,score=row.level_reward[1],choices=choices}
        end
        for _,id in ipairs(activities[main].sub_activity_list) do
            local cfg=matrix[id]
            if cfg and cfg.activity_id==id and activities[main].activity_template==138 and activities[id].activity_template==143 then
                local child={id=id,initial=cfg.init_effect_template_id,previous=cfg.preconditions,
                    heroes={},rewards=rewards[id],affixes=setmetatable({},{json_array=true})}
                for _,key in ipairs(cfg.custom_affix) do
                    if affixes[key] then
                        table.insert(child.affixes,key)
                        result.multiples[tostring(key)]=affixes[key].multiple
                    end
                end
                for _,key in ipairs(cfg.hero_trial) do
                    if standards[key] then child.heroes[tostring(key)]=standards[key].hero_id end
                end
                for _,key in ipairs(templates.all) do
                    local row=templates[key]
                    local standard=standards[row.standard_id]
                    if row.template_id==cfg.hero_template_id and standard and standard.hero_id==row.hero_id then
                        for _,race in ipairs(cfg.race_list) do
                            if heroes[row.hero_id].race==race then child.heroes[tostring(row.standard_id)]=row.hero_id end
                        end
                    end
                end
                table.insert(result.children,child)
            end
        end
        local events=require('ActivityMatrixEventTemplateCfg')
        local chances=require('MatrixChanceCfg').get_id_list_by_title_id
        local options=require('MatrixChanceCfg')
        -- 只有文案明确为离开的八个选项没有收益, 免费选项仍可能发奖.
        local exits={[2004]=true,[3004]=true,[5002]=true,[6002]=true,
            [2014]=true,[3014]=true,[5012]=true,[6012]=true}
        for _,key in ipairs(options.all) do
            local option=options[key]
            if option.toll==0 and exits[key] then result.freeOptions[tostring(key)]=option.title_id end
        end
        local baseEvents=require('MatrixEventCfg')
        local stages=require('BattleActivityMatrixCfg')
        local fallback=require('BattleMatrixStageCfg')
        for _,id in ipairs(events.all) do
            local event=events[id]
            local kind=event.event_type
            local params=setmetatable({},{json_array=true})
            if kind~=11 then
                for _,key in ipairs(event.params) do
                    if kind==12 and chances[key] or kind~=12 and (stages[key] or fallback[key]) then table.insert(params,key) end
                end
            end
            local incident=kind==12 and baseEvents[id] and baseEvents[id].event_type==12
            result.events[tostring(id)]={kind=kind,params=params,incident=incident and params[1] or 0}
        end
        return result
    end)()""")
    rules['items'] = matrix_shop_items()
    for child in rules['children']:
        child['heroes'] = {int(key): hero for key, hero in child['heroes'].items()}
    for field in ('events', 'floors', 'multiples', 'freeOptions'):
        rules[field] = {int(key): row for key, row in rules[field].items()}
    incidents = sorted(key for key, row in rules['events'].items()
                       if row['kind'] == 12 and row.get('incident'))
    if incidents:
        for floor in rules['floors'].values():
            # 本地规则在每区第 2/5/8 层加入首个可用复杂机遇, 不替换战斗选项.
            if floor.get('next') and floor['level'] % 3 == 2:
                floor['choices'].append(incidents[0])
    return rules


def _active(activities: list[dict]) -> list:
    """同时检查主子模板, 排期隶属关系和同一时刻的半开窗口."""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities if row.get('template') in (138, 143)
              and row.get('state') == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not opened:
        return []
    rules = _catalog()
    parent = opened.get(rules['main'], {})
    return [child for child in rules['children'] if parent.get('template') == 138
            and child['id'] in parent.get('sub_activity_id_list', [])
            and opened.get(child['id'], {}).get('template') == 143]


def _valid_phase(phase: dict, playing: bool) -> bool:
    """校验阶段及其事件参数, 防止恢复客户端无法解析的关卡, 机遇或商店."""
    rules = _catalog()
    kind = phase['phase_id']
    choices = phase.get('event_id_list', [])
    event = phase.get('event', {})
    current = event.get('event_id', 0)
    params = event.get('params', [])
    reward = phase.get('reward', {})
    items = reward.get('matrix_item_id_list', [])
    give_up = reward.get('give_up_matrix_item_id', 0)
    if (kind not in (0, 1, 2, 3) or playing and kind == 0
            or any(key not in rules['events'] for key in choices)
            or any(key not in rules['items'] for key in items)
            or give_up and give_up not in rules['items']):
        return False
    if current:
        cfg = rules['events'].get(current)
        if not cfg or not params:
            return False
        if cfg['kind'] == 11:
            if any(key and not rules['items'].get(key, {}).get('shop') for key in params[1:]):
                return False
        elif params[0] not in cfg['params']:
            return False
    elif params:
        return False
    return not playing or bool({1: choices, 2: current, 3: items}[kind])


def _valid_progress(child: dict, progress: dict, playing: bool) -> bool:
    """检查队伍的实际英雄去重, 生命值和界面直接索引的配置类型."""
    rules = _catalog()
    heroes = progress.get('hero_list', [])
    affixes = progress.get('custom_affix_id_list', [])
    if (progress.get('tier_id') not in rules['tiers'] or not 1 <= len(heroes) <= 3
            or len(set(affixes)) != len(affixes) or not set(affixes) <= set(child['affixes'])
            or any(rules['items'].get(row['id'], {}).get('kind') != 5 for row in progress.get('artifact_list', []))):
        return False
    selected = set()
    for hero in heroes:
        base = child['heroes'].get(hero['hero_id'])
        servant = hero['weapon_servant']
        if (not base or base in selected or not hero['max_health_point'] or hero['health_point'] > hero['max_health_point']
                or servant and rules['items'].get(servant, {}).get('kind') != 3
                or any(rules['items'].get(key, {}).get('kind') != 1 for key in hero.get('astrolabe_list', []))
                or any(rules['items'].get(key, {}).get('kind') != 2 for key in hero.get('equip_list', []))
                or any(key not in rules['effects'] for key in hero.get('effect_list', []))):
            return False
        selected.add(base)
    return _valid_phase(progress['phase'], playing)


def _page(child: dict, state: dict) -> dict | None:
    """只投影 p26 的顶层字段, 隔离存档扩展并验证局面和结算配对."""
    if not isinstance(state, dict):
        return None
    fields = ('activity_id', 'game_state', 'point', 'success_times', 'got_reward_list', 'progress')
    page = {key: state[key] for key in fields if key in state}
    if not valid_matrix_record('p26_pb', 'activity_matrix_net_rec', page) or page['activity_id'] != child['id']:
        return None
    status = page['game_state']
    claimed = page.get('got_reward_list', [])
    if (status not in (1, 2, 3, 4) or len(set(claimed)) != len(claimed)
            or not set(claimed) <= set(child.get('rewards', []))):
        return None
    if status in (3, 4):
        end = state.get('end_info')
        if not valid_matrix_record('p26_pb', 'matrix_game_end_net_rec', end) or end['activity_id'] != child['id']:
            return None
    elif 'end_info' in state:
        return None
    if status == 1:
        return page if 'progress' not in page else None
    return page if _valid_progress(child, page.get('progress', {}), status == 2) else None


def _active_child(activity: int) -> dict:
    """每次写入或开战时复查主子活动排期."""
    child = next((row for row in _active(build_available_activities()) if row['id'] == activity), None)
    if not child:
        raise ValueError('活动多维未开放')
    return child


def _claimed(user: dict, child: dict, state: dict) -> list:
    """合并旧版子活动领奖记录与通用积分领奖历史, 保留原有顺序."""
    claimed = list(state.get('got_reward_list', []))
    resident = user.get('resident')
    history = resident.get('point_rewards') if isinstance(resident, dict) else None
    if isinstance(history, list):
        for key in history:
            if type(key) is int and key in child.get('rewards', []) and key not in claimed:
                claimed.append(key)
    return claimed


def _valid_clues(page: dict) -> bool:
    """核对主活动线索, 来源按协议原样保留, 由客户端统计各子活动的首通数量."""
    rules = _catalog()
    rows = page.get('clue_list')
    if (type(page.get('activity_id')) is not int or page['activity_id'] != rules['main']
            or not isinstance(rows, list) or len(rows) > len(rules['clues'])):
        return False
    seen = set()
    for row in rows:
        if (not valid_matrix_record('p26_pb', 'clue_net_rec', row)
                or row['clue_id'] not in rules['clues'] or row['clue_id'] in seen):
            return False
        seen.add(row['clue_id'])
    return True


def activity_matrix_pushes(user: dict, activities: list[dict]) -> list:
    """逐个推送排期内的子活动和战果, 最后恢复已存档的主活动线索."""
    states = user.get('activity_matrix', {})
    if not isinstance(states, dict):
        return []
    pushes = []
    for child in _active(activities):
        state = states.get(str(child['id']), dict(activity_id=child['id'], game_state=1, point=0, success_times=0))
        page = _page(child, state)
        if page:
            page['got_reward_list'] = _claimed(user, child, state)
            pushes.append((26001, {'matrix': page}))
            if 'end_info' in state:
                pushes.append((26005, {'end_info': state['end_info']}))
    clues = user.get('activity_matrix_clues')
    if pushes and isinstance(clues, dict) and _valid_clues(clues):
        pushes.append((26007, {'activity_id': clues['activity_id'], 'clue_list': clues['clue_list']}))
    return pushes


def activity_matrix_claim(user: dict, activity: int, key: int) -> tuple[dict, int]:
    """通用积分领奖还需核对剧场当前档位和已领标记."""
    child = _active_child(activity)
    states = user.get('activity_matrix')
    state = states.get(str(activity)) if isinstance(states, dict) else None
    if (not _page(child, state) or key not in child.get('rewards', [])
            or key in state.get('got_reward_list', [])):
        raise ValueError('活动多维积分奖励无效或已领取')
    return state, state['point']


def enter_activity_floor(progress: dict, tier: int) -> None:
    """按当前区段的事件表生成战斗选项, 首领层只开放对应首领."""
    rules = _catalog()
    floor = rules['floors'].get(tier)
    if not floor or not floor['choices'] or any(key not in rules['events'] for key in floor['choices']):
        raise ValueError('活动多维层级无效')
    progress['tier_id'] = tier
    progress['phase'] = dict(**adventure_phase(1), event_id_list=list(floor['choices']))


def _advance(child: dict, progress: dict, params: list) -> None:
    """按阶段处理候选事件, 商店, 旧档免费机遇与战后选奖."""
    rules = _catalog()
    floor = rules['floors'][progress['tier_id']]
    phase = progress['phase']
    choices = phase.get('event_id_list', [])
    event = phase.get('event', {})
    current = event.get('event_id', 0)
    reward = phase.get('reward', {})
    if not isinstance(params, list) or any(type(value) is not int for value in params):
        raise ValueError('活动多维参数无效')
    if (progress['tier_id'] == rules['tiers'][0] and not progress.get('attribute_list')
            and (choices == [12001] or current == 12001)):
        initial = adventure_initial(child['initial'])
        progress['attribute_list'] = initial['attribute_list']
        if not progress.get('stackable_item_list'):
            progress['stackable_item_list'] = initial['stackable_item_list']
    if phase['phase_id'] == 3:
        take_adventure_reward(progress, child['heroes'], params)
        enter_activity_floor(progress, floor['next'])
        return
    if reward.get('matrix_item_id_list') or reward.get('give_up_matrix_item_id'):
        raise ValueError('活动多维存在待领奖励')
    if phase['phase_id'] == 1 and not current and len(params) == 1 and params[0] in choices:
        key = params[0]
        cfg = rules['events'][key]
        if len(set(choices)) != len(choices) or event.get('params'):
            raise ValueError('活动多维候选无效')
        if cfg['incident']:
            args = [cfg['incident']]
        elif key not in floor['choices']:
            raise ValueError('活动多维事件不属于本层')
        elif cfg['kind'] == 11:
            args = adventure_stock(progress, child['heroes'], 0, floor['level'])
        elif cfg['params']:
            args = [cfg['params'][(floor['level'] - 1) % len(cfg['params'])]]
        else:
            raise ValueError('活动多维事件配置无效')
        progress['phase'] = dict(**adventure_phase(2, key, args), event_id_list=[])
        return
    if phase['phase_id'] != 2 or choices:
        raise ValueError('活动多维阶段无效')
    kind = rules['events'][current]['kind']
    if kind == 11:
        if adventure_shop(progress, child['heroes'], 0, floor['level'], params):
            enter_activity_floor(progress, floor['next'])
        return
    if kind == 12 and len(params) == 1:
        apply_incident_option(progress, None, 'activity', current, event['params'][0], params[0])
        enter_activity_floor(progress, floor['next'])
        return
    raise ValueError('活动多维操作无效')


def activity_matrix_battle(user: dict, common: dict) -> tuple:
    """只允许进入已选中且归属当前层的剧场关卡."""
    child = _active_child(common['activity_id'])
    states = user.get('activity_matrix')
    state = states.get(str(child['id'])) if isinstance(states, dict) else None
    if not _page(child, state) or state['game_state'] != 2:
        raise ValueError('活动多维对局无效')
    progress = state['progress']
    floor = _catalog()['floors'][progress['tier_id']]
    phase = progress['phase']
    key = phase.get('event', {}).get('event_id')
    if phase['phase_id'] != 2 or key not in floor['choices'] or phase.get('event_id_list'):
        raise ValueError('活动多维关卡无效')
    return state, progress, child['heroes'], 0, floor, _catalog()['events'][key]['kind']


def activity_matrix_score(progress: dict, floor: dict) -> int:
    """按当前层基础分和开局词缀倍率计算本地战斗积分."""
    multiples = _catalog()['multiples']
    bonus = sum(multiples[key] for key in progress.get('custom_affix_id_list', []))
    return floor['score'] * (1000 + bonus) // 1000


def activity_matrix_pages(state: dict) -> list:
    """战后复验进度, 通关时在战斗回包前依次下发进度和战果."""
    page = _page(_active_child(state['activity_id']), state)
    if not page:
        raise ValueError('活动多维战后进度无效')
    pages = [(26001, {'matrix': page})]
    if 'end_info' in state:
        pages.append((26005, {'end_info': state['end_info']}))
    return pages


def _start_activity_matrix(user: dict, request: dict) -> tuple[dict, list, list]:
    """校验前一剧场的真实通关记录与开局队伍, 创建可恢复的初始局面."""
    activity = request.get('activity_id')
    child = _active_child(activity)
    states = user.get('activity_matrix', {})
    if not isinstance(states, dict):
        raise ValueError('活动多维存档无效')
    if child['previous']:
        previous = next((row for row in _catalog()['children'] if row['id'] == child['previous']), None)
        cleared = states.get(str(child['previous']))
        if not previous or not _page(previous, cleared) or not cleared['success_times']:
            raise ValueError('活动多维前置剧场未通关')
    current = states.get(str(activity))
    if str(activity) in states:
        page = _page(child, current)
        if page is None or page['game_state'] != 1:
            raise ValueError('活动多维已有进行中对局')
    selected = request.get('select_hero_list')
    affixes = request.get('custom_affix_id_list', [])
    if not isinstance(selected, list) or not 1 <= len(selected) <= 3 or not isinstance(affixes, list):
        raise ValueError('活动多维队伍无效')
    heroes = []
    seen = set()
    for entry in selected:
        if not isinstance(entry, dict):
            raise ValueError('活动多维角色无效')
        standard_id, hero_type = entry.get('hero_standard_system_id'), entry.get('hero_type')
        base_id = child['heroes'].get(standard_id)
        if base_id is None or hero_type not in (1, 2) or base_id in seen:
            raise ValueError('活动多维角色无效')
        seen.add(base_id)
        heroes.append(dict(hero_id=standard_id, health_point=1000, max_health_point=1000,
                           astrolabe_list=[], equip_list=[], weapon_servant=0, effect_list=[],
                           total_damage=0, total_heal=0, total_injured=0))
    if len(set(affixes)) != len(affixes) or not set(affixes) <= set(child['affixes']):
        raise ValueError('活动多维词缀无效')
    progress = dict(artifact_list=[], hero_list=heroes, custom_affix_id_list=list(affixes),
                    **adventure_initial(child['initial']))
    enter_activity_floor(progress, _catalog()['tiers'][0])
    base = current or {}
    state = dict(activity_id=activity, got_reward_list=_claimed(user, child, base),
                 game_state=2, point=base.get('point', 0), success_times=base.get('success_times', 0),
                 progress=progress)
    if 'min_clear_time' in base:
        state['min_clear_time'] = base['min_clear_time']
    if not _page(child, state):
        raise ValueError('活动多维初始局面无效')
    states[str(activity)] = state
    user['activity_matrix'] = states
    return {'result': 0, 'progress': progress}, [], []


def activity_matrix_request(user: dict, command: int, req: dict) -> tuple:
    """推进或放弃进行中局, 或确认已有结算, 校验完成后才更新调用方的用户副本."""
    if command == 26012:
        return _start_activity_matrix(user, req)
    activity = req.get('activity_id')
    states = user.get('activity_matrix')
    if command not in (26010, 26020, 26024) or type(activity) is not int or not isinstance(states, dict):
        raise ValueError('活动多维请求无效')
    state = states.get(str(activity))
    child = _active_child(activity)
    allowed = (3, 4) if command == 26020 else (2,)
    if not _page(child, state) or state['game_state'] not in allowed:
        raise ValueError('活动多维未开放或对局状态无效')
    if command == 26010:
        _advance(child, state['progress'], req.get('params', []))
        if not _page(child, state):
            raise ValueError('活动多维进度无效')
        return {'result': 0, 'progress': state['progress']}, [], []
    if command == 26024:
        end = finish_adventure(state, activity=True, cleared=False)
        return {'result': 0, 'progress': state['progress']}, [(26005, {'end_info': end})], []
    confirm_adventure(state, state)
    return {'result': 0}, [], []
