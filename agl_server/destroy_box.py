"""破箱活动的关卡解锁、最高分记录与批量领奖。"""

import time
from functools import lru_cache

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取破箱关卡、真实战斗配置和奖励档。"""
    return read_client_data("""(function()
        local games=require('DestroyBoxGameCfg')
        local rewards=require('DestroyBoxGameRewardCfg')
        local game_rows, reward_rows = {}, {}
        for _,id in ipairs(games.all) do game_rows[tostring(id)] = games[id] end
        for _,id in ipairs(rewards.all) do reward_rows[tostring(id)] = rewards[id] end
        return {games=games.all,reward_ids=rewards.all,game_rows=game_rows,reward_rows=reward_rows}
    end)()""")


def _active(activities: list[dict]) -> set[int]:
    """仅接受开放时间窗内的破箱主活动和子活动。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities
            if row.get('template') == (236 if row['activity_id'] in (202361, 302361) else 237)
            and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _record(user: dict, main: int) -> dict:
    """恢复并校验单期破箱存档，损坏记录直接拒绝业务。"""
    saved = user.get('destroy_box', {})
    if not isinstance(saved, dict):
        raise ValueError('破箱存档无效')
    state = saved.get(str(main), {'scores': {}, 'rewards': []})
    if not isinstance(state, dict) or not isinstance(state.get('scores', {}), dict) or not isinstance(state.get('rewards', []), list):
        raise ValueError('破箱记录无效')
    catalog = _catalog()
    scores = state.get('scores', {})
    for key, value in scores.items():
        if (catalog['game_rows'].get(key, {}).get('main_activity_id') != main
                or type(value) is not int or not 0 <= value <= 2147483647):
            raise ValueError('破箱分数无效')
    rewards = state.get('rewards', [])
    seen = set()
    for value in rewards:
        if (type(value) is not int or value in seen
                or catalog['reward_rows'].get(str(value), {}).get('main_activity_id') != main):
            raise ValueError('破箱领奖记录无效')
        seen.add(value)
    state.update(scores=scores, rewards=rewards)
    user.setdefault('destroy_box', {})[str(main)] = state
    return state


def _rows(main: int, active: set[int]) -> list[dict]:
    """返回主活动下已开放且按配置顺序排列的破箱关卡。"""
    catalog = _catalog()
    result = []
    for raw_id in catalog['games']:
        row = catalog['game_rows'][str(raw_id)]
        if row['main_activity_id'] == main and row['activity_id'] in active:
            result.append(row)
    if not result:
        raise ValueError('破箱子活动未开放')
    return result


def _game(user: dict, main: int, game_id: int, active: set[int]) -> dict:
    """校验关卡编号、子活动归属及前置最高分。"""
    row = next((row for row in _rows(main, active) if row['id'] == game_id), None)
    if row is None:
        raise ValueError('破箱关卡不存在或未开放')
    condition = row.get('unlock_condition') or []
    if condition:
        previous, score = condition
        saved = _record(user, main)['scores']
        if saved.get(str(previous), -1) < score:
            raise ValueError('破箱关卡尚未解锁')
    return row


def _active_game(user: dict, main: int, game_id: int) -> dict:
    """核对活动开放状态和关卡前置。"""
    active = _active(build_available_activities())
    if main not in active:
        raise ValueError('破箱主活动未开放')
    return _game(user, main, game_id, active)


def destroy_box_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录恢复当前期全部关卡最高分与已领奖档。"""
    active = _active(activities)
    catalog = _catalog()
    result = []
    for main in (202361, 302361):
        main_row = next((row for row in activities if row['activity_id'] == main and row.get('template') == 236
                         and main in active), None)
        if main_row is None:
            continue
        state = _record(user, main)
        stages = []
        for row in catalog['game_rows'].values():
            if row['main_activity_id'] == main and row['activity_id'] in active:
                score = state['scores'].get(str(row['id']))
                stages.append({'id': row['id'], 'is_success': score is not None, 'history_max_score': score or 0})
        rewards = [row for row in catalog['reward_rows'].values()
                   if row['main_activity_id'] == main and row['id'] in state['rewards']]
        result.append((72121, {'main_activity_id': main,
                               'stage_info_list': stages,
                               'got_reward_id_list': [row['id'] for row in rewards]}))
    return result


def prepare_destroy_box_battle(user: dict, common: dict) -> dict:
    """把破箱选择编号映射为真实关卡，并验证试用队伍和前置分数。"""
    if common.get('type') != 60 or common.get('battle_times', 1) not in (0, 1):
        raise ValueError('破箱战斗参数无效')
    game_id = int(common['dest'])
    catalog = _catalog()
    raw = catalog['game_rows'].get(str(game_id))
    if raw is None:
        raise ValueError('破箱关卡不存在')
    row = _active_game(user, raw['main_activity_id'], game_id)
    if common.get('activity_id') != row['activity_id']:
        raise ValueError('破箱子活动归属无效')
    trial = {int(value) for value in row.get('trial_hero', [])}
    heroes = common.get('hero_list') or []
    if any(hero.get('hero_id') and (hero.get('hero_type') != 2 or hero['hero_id'] not in trial)
           for hero in heroes):
        raise ValueError('破箱战斗使用了未配置的试用角色')
    return row


def validate_destroy_box_battle(user: dict, battle: dict) -> dict:
    """结算再次校验活动、真实关卡和试用队伍快照。"""
    row = prepare_destroy_box_battle(user, battle['common'])
    if int(battle['config']['id']) != row['stage_id']:
        raise ValueError('破箱关卡快照不匹配')
    return row


def complete_destroy_box_battle(user: dict, battle: dict) -> None:
    """胜利按原生编号 62 更新最高分, 特殊关仅为本局实际单人试用模板记分."""
    row = validate_destroy_box_battle(user, battle)
    report = battle.get('reported') or {}
    if report.get('result') != 1:
        return
    info = report.get('info')
    if not isinstance(info, dict):
        raise ValueError('破箱战报统计无效')
    ids, values = info.get('14', []), info.get('15', [])
    if not isinstance(ids, list) or not isinstance(values, list) or len(ids) != len(values):
        raise ValueError('破箱战报统计编号与数量不匹配')
    if any(type(value) is not int or not 0 <= value <= 2147483647 for value in ids + values):
        raise ValueError('破箱战报统计值无效')
    if len(ids) != len(set(ids)):
        raise ValueError('破箱战报统计编号与数量不匹配')
    if 62 not in ids:
        raise ValueError('破箱战报缺少有效分数')
    score = values[ids.index(62)]
    state = _record(user, row['main_activity_id'])
    key = str(row['id'])
    state['scores'][key] = max(state['scores'].get(key, 0), score)
    if row['difficult'] == 9 and score:
        heroes = [hero['hero_id'] for hero in battle['common']['hero_list'] if hero.get('hero_id')]
        if len(heroes) == 1:
            trials = state.setdefault('trial_scores', {}).setdefault(key, {})
            trial = str(heroes[0])
            trials[trial] = max(trials.get(trial, 0), score)
    battle['destroy_box_settlement'] = {'id': row['id'], 'settle_score': score}


def destroy_box_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """批量领取已达到最高分门槛的破箱奖励，并保持领奖幂等。"""
    if command != 72122:
        raise ValueError('破箱指令无效')
    main = int(request['main_activity_id'])
    active = _active(build_available_activities())
    if main not in active:
        raise ValueError('破箱主活动未开放')
    _rows(main, active)
    state = _record(user, main)
    wanted = request.get('reward_id_list', [])
    if not wanted or len(wanted) != len(set(wanted)):
        raise ValueError('破箱奖励列表无效')
    catalog = _catalog()
    gains = []
    for reward_id in wanted:
        reward = catalog['reward_rows'].get(str(int(reward_id)))
        if reward is None or reward['main_activity_id'] != main or reward_id in state['rewards']:
            raise ValueError('破箱奖励归属无效或已领取')
        activity = reward['activity_id']
        difficulty = set(reward.get('difficulty_id') or [])
        if activity not in active or not any(
                row['activity_id'] == activity and row['difficult'] in difficulty
                and state['scores'].get(key, -1) >= reward['complete_num']
                for key, row in catalog['game_rows'].items()):
            raise ValueError('破箱奖励条件未满足')
        gains.extend({'id': item, 'num': amount} for item, amount in reward['item_list'])
    items = give_items(user, gains)
    state['rewards'].extend(int(value) for value in wanted)
    return {'result': 0, 'item_list': items}, inventory_pushes(user)

