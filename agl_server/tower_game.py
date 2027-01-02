"""玛尔杜克塔防按子活动校验出战、结算剩余血量并恢复领奖历史."""

from functools import lru_cache
import time

from .activity_battle import activity_battle_period, single_trial_hero, single_trial_record
from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, reward_item
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .resident_points import point_reward_history, point_reward_index

_MAIN = 101591


@lru_cache(maxsize=1)
def tower_game_catalog() -> dict[int, dict]:
    """按子活动关联实际关卡、固定试用队长和独立奖励档位, 保留客户端顺序."""
    rows = read_client_data("""(function()
        local games=require('TowerGameCfg')
        local stages=require('BattleTowerGameCfg')
        local points=require('ActivityPointRewardCfg')
        local result={}
        for _,id in ipairs(games.all) do
            local stage=games[id].stage_id
            local leader=stages[stage].hero_list[1]
            result[#result+1]={id=id,stage=stage,hero=leader[1],trial=leader[2],tiers=points.get_id_list_by_activity_id[id]}
        end
        return result
    end)()""")
    return {row['id']: row for row in rows}


def _opened(activities: list[dict]) -> dict[int, tuple[int, int]]:
    """只返回当前主活动下同时开放的关卡, 同时记录两层窗口的起点."""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities
              if row['template'] in (159, 160) and row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    main = opened.get(_MAIN)
    if not main or main['template'] != 159:
        return {}
    start = activity_battle_period(main)
    return {key: (start, activity_battle_period(row)) for key, row in opened.items()
            if row['template'] == 160 and key in main.get('sub_activity_id_list', ())}


def _record(user: dict, activity: int) -> tuple[int, int, int]:
    """校验通关状态, 最高分和最早达成时间, 旧档缺少时间按 0 兼容."""
    saved = user.get('tower_game', {})
    row = saved.get(str(activity), {}) if isinstance(saved, dict) else None
    if not isinstance(row, dict):
        raise ValueError('塔防存档无效')
    cleared, points = row.get('clear_state', 0), row.get('activity_point', 0)
    achieved = row.get('achieve_time', 0)
    if (type(cleared) is not int or cleared not in (0, 1) or type(points) is not int
            or not 0 <= points <= 0xffffffff or points and not cleared
            or type(achieved) is not int or not 0 <= achieved <= 2**63 - 1
            or achieved and (not cleared or not points)):
        raise ValueError('塔防积分, 通关标记或达成时间无效')
    return cleared, points, achieved


def _record_score(user: dict, activity: int, score: int, achieved: int) -> None:
    """只在刷新最高分时记录达成时间, 同分保留更早时间并兼容旧档未知时间."""
    _, best, _ = _record(user, activity)
    if score <= best:
        return
    row = user.setdefault('tower_game', {}).setdefault(str(activity), {})
    row.update(clear_state=1, activity_point=score, achieve_time=max(0, achieved))


def _tower_page(user: dict, activity: int) -> tuple:
    """登录和结算共用一关的最高分和领奖状态, 不向其他关卡串分."""
    state = user.get('resident', {})
    history, _ = point_reward_history(state.get('point_rewards') if isinstance(state, dict) else None)
    claimed, tiers = set(history), point_reward_index()
    try:
        cleared, points, _ = _record(user, activity)
    except ValueError:
        cleared, points = 0, 0
    rewards = [{'point_id': key, 'point_reward_state': 2 if key in claimed else int(points >= tiers[key]['need'])}
               for key in tower_game_catalog()[activity]['tiers']]
    return 61075, dict(activity_id=activity, activity_point=points, clear_state=cleared, reward_info=rewards)


def tower_game_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录按客户端关卡顺序下发每个开放子活动的成绩."""
    opened = _opened(activities)
    return [_tower_page(user, key) for key in tower_game_catalog() if key in opened] if opened else []


def prepare_tower_game_battle(user: dict, common: dict) -> dict:
    """类型 43 的目标为子活动编号, 固定实际关卡、主子期次和试用角色."""
    activity = common['dest']
    game = tower_game_catalog().get(activity)
    period = _opened(build_available_activities()).get(activity)
    if not game or not period or common.get('activity_id') != activity:
        raise ValueError('塔防活动未开放或关卡归属无效')
    hero = single_trial_hero(user, common, [game['trial']])
    if hero != game['hero']:
        raise ValueError('塔防固定角色与配置不符')
    _record(user, activity)
    return dict(activity=activity, stage=game['stage'], hero=hero, main_start=period[0], start=period[1])


def settle_tower_game_battle(user: dict, battle: dict, won: bool, info: dict) -> list[tuple]:
    """首次胜利用原生统计 28 的剩余血量作本地分数, 本场成绩与关卡最高分分别下发."""
    snapshot = prepare_tower_game_battle(user, battle['common'])
    if snapshot != battle.get('tower_game') or battle['config']['id'] != snapshot['stage']:
        raise ValueError('塔防关卡或出战状态已变化')
    if not won:
        return []
    _, score = single_trial_record(info, snapshot['hero'], 28)
    if not score:
        raise ValueError('塔防战报缺少有效剩余血量')
    activity = snapshot['activity']
    _record_score(user, activity, score, int(time.time()))
    return [_tower_page(user, activity), (61079, {'point': score})]


def tower_game_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """核验单档积分并登记领取历史, 情报奖励同步角色碎片总量."""
    key = request['point_id']
    tier = point_reward_index().get(key)
    if command != 61076 or not tier:
        raise ValueError('无效塔防奖励')
    activity = tier['activity_id']
    game = tower_game_catalog().get(activity)
    if not game or key not in game['tiers'] or activity not in _opened(build_available_activities()):
        raise ValueError('塔防活动未开放或档位归属无效')
    cleared, points, _ = _record(user, activity)
    state = user.setdefault('resident', {})
    if not isinstance(state, dict) or not cleared or points < tier['need']:
        raise ValueError('塔防积分不足或存档无效')
    history, valid = point_reward_history(state.setdefault('point_rewards', []))
    if not valid or key in history:
        raise ValueError('塔防奖励已领取或历史无效')
    gains = give_items(user, [{'id': item, 'num': count} for item, count in tier['reward_item_list']])
    history.append(key)
    pushes = inventory_pushes(user)
    heroes = {int(cfg['icon']) for item in gains if (cfg := reward_item(item['id']))['type'] == 3}
    if heroes:
        pieces = [{'id': hero, 'num': user['hero_pieces'][str(hero)]} for hero in sorted(heroes)]
        pushes.append((14019, {'piece_list': pieces}))
    return {'result': 0, 'reward_list': gains}, pushes
