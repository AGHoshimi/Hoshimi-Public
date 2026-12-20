"""玛尔杜克塔防按子活动恢复积分和领取历史."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, reward_item
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .resident_points import point_reward_history, point_reward_index

_MAIN = 101591


@lru_cache(maxsize=1)
def tower_game_catalog() -> dict[int, list[int]]:
    """保留客户端关卡与奖励顺序, 供专属入口和通用积分入口共同判定归属."""
    rows = read_client_data("""(function()
        local games=require('TowerGameCfg')
        local points=require('ActivityPointRewardCfg')
        local result={}
        for _,id in ipairs(games.all) do
            result[#result+1]={id=id,tiers=points.get_id_list_by_activity_id[id]}
        end
        return result
    end)()""")
    return {row['id']: row['tiers'] for row in rows}


def _opened(activities: list[dict]) -> set[int]:
    """主活动和对应子活动必须同时处于开放窗口."""
    now = int(time.time())
    opened = {row['activity_id']: row['template'] for row in activities
              if row['template'] in (159, 160) and row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if opened.get(_MAIN) != 159:
        return set()
    return {key for key, template in opened.items() if template == 160}


def _record(user: dict, activity: int) -> tuple[int, int]:
    """仅接受该关卡显式保存的通关状态和积分, 缺档按未通关展示."""
    saved = user.get('tower_game', {})
    row = saved.get(str(activity), {}) if isinstance(saved, dict) else None
    if not isinstance(row, dict):
        raise ValueError('塔防存档无效')
    cleared, points = row.get('clear_state', 0), row.get('activity_point', 0)
    if (type(cleared) is not int or cleared not in (0, 1) or type(points) is not int
            or not 0 <= points <= 0xffffffff or points and not cleared):
        raise ValueError('塔防积分或通关标记无效')
    return cleared, points


def tower_game_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录逐关恢复成绩, 共享积分领取记录只展示本关档位."""
    opened = _opened(activities)
    if not opened:
        return []
    state = user.get('resident', {})
    history, _ = point_reward_history(state.get('point_rewards') if isinstance(state, dict) else None)
    claimed, tiers = set(history), point_reward_index()
    pages = []
    for activity, ids in tower_game_catalog().items():
        if activity not in opened:
            continue
        try:
            cleared, points = _record(user, activity)
        except ValueError:
            cleared, points = 0, 0
        rewards = [{'point_id': key, 'point_reward_state': 2 if key in claimed else int(points >= tiers[key]['need'])}
                   for key in ids]
        pages.append((61075, dict(activity_id=activity, activity_point=points,
                                  clear_state=cleared, reward_info=rewards)))
    return pages


def tower_game_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """核验单档积分并登记领取历史, 情报奖励同步角色碎片总量."""
    key = request['point_id']
    tier = point_reward_index().get(key)
    if command != 61076 or not tier:
        raise ValueError('无效塔防奖励')
    activity = tier['activity_id']
    if key not in tower_game_catalog().get(activity, ()) or activity not in _opened(build_available_activities()):
        raise ValueError('塔防活动未开放或档位归属无效')
    cleared, points = _record(user, activity)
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
