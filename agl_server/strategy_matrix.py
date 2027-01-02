"""策略多维的分支地图, 战斗, 商店, 选奖与结算."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .matrix_records import valid_matrix_record
from .matrix_adventure import (
    adventure_initial, adventure_phase, adventure_shop, adventure_stock, confirm_adventure,
    finish_adventure, take_adventure_reward,
)
from .matrix_incident import apply_incident_option, incident_title, incident_titles
from .matrix_shop import matrix_shop_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按活动绑定层级, 事件和词缀, 记录商店事件与标准角色的实际归属."""
    rules = read_client_data("""(function()
        local activities=require('StrategyMatrixCfg')
        local result={games={},nodes={},boards={},kinds={},events={},standards={},floors={}}
        local standards=require('HeroStandardSystemCfg')
        local tiers=require('StrategyMatrixTierTemplateCfg')
        local events=require('StrategyMatrixEventTemplateCfg')
        local maps=require('StrategyMatrixMapCfg')
        local stages=require('BattleStrategyMatrixCfg')
        local firstMap={[2]=1,[3]=21,[4]=31,[5]=41,[6]=61,[7]=71}
        local function stage(group,tier,level,boss)
            local id
            if group>=6 then
                local base=group==6 and 5130100 or 5191300
                id=base+(boss and 50+(tier-1)%2+1 or ((tier-1)*7+level-1)%12+1)
            elseif tier==4 and group>=3 then
                local base=group==5 and 5100400 or 5070400
                id=base+(boss and 31 or 21+(level-1)%3)
            else
                id=5050000+tier*1000+(boss and 301 or 100+level)
            end
            return stages[id] and id or 0
        end
        for _,id in ipairs(activities.all) do
            local row=activities[id]
            local group=row.event_template_id
            local game={id=id,heroes=row.hero_standard_system_id_list,tiers={},events={},
                requirements=setmetatable({},{json_array=true}),requirementsKnown=true,
                initial=row.init_effect_template_id,group=group,affixes=setmetatable({},{json_array=true})}
            for _,condition in ipairs(type(row.pre_condition_args)=='table' and row.pre_condition_args or {}) do
                local args=condition[2]
                local previous=type(args)=='table' and activities[args[1]]
                local last
                if previous then for _,key in ipairs(tiers.all) do
                    if tiers[key].template_id==previous.tier_template_id then last=tiers[key] end
                end end
                if condition[1]~=50105 or not last or #args~=3 or last.tier~=args[2] or last.level~=args[3] then
                    game.requirementsKnown=false
                else table.insert(game.requirements,args[1]) end
            end
            for _,key in ipairs(game.heroes) do
                if standards[key] then result.standards[tostring(key)]=standards[key].hero_id end
            end
            for _,key in ipairs(type(row.custom_affix)=='table' and row.custom_affix or {}) do
                if require('ActivityAffixPoolCfg')[key] then table.insert(game.affixes,key) end
            end
            local byKind={}
            for _,key in ipairs(events.all) do
                local event=events[key]
                if event.template_id==group then
                    table.insert(game.events,key)
                    result.kinds[tostring(key)]=event.event_type
                    result.events[tostring(key)]={kind=event.event_type,template=event.template_id or 0}
                    local kind=event.event_type
                    byKind[kind]=byKind[kind] or {}
                    table.insert(byKind[kind],key)
                end
            end
            for _,key in ipairs(tiers.all) do
                if tiers[key].template_id==row.tier_template_id then table.insert(game.tiers,key) end
            end
            for index,key in ipairs(game.tiers) do
                local tier,level=tiers[key].tier,tiers[key].level
                local nextID=game.tiers[index+1] or 0
                local boss=nextID==0 or tiers[nextID].tier~=tier
                local choices={}
                if boss then
                    choices[1]=nextID==0 and byKind[10][1] or byKind[9][tier]
                else
                    choices={byKind[1][tier],byKind[2][tier],byKind[5][tier]}
                    if level==5 then table.insert(choices,byKind[11][tier]) end
                    if nextID~=0 and level%3==2 and byKind[12] then table.insert(choices,byKind[12][1]) end
                end
                result.floors[tostring(key)]={level=level,board=firstMap[group]+tier-1,
                    next=nextID,choices=choices,stage=stage(group,tier,level,boss)}
            end
            table.insert(result.games,game)
        end
        for _,key in ipairs(maps.all) do
            local node=maps[key]
            local id=tostring(node.map_id)
            result.nodes[tostring(key)]={board=node.map_id,level=node.level,
                links=setmetatable({},{json_array=true})}
            for _,dest in ipairs(node.next_id_list) do table.insert(result.nodes[tostring(key)].links,dest) end
            result.boards[id]=result.boards[id] or {}
            table.insert(result.boards[id],key)
        end
        return result
    end)()""")
    rules['games'] = {game['id']: game for game in rules['games']}
    for field in ('boards', 'nodes', 'standards', 'floors', 'kinds', 'events'):
        rules[field] = {int(key): value for key, value in rules[field].items()}
    rules['items'] = matrix_shop_items()
    return rules


def _new_board(game: dict, tier: int) -> dict:
    """按区段读取实际节点和事件模板, 起点可选, 其余节点等待前驱完成."""
    rules = _catalog()
    board = rules['floors'][tier]['board']
    levels = {rules['floors'][key]['level']: rules['floors'][key] for key in game['tiers']
              if rules['floors'][key]['board'] == board}
    nodes = []
    for key in rules['boards'].get(board, []):
        level = rules['nodes'][key]['level']
        floor = levels.get(level)
        if not floor or not floor['stage'] or not floor['choices']:
            raise ValueError('策略多维地图层级无效')
        choices = floor['choices']
        # 本地路线按层轮换战斗类型, 第五层首个分支安排商店.
        index = (level - 1 + key % 10 - 1) % len(choices)
        if len(choices) == 4 and key % 10 == 1:
            index = 3
        nodes.append(dict(id=key, event_id=choices[index], state=4 if level == 1 else 5))
    if not nodes:
        raise ValueError('策略多维地图缺失')
    return dict(map_id=board, node_list=nodes)


def _restore_start(game: dict, progress: dict) -> dict:
    """仅迁移旧服务端全部后续节点同时可选的原始起始地图, 保留已有角色和局内道具."""
    board = progress.get('map', {})
    if (progress['tier_id'] != game['tiers'][0] or board.get('map_id') != 1
            or progress['phase']['phase_id'] != 1 or not game['events']):
        return progress
    nodes = board.get('node_list', [])
    original = _catalog()['boards'].get(1, [])
    if len(nodes) != len(original) or not all(
            node['id'] == original[i] and node['state'] == (1 if i == 0 else 4)
            and node['event_id'] == game['events'][i % len(game['events'])] for i, node in enumerate(nodes)):
        return progress
    restored = dict(progress, map=_new_board(game, progress['tier_id']))
    if not restored.get('attribute_list'):
        initial = adventure_initial(game['initial'])
        restored['attribute_list'] = initial['attribute_list']
        if not restored.get('stackable_item_list'):
            restored['stackable_item_list'] = initial['stackable_item_list']
    return restored


def _valid_map(game: dict, progress: dict, playing: bool) -> bool:
    """检查节点归属, 可达性以及行动或选奖阶段唯一的当前节点."""
    rules = _catalog()
    phase = progress['phase']
    board = progress.get('map', {})
    nodes = board.get('node_list', [])
    if (not nodes or not board.get('map_id') or phase['phase_id'] not in (0, 1, 2, 3)
            or 'event' not in phase or 'reward' not in phase):
        return False
    seen = set()
    current = []
    selected = []
    for node in nodes:
        cfg = rules['nodes'].get(node['id'])
        if (node['id'] in seen or not cfg or cfg['board'] != board['map_id']
                or not 1 <= node['state'] <= 5 or node['event_id'] not in game['events']):
            return False
        seen.add(node['id'])
        if node['state'] == 4:
            selected.append(node)
        if node['state'] == 1:
            current.append(node)
    event = phase['event']
    key = event['event_id']
    if key and key not in game['events']:
        return False
    if not playing:
        return True
    params = event.get('params', [])
    items = phase['reward'].get('matrix_item_id_list', [])
    if phase['reward'].get('give_up_matrix_item_id') or (phase['phase_id'] == 3) != bool(items):
        return False
    if phase['phase_id'] == 2 and rules['kinds'].get(key) == 11:
        return (not selected and len(current) == 1 and current[0]['event_id'] == key and len(params) >= 2
                and all(not k or rules['items'].get(k, {}).get('shop') for k in params[1:]))
    floor = rules['floors'][progress['tier_id']]
    if board['map_id'] != floor['board']:
        return False
    reachable = set()
    if floor['level'] == 1:
        reachable = {k for k in rules['boards'][floor['board']] if rules['nodes'][k]['level'] == 1}
    else:
        previous = [n for n in nodes if n['state'] == 2 and rules['nodes'][n['id']]['level'] == floor['level'] - 1]
        if len(previous) != 1:
            return False
        reachable.update(rules['nodes'][previous[0]['id']]['links'])
    if any(n['id'] not in reachable or n['event_id'] not in floor['choices'] for n in selected + current):
        return False
    if phase['phase_id'] == 1:
        return bool(selected) and not current and not key and not params
    if selected or len(current) != 1:
        return False
    if phase['phase_id'] == 3:
        return not key and not params and all(rules['items'].get(k, {}).get('kind') in (1, 2) for k in items)
    if phase['phase_id'] != 2 or current[0]['event_id'] != key:
        return False
    if rules['kinds'].get(key) == 12:
        return len(params) == 1 and params[0] in incident_titles('strategy', key)
    return params == [floor['stage']]


def _valid_progress(game: dict, progress: dict, playing: bool) -> bool:
    """按模板核对完整队伍, 词缀, 道具与地图."""
    rules = _catalog()
    items = rules['items']
    heroes = progress.get('hero_list', [])
    affixes = progress.get('custom_affix_id_list', [])
    if (progress['tier_id'] not in game['tiers'] or len(set(affixes)) != len(affixes)
            or not set(affixes) <= set(game['affixes']) or [hero['hero_id'] for hero in heroes] != game['heroes']
            or not _valid_map(game, progress, playing)):
        return False
    for hero in heroes:
        servant = hero['weapon_servant']
        if (not hero['max_health_point'] or hero['health_point'] > hero['max_health_point']
                or servant and items.get(servant, {}).get('kind') != 3
                or any(items.get(key, {}).get('kind') != 1 for key in hero.get('astrolabe_list', []))
                or any(items.get(key, {}).get('kind') != 2 for key in hero.get('equip_list', []))):
            return False
    return all(items.get(row['id'], {}).get('kind') == 5 for row in progress.get('artifact_list', []))


def _page(activity: int, state: dict) -> list:
    """仅投影当前活动的协议字段, 终态必须带有同一活动的已存结算."""
    if not isinstance(state, dict) or state.get('activity_id') != activity:
        return []
    game = _catalog()['games'].get(activity)
    page = {key: state.get(key) for key in ('activity_id', 'matrix', 'score')}
    if not game or not valid_matrix_record('p29_pb', 'activity_strategy_matrix_net_rec', page):
        return []
    matrix = page['matrix']
    status = matrix['game_state']
    pages = [(29001, {'activity': page})]
    if status == 1:
        return pages if 'progress' not in matrix and 'end_info' not in state else []
    if status == 2 and 'progress' in matrix:
        restored = _restore_start(game, matrix['progress'])
        if restored is not matrix['progress']:
            page['matrix'] = matrix = dict(matrix, progress=restored)
    if status not in (2, 3, 4) or 'progress' not in matrix or not _valid_progress(game, matrix['progress'], status == 2):
        return []
    if status == 2:
        return pages if 'end_info' not in state else []
    end = state.get('end_info')
    if not valid_matrix_record('p29_pb', 'matrix_game_end_net_rec', end) or end['activity_id'] != activity:
        return []
    return [*pages, (29005, {'end_info': end})]


def _open_ids(activities: list) -> list:
    """只选排期内的策略多维活动, 保留登录下发顺序."""
    now = int(time.time())
    return [row['activity_id'] for row in activities if row['template'] == 152 and row['state'] == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)]


def strategy_matrix_pushes(user: dict, activities: list) -> list:
    """排期内首次进入下发准备页, 已有对局按存档恢复."""
    states = user.get('strategy_matrix', {})
    if not isinstance(states, dict):
        return []
    pages = []
    for key in _open_ids(activities):
        state = states.get(str(key), dict(activity_id=key, score=0,
                           matrix=dict(game_state=1, best_performance=dict(success_times=0))))
        pages.extend(_page(key, state))
    return pages


def advance_strategy_floor(progress: dict, tier: int) -> None:
    """只开放当前节点的直接后继, 跨区重新创建下一张地图."""
    rules = _catalog()
    floor = rules['floors'].get(tier)
    if not floor:
        raise ValueError('策略多维层级无效')
    if floor['level'] == 1:
        game = next(game for game in rules['games'].values() if tier in game['tiers'])
        progress['map'] = _new_board(game, tier)
    else:
        nodes = progress['map']['node_list']
        current = next((node for node in nodes if node['state'] == 1), None)
        if not current:
            raise ValueError('策略多维缺少当前节点')
        links = rules['nodes'][current['id']]['links']
        current['state'] = 2
        for node in nodes:
            if node['id'] in links:
                node['state'] = 4
    progress['tier_id'] = tier
    progress['phase'] = adventure_phase(1)


def _advance(game: dict, progress: dict, params: list) -> None:
    """按节点号选点, 校验本层商店和奖励, 已选分支以外的同层节点失效."""
    if not isinstance(params, list) or any(type(v) is not int for v in params):
        raise ValueError('策略多维参数错误')
    rules = _catalog()
    floor = rules['floors'][progress['tier_id']]
    phase = progress['phase']
    standards = rules['standards']
    if phase['phase_id'] == 1:
        nodes = progress['map']['node_list']
        selected = next((n for n in nodes if n['state'] == 4 and params == [n['id']]), None)
        if not selected:
            raise ValueError('策略多维节点不可选')
        key = selected['event_id']
        for node in nodes:
            if node['state'] == 4:
                node['state'] = 1 if node is selected else 3
        args = [floor['stage']]
        if rules['kinds'][key] == 11:
            args = adventure_stock(progress, standards, game['group'], floor['level'])
        elif rules['kinds'][key] == 12:
            args = [incident_title('strategy', key)]
        progress['phase'] = adventure_phase(2, key, args)
    elif phase['phase_id'] == 3:
        take_adventure_reward(progress, standards, params)
        advance_strategy_floor(progress, floor['next'])
    elif rules['kinds'].get(phase['event']['event_id']) == 12:
        event = phase['event']
        title = event.get('params', [])
        if len(title) != 1 or len(params) != 1:
            raise ValueError('策略多维机遇选项无效')
        apply_incident_option(progress, None, 'strategy', event['event_id'], title[0], params[0])
        if not floor.get('next'):
            raise ValueError('策略多维机遇没有后续层级')
        advance_strategy_floor(progress, floor['next'])
    elif rules['kinds'].get(phase['event']['event_id']) == 11:
        if adventure_shop(progress, standards, game['group'], floor['level'], params):
            advance_strategy_floor(progress, floor['next'])
    else:
        raise ValueError('策略多维需先完成当前战斗')


def strategy_matrix_battle(user: dict, common: dict) -> tuple:
    """只绑定排期内唯一当前节点的战斗."""
    activity = common['activity_id']
    states = user.get('strategy_matrix')
    state = states.get(str(activity)) if isinstance(states, dict) else None
    if (activity not in _open_ids(build_available_activities()) or not _page(activity, state)
            or state['matrix']['game_state'] != 2):
        raise ValueError('策略多维对局无效')
    progress = state['matrix']['progress']
    rules = _catalog()
    group = rules['games'][activity]['group']
    key = progress['phase']['event']['event_id']
    return state, progress, rules['standards'], group, rules['floors'][progress['tier_id']], rules['kinds'].get(key)


def strategy_matrix_pages(state: dict) -> list:
    """战后复验存档, 按顺序推送地图及已生成的终局."""
    pages = _page(state['activity_id'], state)
    if not pages:
        raise ValueError('策略多维战后地图无效')
    return pages


def _start_strategy_matrix(user: dict, activity: int, request: dict) -> dict:
    """核对前置模式终层通关记录, 沿用历史成绩并建立第一张分支地图."""
    rules = _catalog()
    game = rules['games'].get(activity)
    if not game or not game['requirementsKnown']:
        raise ValueError('策略多维未开放')
    states = user.setdefault('strategy_matrix', {})
    if not isinstance(states, dict):
        raise ValueError('策略多维存档无效')
    for previous in game['requirements']:
        cleared = states.get(str(previous))
        if not _page(previous, cleared) or not cleared['matrix']['best_performance']['success_times']:
            raise ValueError('策略多维前置模式未通关')
    current = states.get(str(activity))
    if str(activity) in states:
        matrix = current.get('matrix') if isinstance(current, dict) else None
        if not _page(activity, current) or not isinstance(matrix, dict) or matrix.get('game_state') != 1:
            raise ValueError('策略多维已有进行中对局')
    heroes = request.get('hero_id_list')
    if heroes != game['heroes']:
        raise ValueError('策略多维队伍无效')
    affixes = request.get('custom_affix_id_list', [])
    if not isinstance(affixes, list) or len(set(affixes)) != len(affixes) or not set(affixes) <= set(game['affixes']):
        raise ValueError('策略多维词缀无效')
    if not game['tiers'] or not game['events']:
        raise ValueError('策略多维初始配置无效')
    progress = {
        'tier_id': game['tiers'][0], 'artifact_list': [], 'phase': adventure_phase(1),
        'hero_list': [{'hero_id': hero_id, 'health_point': 1000, 'max_health_point': 1000,
                       'astrolabe_list': [], 'equip_list': [], 'weapon_servant': 0,
                       'effect_list': [], 'total_damage': 0, 'total_heal': 0, 'total_injured': 0}
                      for hero_id in heroes],
        'custom_affix_id_list': affixes,
        'map': _new_board(game, game['tiers'][0]), 'effect_list': [],
        **adventure_initial(game['initial']),
    }
    best = current['matrix']['best_performance'] if current else dict(success_times=0)
    state = dict(activity_id=activity, score=current['score'] if current else 0,
                 matrix=dict(game_state=2, best_performance=best, progress=progress))
    if not _page(activity, state):
        raise ValueError('策略多维初始局面无效')
    states[str(activity)] = state
    return progress


def strategy_matrix_request(user: dict, command: int, request: dict) -> tuple:
    """按当前排期处理策略多维开局, 推进, 放弃或确认."""
    activity = request['activity_id']
    if command == 29012:
        if activity not in _open_ids(build_available_activities()):
            raise ValueError('策略多维未开放')
        progress = _start_strategy_matrix(user, activity, request)
        return {'result': 0, 'progress': progress}, [], []
    states = user.get('strategy_matrix')
    state = states.get(str(activity)) if isinstance(states, dict) else None
    if activity not in _open_ids(build_available_activities()) or not _page(activity, state):
        raise ValueError('策略多维未开放或存档无效')
    matrix = state['matrix']
    if command in (29010, 29024) and matrix['game_state'] == 2:
        game = _catalog()['games'][activity]
        progress = matrix['progress'] = _restore_start(game, matrix['progress'])
        if command == 29024:
            end = finish_adventure(state, activity=False, cleared=False)
            return {'result': 0, 'progress': progress}, [(29005, {'end_info': end})], []
        _advance(game, progress, request.get('params', []))
        if not _page(activity, state):
            raise ValueError('策略多维地图无效')
        return {'result': 0, 'progress': progress}, [], []
    if command == 29020 and matrix['game_state'] in (3, 4):
        confirm_adventure(state, matrix)
        return {'result': 0}, [], []
    raise ValueError('策略多维对局状态无效')
