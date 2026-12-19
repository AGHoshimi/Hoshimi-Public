"""逆潮鲸歌的深海幻梦和远洋调查，按子活动隔离战斗与领取记录。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_progress import progress, validate_timed_report
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """深海幻梦按通关领取，远洋调查按实际达成的星数领取。"""
    rows = read_client_data("""(function()
        local rows={}
        local function collect(cfg,kind,parent)
            for _,id in ipairs(cfg.all) do
                local row=cfg[id]
                local tiers=row.reward_item_list
                if kind==28 then tiers={tiers} end
                rows[#rows+1]={child=id,kind=kind,parent=parent,stage=row.stage_id,tiers=tiers}
            end
        end
        collect(require('ActivityBubblesCfg'),28,71211)
        collect(require('ActivityCrossWaveCfg'),29,71171)
        return rows
    end)()""")
    return {row['child']: row for row in rows}


def _opened(activities: list[dict], kind: int = 0) -> dict[int, dict]:
    """以主活动子列表约束关卡，缺少旧版排期时不推测开放日期。"""
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if 71211 not in active and 71171 not in active:
        return {}
    games = {}
    for child, game in _catalog().items():
        if (kind and game['kind'] != kind) or child not in active:
            continue
        parent = active.get(game['parent'])
        if not parent or child not in parent['sub_activity_id_list']:
            continue
        if game['kind'] == 28 and parent['template'] == 121:
            games[child] = game
        if game['kind'] == 29 and parent['template'] == 117 and active[child]['template'] == 123:
            games[child] = game
    return games


def _status(user: dict, game: dict) -> tuple[dict, list, list, int]:
    """保留非连续星号和领取顺序，拒绝凭损坏星级或未通关记录领奖。"""
    row = progress(user, game['kind'], game['child'])
    stars, claims = row.get('stars', []), row.get('achieve_star_reward', [])
    clears = row.get('clear_times', 0)
    if not isinstance(stars, list) or type(clears) is not int or clears < 0 or (not clears and stars):
        raise ValueError('夏日关卡通关记录无效')
    count = int(clears > 0) if game['kind'] == 28 else len(stars)
    for values, limit in ((stars, len(game['tiers'])), (claims, count)):
        if (not isinstance(values, list) or any(type(key) is not int or not 1 <= key <= limit for key in values)
                or len(set(values)) != len(values)):
            raise ValueError('夏日关卡星级或领取记录无效')
    return row, stars, claims, count


def summer_mission_pushes(user: dict, activities: list[dict], kind: int = 0) -> list[tuple]:
    """按配置顺序发送首通状态或星级和领取列表，战后仅更新本玩法。"""
    pushes = []
    for child, game in _opened(activities, kind).items():
        _, stars, claims, count = _status(user, game)
        if game['kind'] == 28:
            pushes.append((60059, {'activity_id': child, 'challenge_state': 2 if claims else count}))
        else:
            pushes.append((60063, {'activity_id': child, 'achieve_star': stars, 'achieve_star_reward': claims}))
    return pushes


def prepare_summer_mission(user: dict, common: dict) -> int:
    """按战斗类型和子活动映射实际关卡，禁止倍率结算。"""
    game = _opened(build_available_activities(), common['type']).get(common['dest'])
    if (not game or common.get('activity_id', 0) not in (0, game['parent'])
            or common.get('battle_times', 1) not in (0, 1)):
        raise ValueError('夏日关卡归属、排期或倍率无效')
    _status(user, game)
    return game['stage']


def validate_summer_mission(user: dict, battle: dict) -> None:
    """结算复查真实关卡，远洋调查须有计时和成对的物品统计。"""
    if prepare_summer_mission(user, battle['common']) != battle['config']['id']:
        raise ValueError('夏日关卡与快照不符')
    if battle['common']['type'] == 29:
        validate_timed_report(battle, '远洋调查')


def summer_mission_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按已获星数开放顺序档位，实际星号不要求连续，每档只发一次。"""
    kind = 28 if command == 60060 else 29
    game = _opened(build_available_activities(), kind).get(request['activity_id'])
    if not game or command not in (60060, 60064):
        raise ValueError('夏日关卡未开放')
    row, _, claims, count = _status(user, game)
    tier = 1 if kind == 28 else request['treasure_id']
    if not 1 <= tier <= count or tier in claims:
        raise ValueError('夏日奖励未达成或已领取')
    gains = give_items(user, [{'id': item, 'num': num} for item, num in game['tiers'][tier - 1]])
    row.setdefault('achieve_star_reward', []).append(tier)
    return {'result': 0, 'reward_list': gains}, inventory_pushes(user)
