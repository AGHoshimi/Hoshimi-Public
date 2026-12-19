"""心象挑战按难度编号保存通关、无伤及手动领取记录。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_trial import prepare_hero_trial_battle
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """按客户端难度顺序绑定实际关卡，掉落表仅用于手动首通奖励。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local challenges=require('DemonChallengeCfg')
        local stages=require('BattleHeartDemonStageCfg')
        local drops=require('DropCfg')
        local result={}
        for _,parent in ipairs(activities.get_id_list_by_activity_template[103]) do
            for _,child in ipairs(activities[parent].sub_activity_list) do
                assert(activities[child].activity_template==104, '心象挑战子活动类型无效')
                for difficulty,id in ipairs(challenges.get_id_list_by_activity_id[child]) do
                    local stage=stages[challenges[id].stage_id]
                    local drop=drops[stage.drop_lib_id]
                    assert(drop.random_drop=='' and drop.weight_drop=='', '心象挑战奖励存在随机掉落')
                    local rewards={}
                    for _,item in ipairs(drop.base_drop) do
                        assert(item[3]==100, '心象挑战奖励概率无效')
                        rewards[#rewards+1]={item[1],item[2]}
                    end
                    local first=stage.hero_list and stage.hero_list[1]
                    result[#result+1]={id=id,parent=parent,child=child,difficulty=difficulty,
                        stage=stage.id,trial=first and first[2] or 0,rewards=rewards}
                end
            end
        end
        return result
    end)()""")
    return {row['id']: row for row in rows}


def _active(activities: list[dict]) -> dict[int, int]:
    """保留排期中的模板，避免将主活动和子活动互认。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (103, 104)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _game(challenge: int) -> dict:
    """战斗和领奖均按挑战编号检查开放状态，复刻关卡不共享资格。"""
    game = _catalog().get(challenge)
    active = _active(build_available_activities())
    if not game or active.get(game['parent']) != 103 or active.get(game['child']) != 104:
        raise ValueError('心象挑战未开放')
    return game


def _progress(user: dict, challenge: int) -> dict:
    """只读取得通关记录，缺档不建表，拒绝损坏或矛盾的领取标记。"""
    progress = user.get('battle_progress', {})
    if not isinstance(progress, dict):
        raise ValueError('心象挑战进度无效')
    row = progress.get(f'18:{challenge}', {})
    if not isinstance(row, dict):
        raise ValueError('心象挑战关卡记录无效')
    clears = row.get('clear_times', 0)
    if type(clears) is not int or clears < 0:
        raise ValueError('心象挑战通关次数无效')
    for field in ('reward_state', 'hurt_state'):
        value = row.get(field, 0)
        if type(value) is not int or value not in (0, 1) or (value and not clears):
            raise ValueError('心象挑战状态无效')
    return row


def demon_challenge_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按每个开放子活动下发各难度，保留同关卡不同活动的独立记录。"""
    active = _active(activities)
    if 103 not in active.values():
        return []
    pages = {}
    for game in _catalog().values():
        if active.get(game['parent']) != 103 or active.get(game['child']) != 104:
            continue
        row = _progress(user, game['id'])
        pages.setdefault(game['child'], []).append({
            'difficulty': game['difficulty'], 'challenge_state': int(row.get('clear_times', 0) > 0),
            'reward_state': row.get('reward_state', 0), 'hurt_state': row.get('hurt_state', 0)})
    return [(11031, {'activity_info': {'activity_id': child, 'info': info}}) for child, info in pages.items()]


def prepare_demon_challenge(user: dict, common: dict) -> int:
    """将类型 18 的挑战编号映射到关卡，固定角色关按配置归一化试用队伍。"""
    game = _game(common['dest'])
    if (common['type'] != 18 or common.get('activity_id', 0) not in (0, game['id'])
            or common.get('battle_times', 1) not in (0, 1)):
        raise ValueError('心象挑战归属或倍率无效')
    _progress(user, game['id'])
    if game['trial']:
        from .battle_data import stage_config
        prepare_hero_trial_battle(common, stage_config(18, game['stage']))
    return game['stage']


def validate_demon_challenge(user: dict, battle: dict) -> None:
    """结算前再次校验活动归属和开战关卡，拒绝借用其他难度进度。"""
    if prepare_demon_challenge(user, dict(battle['common'])) != battle['config']['id']:
        raise ValueError('心象挑战关卡与快照不符')


def demon_challenge_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """仅发放指定难度的首次通关奖励，已领标记与库存由请求事务共同提交。"""
    game = _game(request['id'])
    row = _progress(user, game['id'])
    if command != 11032 or not row.get('clear_times') or row.get('reward_state'):
        raise ValueError('心象挑战未通关或奖励已领取')
    rewards = give_items(user, [{'id': item, 'num': amount} for item, amount in game['rewards']])
    row['reward_state'] = 1
    return {'result': 0, 'give': rewards}, inventory_pushes(user)
