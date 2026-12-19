"""词缀选择、实际首通奖励和开战时固定的积分快照。"""

from copy import deepcopy
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import decode_message, encode_message, read_client_data
from .item_catalog import give_items
from .resident_points import activity_point_claims, point_reward_history
from .user_storage import get_user_manager


@lru_cache(maxsize=1)
def affix_select_catalog() -> dict:
    """按战斗类型关联两类活动，复用词缀定义并预先计算每关积分上限。"""
    catalog = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local pool=require('ActivityAffixPoolCfg')
        local result={games={},parents={},options={}}
        local function collect(cfg,kind)
            for _,id in ipairs(cfg.all) do
                local row=cfg[id]
                local maximum={}
                for _,option in ipairs(row.pool) do
                    local group=pool[option].affix[1]
                    local point=pool[option].point
                    result.options[tostring(option)]={kind=group,point=point}
                    maximum[group]=math.max(maximum[group] or 0,point)
                end
                local limit=row.base_point
                for _,point in pairs(maximum) do limit=limit+point end
                assert(not result.games[tostring(id)], '词缀子活动编号重复')
                result.games[tostring(id)]={id=id,stage=row.stage_id,base=row.base_point,
                    rewards=row.reward_item_list,pool=row.pool,kind=kind,limit=limit}
            end
        end
        collect(require('ActivityAffixSelectCfg'),45)
        collect(require('ActivityRaceTrialCfg'),19)
        local kinds={[184]=45,[105]=19}
        for _,id in ipairs(activities.all) do
            local row=activities[id]
            local kind=kinds[row.activity_template]
            if kind then
                local children={}
                for _,sub in ipairs(row.sub_activity_list) do
                    local game=result.games[tostring(sub)]
                    assert(game and game.kind==kind, '词缀子活动缺少配置或类型不符')
                    assert(not game.parent, '词缀子活动归属重复')
                    game.parent=id
                    children[#children+1]=sub
                end
                result.parents[tostring(id)]=children
            end
        end
        for _,game in pairs(result.games) do assert(game.parent, '词缀活动缺少主活动') end
        return result
    end)()""")
    options = catalog.pop('options')
    for game in catalog['games'].values():
        game['options'] = {str(option): options[str(option)] for option in game.pop('pool')}
    return catalog


def _uint(value) -> int:
    """拒绝非整数、负数及无法编码为 uint32 的请求或存档值。"""
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError('词缀活动整数无效')
    return value


def _selection(game: dict, raw) -> list[int]:
    """保留选择顺序，允许清空，拒绝池外词缀及同类多选。"""
    if not isinstance(raw, list):
        raise ValueError('词缀选择列表无效')
    selected, kinds = [], set()
    for value in raw:
        option = _uint(value)
        row = game['options'].get(str(option))
        if not row or row['kind'] in kinds:
            raise ValueError('词缀不属于当前活动或同类重复')
        kinds.add(row['kind'])
        selected.append(option)
    return selected


def _state(user: dict, game: dict) -> dict:
    """只读恢复协议形状的进度；缺档从实际通关记录恢复首通资格。"""
    saved = user.get('affix_select', {})
    if not isinstance(saved, dict):
        raise ValueError('词缀活动存档无效')
    row = saved.get(str(game['id']), {})
    if not isinstance(row, dict):
        raise ValueError('词缀子活动存档无效')
    state = {'activity_id': game['id'],
             'custom_affix_list': _selection(game, row.get('custom_affix_list', [])),
             'first_clear_reward_apply_state': _uint(row.get('first_clear_reward_apply_state', 1)),
             'point': _uint(row.get('point', 0))}
    if row.get('activity_id', game['id']) != game['id']:
        raise ValueError('词缀存档活动编号不匹配')
    flag = state['first_clear_reward_apply_state']
    if flag not in (1, 2, 3) or state['point'] > game['limit']:
        raise ValueError('词缀首通状态或历史积分无效')
    if flag == 1 and state['point']:
        raise ValueError('未通关的词缀活动不能具有历史积分')
    cleared = user.get('battle_progress', {}).get(f"{game['kind']}:{game['id']}", {})
    if flag == 1 and _uint(cleared.get('clear_times', 0)):
        state['first_clear_reward_apply_state'] = 2
    return state


def _save(user: dict, state: dict) -> None:
    """只在账号事务副本中保存选择与已核验的首通进度。"""
    user.setdefault('affix_select', {})[str(state['activity_id'])] = state


def _active(activities: list[dict]) -> set[int]:
    """按同一时刻核验主活动及子活动的开放状态和时间。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _game(activity: int, active: set[int], kind: int) -> dict:
    """按玩法隔离子活动，要求主子活动同时开放。"""
    game = affix_select_catalog()['games'].get(str(_uint(activity)))
    if not game or game['kind'] != kind or game['id'] not in active or game['parent'] not in active:
        raise ValueError('词缀主活动或子活动未开放')
    return game


def affix_select_points(user: dict, activity: int) -> int:
    """提供通用积分领奖所需的各子活动最高分之和，不制造战斗分数。"""
    catalog = affix_select_catalog()
    children = catalog['parents'].get(str(_uint(activity)))
    if not children:
        raise ValueError('词缀主活动不存在')
    return _uint(sum(_state(user, catalog['games'][str(child)])['point'] for child in children))


def affix_select_pushes(user: dict, activities: list[dict], stage_type: int = 0) -> list[tuple]:
    """登录恢复两类活动，结算只刷新对应玩法。神系模拟使用嵌套消息。"""
    active = _active(activities)
    kinds = {105: 19, 184: 45}
    parents = sorted((row['activity_id'], kinds[row['template']]) for row in activities
                     if row['template'] in kinds and row['activity_id'] in active
                     and stage_type in (0, kinds[row['template']]))
    if not parents:
        return []
    catalog = affix_select_catalog()
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    pushes = []
    for parent, kind in parents:
        children = catalog['parents'].get(str(parent))
        if not children or catalog['games'][str(children[0])]['kind'] != kind:
            continue
        page = {'activity_id': parent, 'got_reward_list': activity_point_claims(history, parent)}
        pushes.append((11023, {'race_trial': page}) if kind == 19 else (11073, page))
        for child in children:
            if child in active:
                state = _state(user, catalog['games'][str(child)])
                pushes.append((11019, {'challenge': state}) if kind == 19 else (11075, state))
    return pushes


def affix_select_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """分玩法替换选择或整批领取首通奖，神系模拟还须核对请求的主活动。"""
    active = _active(build_available_activities())
    kind = 19 if command in (11038, 11040) else 45
    if command in (11038, 11078):
        game = _game(request.get('id'), active, kind)
        state = _state(user, game)
        field = 'race_trial_affix_id_list' if kind == 19 else 'affix_id_list'
        state['custom_affix_list'] = _selection(game, request.get(field, []))
        _save(user, state)
        return {'result': 0}, []
    if command not in (11040, 11076):
        raise ValueError('词缀活动指令未支持')
    ids = request.get('id_list', [])
    if not isinstance(ids, list) or not ids:
        raise ValueError('词缀首通领奖列表为空或无效')
    ids = [_uint(activity) for activity in ids]
    if len(set(ids)) != len(ids):
        raise ValueError('词缀首通领奖列表重复')
    states, rewards = [], []
    for activity in ids:
        game = _game(activity, active, kind)
        if kind == 19 and _uint(request.get('activity_id')) != game['parent']:
            raise ValueError('神系模拟首通奖励与主活动不匹配')
        state = _state(user, game)
        if state['first_clear_reward_apply_state'] != 2:
            raise ValueError('词缀关卡未通关或首通奖励已领取')
        states.append(state)
        rewards.extend({'id': item, 'num': amount} for item, amount in game['rewards'])
    give_items(user, rewards)
    for state in states:
        state['first_clear_reward_apply_state'] = 3
        _save(user, state)
    return {'result': 0, 'item_list': rewards}, inventory_pushes(user)


def affix_select_command(session, command: int, payload: bytes) -> tuple[bytes, list]:
    """编码完成并写盘成功后提交会话，失败时丢弃副本和全部推送。"""
    try:
        if not session or not session.user_id or not session.user_data:
            raise ValueError('未登录')
        user = deepcopy(session.user_data)
        response, pushes = affix_select_request(user, command, decode_message(command, payload))
        body = encode_message(command + 1, response)
        extra = [(code, encode_message(code, values), 0, 0.0) for code, values in pushes]
        get_user_manager().save_user(user)
        session.user_data = user
        return body, extra
    except (ValueError, OSError) as error:
        print(f'[词缀活动拒绝] 指令={command} {error}')
        return encode_message(command + 1, {'result': 1}), []


@lru_cache(maxsize=1)
def _monster_catalog() -> dict:
    """先遣测试的展示编号用于保存词缀，战斗目标使用独立关卡编号。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivityAdvanceMonsterTestCfg')
        local stages=require('BattleActivityAdvanceMonsterTestCfg')
        local pool=require('ActivityAffixPoolCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            assert(stages[row.stage_id])
            local options=setmetatable({},{json_array=true})
            for _,source in ipairs({row.pool,row.multiple_affix}) do
                for _,key in ipairs(source) do
                    local option=pool[key]
                    options[#options+1]={id=key,kind=option.affix[1],point=option.point}
                end
            end
            rows[#rows+1]={id=id,stage=row.stage_id,base=row.base_point,options=options}
        end
        return rows
    end)()""")
    for game in rows:
        game['options'] = {str(option['id']): option for option in game['options']}
    return {'games': {game['id']: game for game in rows}, 'stages': {game['stage']: game for game in rows}}


def _monster_open(activities: list[dict]) -> bool:
    """按活动模板和时间窗口筛选本期先遣测试。"""
    return 283411 in _active([row for row in activities if row['template'] == 341])


def _monster_state(user: dict, game: dict) -> dict:
    """恢复单关选择和最佳成绩，空词缀也可通关。"""
    saved = user.get('advance_monster', {})
    if not isinstance(saved, dict):
        raise ValueError('先遣测试记录无效')
    row = saved.get(str(game['id']), {})
    if not isinstance(row, dict):
        raise ValueError('先遣测试关卡记录无效')
    return dict(stage_id=game['id'], score=_uint(row.get('score', 0)),
                affix_list=_selection(game, row.get('affix_list', [])))


def advance_monster_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """只同步操作过的关卡，最近关卡以实际进入战斗为准。"""
    if not _monster_open(activities):
        return []
    saved = user.get('advance_monster', {})
    games = _monster_catalog()['games']
    if not isinstance(saved, dict):
        raise ValueError('先遣测试记录无效')
    last = _uint(saved.get('last_stage', 0))
    if last and last not in games:
        raise ValueError('先遣测试最近关卡无效')
    rows = [_monster_state(user, game) for key, game in games.items() if str(key) in saved]
    return [(79301, dict(activity_id=283411, last_stage=last, stage_list=rows))]


def advance_monster_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按展示编号替换本关词缀，返回和退出选关界面都允许清空。"""
    if command != 79302 or request['activity_id'] != 283411 or not _monster_open(build_available_activities()):
        raise ValueError('先遣测试未开放')
    game = _monster_catalog()['games'].get(request['stage_id'])
    if not game:
        raise ValueError('先遣测试关卡不存在')
    row = _monster_state(user, game)
    row['affix_list'] = _selection(game, request['affix_list'])
    user.setdefault('advance_monster', {})[str(game['id'])] = row
    return {'result': 0}, []


def _battle_game(common: dict) -> dict:
    """先遣测试以实际关卡定位，神系模拟和词缀选择以子活动定位。"""
    activities = build_available_activities()
    if common.get('battle_times', 1) not in (0, 1):
        raise ValueError('词缀战斗倍率无效')
    if common['type'] == 1009:
        if common.get('activity_id') != 283411 or not _monster_open(activities):
            raise ValueError('先遣测试未开放')
        game = _monster_catalog()['stages'].get(common['dest'])
        if not game:
            raise ValueError('先遣测试战斗关卡不存在')
        return game
    game = _game(common.get('dest'), _active(activities), common['type'])
    if common.get('activity_id', 0) not in (0, game['id']):
        raise ValueError('词缀战斗归属无效')
    return game


def prepare_affix_select_battle(user: dict, common: dict) -> dict:
    """开战固定选择和积分，先遣测试按展示编号记录最近一次进入的关卡。"""
    game = _battle_game(common)
    if common['type'] == 1009:
        selected = _monster_state(user, game)['affix_list']
        user.setdefault('advance_monster', {})['last_stage'] = game['id']
    else:
        selected = _state(user, game)['custom_affix_list']
    point = _uint(game['base'] + sum(game['options'][str(option)]['point'] for option in selected))
    return {'activity_id': game['id'], 'stage_id': game['stage'],
            'affix_id_list': selected, 'point': point}


def validate_affix_select_battle(user: dict, battle: dict) -> dict:
    """按战斗类型和实际关卡核验积分快照，禁止用战中改选的词缀计分。"""
    common = battle['common']
    game = _battle_game(common)
    snapshot = battle.get('affix_select')
    if (not isinstance(snapshot, dict) or snapshot.get('activity_id') != game['id']
            or snapshot.get('stage_id') != game['stage'] or battle['config']['id'] != game['stage']):
        raise ValueError('词缀旧战斗或快照不匹配，请重新开战')
    selected = _selection(game, snapshot.get('affix_id_list'))
    point = _uint(game['base'] + sum(game['options'][str(option)]['point'] for option in selected))
    if _uint(snapshot.get('point')) != point:
        raise ValueError('词缀战斗积分快照无效')
    if common['type'] == 1009:
        _monster_state(user, game)
    else:
        _state(user, game)
    return snapshot


def complete_affix_select_battle(user: dict, battle: dict) -> None:
    """按快照更新最高分，先遣测试不写入其他词缀活动的首通或奖励记录。"""
    snapshot = validate_affix_select_battle(user, battle)
    result = _uint(battle.get('reported', {}).get('result'))
    if result not in (1, 2, 3):
        raise ValueError('词缀战斗结果无效')
    if result != 1:
        return
    if battle['common']['type'] == 1009:
        game = _monster_catalog()['games'][snapshot['activity_id']]
        row = _monster_state(user, game)
        row['score'] = max(row['score'], snapshot['point'])
        user.setdefault('advance_monster', {})[str(game['id'])] = row
        return
    game = affix_select_catalog()['games'][str(snapshot['activity_id'])]
    state = _state(user, game)
    state['first_clear_reward_apply_state'] = max(2, state['first_clear_reward_apply_state'])
    state['point'] = max(state['point'], snapshot['point'])
    _save(user, state)
