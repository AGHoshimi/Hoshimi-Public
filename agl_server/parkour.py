"""失物速递委托的普通星、失物收藏和独立领奖进度。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_progress import validate_timed_report
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """按主活动配置顺序读取委托，核对第四星与本关失物的对应关系。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local entries=require('ActivityParkourCfg')
        local stages=require('BattleParkourStageCfg')
        local result={}
        for _,parent in ipairs(activities.get_id_list_by_activity_template[110]) do
            for _,child in ipairs(activities[parent].sub_activity_list) do
                local game=entries[child]
                local stage=stages[game.stage_id]
                local special=stage.three_star_need[4]
                assert(activities[child].activity_template==115 and #game.star_reward==4
                    and special[1]==16 and special[2]==game.specail_item, '失物速递配置不匹配')
                result[#result+1]={parent=parent,child=child,stage=game.stage_id,
                    item=game.specail_item,rewards=game.star_reward}
            end
        end
        return result
    end)()""")
    return {row['child']: row for row in rows}


def _active(activities: list[dict]) -> dict[int, int]:
    """保留开放中的失物速递主活动和委托模板。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (110, 115)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _game(child: int) -> dict:
    """战斗和领奖只使用同时开放的主活动及其委托。"""
    game = _catalog().get(child)
    active = _active(build_available_activities())
    if not game or active.get(child) != 115 or active.get(game['parent']) != 110:
        raise ValueError('失物速递委托未开放')
    return game


def _eligible(stars: list[int], tier: int) -> bool:
    """普通档位排除第四星，失物档只认第四星。"""
    if tier == 4:
        return 4 in stars
    return 1 <= tier <= len(stars) - int(4 in stars)


def _progress(user: dict, child: int) -> dict:
    """校验原有战斗星级与已领档位，读取缺档不产生持久化变更。"""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('失物速递进度无效')
    row = records.get(f'24:{child}', {})
    if not isinstance(row, dict):
        raise ValueError('失物速递委托记录无效')
    stars, claims = row.get('stars', []), row.get('achieve_star_reward', [])
    for values in (stars, claims):
        if (not isinstance(values, list) or any(type(value) is not int or not 1 <= value <= 4 for value in values)
                or len(set(values)) != len(values)):
            raise ValueError('失物速递星级或领取记录无效')
    clears = row.get('clear_times', 0)
    if (type(clears) is not int or clears < 0 or (stars and not clears)
            or any(not _eligible(stars, tier) for tier in claims)):
        raise ValueError('失物速递领取资格与通关记录不符')
    return row


def parkour_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按委托恢复星级与领取历史，收藏按主活动汇总，复刻互不继承。"""
    active = _active(activities)
    if 110 not in active.values():
        return []
    pages, collections = [], {}
    for child, game in _catalog().items():
        parent = game['parent']
        if active.get(parent) != 110:
            continue
        items = collections.setdefault(parent, [])
        row = _progress(user, child)
        stars = row.get('stars', [])
        if 4 in stars:
            items.append(game['item'])
        if active.get(child) == 115:
            pages.append((11061, {'activity_id': child, 'achieve_star': stars,
                                  'achieve_star_reward': row.get('achieve_star_reward', [])}))
    pages.extend((11065, {'activity_id': parent, 'item_list': items}) for parent, items in collections.items())
    return pages


def prepare_parkour_battle(user: dict, common: dict) -> int:
    """目标为委托编号，activity_id 为主活动，实际关卡由委托配置指定。"""
    game = _game(common['dest'])
    if (common['type'] != 24 or common.get('activity_id', 0) not in (0, game['parent'])
            or common.get('battle_times', 1) not in (0, 1)):
        raise ValueError('失物速递活动归属或倍率无效')
    _progress(user, game['child'])
    return game['stage']


def validate_parkour_battle(user: dict, battle: dict) -> None:
    """胜利须有原生计时与成对物品统计，避免缺失耗时被判为极速通关。"""
    if prepare_parkour_battle(user, battle['common']) != battle['config']['id']:
        raise ValueError('失物速递关卡与快照不符')
    validate_timed_report(battle, '失物速递')


def parkour_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """一次领取一个已达成档位，奖励与领取历史由调用方一同写盘。"""
    game = _game(request['activity_id'])
    tier = request['treasure_id']
    row = _progress(user, game['child'])
    if (command != 11062 or type(tier) is not int or not _eligible(row.get('stars', []), tier)
            or tier in row.get('achieve_star_reward', [])):
        raise ValueError('失物速递奖励未达成或已领取')
    rewards = give_items(user, [{'id': item, 'num': amount} for item, amount in game['rewards'][tier-1]])
    row.setdefault('achieve_star_reward', []).append(tier)
    return {'result': 0, 'item_list': rewards}, inventory_pushes(user)
