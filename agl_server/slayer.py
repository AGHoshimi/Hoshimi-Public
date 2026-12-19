"""灾区清扫等区域挑战的单场统计计分与分档领奖。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_trial import prepare_hero_trial_battle
from .item_catalog import give_items
from .resident_combat import combat_records


@lru_cache(maxsize=1)
def _catalog() -> tuple[dict, dict, dict]:
    """按区域绑定主活动、真实关卡与领奖档位，统计权重来自客户端计分表。"""
    data = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local regions=require('ActivitySlayerCfg')
        local stages=require('BattleSlayerStageCfg')
        local tiers=require('ActivitySlayerPointRewardCfg')
        local skills=require('ActivitySlayerSkillPointCfg')
        local result={games={},tiers={},skills={}}
        for _,parent in ipairs(activities.get_id_list_by_activity_template[113]) do
            for _,child in ipairs(activities[parent].sub_activity_list) do
                local stage=stages[regions[child].stage_id]
                local first=stage.hero_list and stage.hero_list[1]
                result.games[#result.games+1]={parent=parent,child=child,stage=stage.id,
                    template=activities[child].activity_template,trial=first and first[2] or 0}
            end
        end
        for _,id in ipairs(tiers.all) do
            local tier=tiers[id]
            result.tiers[#result.tiers+1]={id=id,child=tier.activity_id,need=tier.need,rewards=tier.reward_item_list}
        end
        for _,id in ipairs(skills.all) do
            result.skills[#result.skills+1]={id=id,point=skills[id].point}
        end
        return result
    end)()""")
    games = {row['child']: row for row in data['games']}
    tiers = {row['id']: row for row in data['tiers']}
    weights = {row['id']: row['point'] for row in data['skills']}
    return games, tiers, weights


def _active(activities: list[dict]) -> dict[int, int]:
    """只接受开放的主活动与本期配置使用的区域模板。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (109, 113, 115)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _game(child: int) -> dict:
    """按区域编号核对主活动与区域排期，不从复用关卡号推算归属。"""
    game = _catalog()[0].get(child)
    active = _active(build_available_activities())
    if not game or active.get(game['parent']) != 113 or active.get(child) != game['template']:
        raise ValueError('清扫区域未开放')
    return game


def _point(user: dict, child: int) -> int:
    """只读已结算区域的单局最高分，缺失进度按零处理。"""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('清扫进度无效')
    row = records.get(f'22:{child}', {})
    if not isinstance(row, dict):
        raise ValueError('清扫区域记录无效')
    score, clears = row.get('max_point', 0), row.get('clear_times', 0)
    if (type(score) is not int or not 0 <= score <= 0xffffffff or type(clears) is not int
            or clears < 0 or (score and not clears)):
        raise ValueError('清扫区域积分无效')
    return score


def _claims(user: dict) -> list[int]:
    """保留领取顺序及已下架的编号，异常记录不能重置成可领取状态。"""
    claims = user.get('slayer_rewards', [])
    if (not isinstance(claims, list) or any(type(value) is not int or not 0 < value <= 0xffffffff for value in claims)
            or len(set(claims)) != len(claims)):
        raise ValueError('清扫奖励历史无效')
    return claims


def slayer_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按主活动投影各区域最高分和已领取档位。"""
    active = _active(activities)
    if 113 not in active.values():
        return []
    games, tiers, _ = _catalog()
    pages = {}
    for child, game in games.items():
        parent = game['parent']
        if active.get(parent) != 113:
            continue
        if parent not in pages:
            pages[parent] = {'activity_id': parent, 'got_reward_id_list': [], 'sub_activity_list': []}
        if active.get(child) == game['template']:
            pages[parent]['sub_activity_list'].append({'activity_id': child, 'point': _point(user, child)})
    for reward in _claims(user):
        if reward in tiers:
            parent = games[tiers[reward]['child']]['parent']
            if parent in pages:
                pages[parent]['got_reward_id_list'].append(reward)
    return [(11043, {'slayer': page}) for page in pages.values()]


def prepare_slayer_battle(user: dict, common: dict) -> int:
    """目标是区域编号，关卡由区域配置决定，指定试用成员的关卡须按模板出战。"""
    game = _game(common['dest'])
    if (common['type'] != 22 or common.get('activity_id', 0) not in (0, game['parent'])
            or common.get('battle_times', 1) not in (0, 1)):
        raise ValueError('清扫活动归属或倍率无效')
    _point(user, game['child'])
    if game['trial']:
        from .battle_data import stage_config
        prepare_hero_trial_battle(common, stage_config(22, game['stage']))
    return game['stage']


def validate_slayer_battle(user: dict, battle: dict) -> None:
    """结算和重放时核对原始区域和真实关卡，防止错期记分。"""
    if prepare_slayer_battle(user, dict(battle['common'])) != battle['config']['id']:
        raise ValueError('清扫关卡与快照不符')


def complete_slayer_battle(progress: dict, info: dict) -> None:
    """按胜利战报的成对统计计算本局分数，未配置的编号不计分，不跨局累加。"""
    weights = _catalog()[2]
    score = sum(weights.get(key, 0) * count for key, count in combat_records(info).items())
    if score > 0xffffffff:
        raise ValueError('清扫积分超出协议范围')
    progress['max_point'] = max(progress.get('max_point', 0), score)


def slayer_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """核对主活动和指定区域的最高分，领取记录与库存一并提交。"""
    tier = _catalog()[1].get(request['point_reward_id'])
    if command != 11044 or not tier:
        raise ValueError('清扫奖励档位无效')
    game = _game(tier['child'])
    claims = _claims(user)
    if (request['activity_id'] != game['parent'] or tier['id'] in claims
            or _point(user, game['child']) < tier['need']):
        raise ValueError('清扫奖励归属无效、积分不足或已领取')
    gains = give_items(user, [{'id': item, 'num': amount} for item, amount in tier['rewards']])
    user['slayer_rewards'] = [*claims, tier['id']]
    return {'result': 0, 'item_list': gains}, inventory_pushes(user)
