"""单人心象梦魇的当期挑战、战报评分和普通任务领奖."""

from functools import lru_cache
import time

from .activity_battle import activity_battle_millis, activity_battle_records, activity_battle_team
from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day

_FIELDS = ('difficulty', 'challenge_state', 'max_extremely_dodge_times', 'shortest_battle_clear_time',
           'max_score', 'least_injure_num', 'least_hit_num')


@lru_cache(maxsize=1)
def solo_heart_catalog() -> tuple[dict, dict]:
    """按期次索引难度、计分参数与普通任务, 不生成排名奖."""
    rules = read_client_data("""(function()
        local games=require('SoloHeartDemonCfg')
        local rewards=require('SoloHeartDemonRewardCfg')
        local conditions=require('ConditionCfg')
        local settings=require('GameSetting')
        local score={base=settings.solo_heart_demon_basescore.value[1],
            time=settings.solo_heart_demon_timescore.value,hits=settings.solo_heart_demon_hitscore.value}
        local result={editions={},rewards={}}
        for _,id in ipairs(games.all) do
            local game=games[id]
            local levels={}
            for _,stage in ipairs(game.stage_id) do levels[#levels+1]=stage[1] end
            for _,activity in ipairs(game.activity_id) do
                result.editions[#result.editions+1]={id=activity,levels=levels,stages=game.stage_id,trials=game.trial_hero,score=score}
            end
        end
        for _,id in ipairs(rewards.get_id_list_by_reward_type[1]) do
            local tier=rewards[id]
            local condition=conditions[tier.condition]
            result.rewards[#result.rewards+1]={id=id,kind=condition.type,need=condition.params[1],
                items=tier.reward_list}
        end
        return result
    end)()""")
    return ({row['id']: row for row in rules['editions']},
            {row['id']: row for row in rules['rewards']})


def _page(user: dict, activities: list[dict]) -> dict | None:
    """只读恢复当前期次, 缺档仅在唯一且起止时间明确的排期投影空页."""
    now = int(time.time())
    opened = [row for row in activities if row['template'] == 270 and row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)]
    if not opened:
        return None
    state = user.get('solo_heart_demon')
    if 'solo_heart_demon' not in user and len(opened) == 1:
        row = opened[0]
        if row.get('start_time', 0) > 0 and 'stop_time' in row:
            state = dict(open_edition=row['activity_id'], challenge_stage=0, info_list=[], obtained_reward_list=[])
    if not isinstance(state, dict):
        return None
    edition, phase = state.get('open_edition'), state.get('challenge_stage')
    if type(edition) is not int or type(phase) is not int or phase not in (0, 1):
        return None
    current = next((row for row in opened if row['activity_id'] == edition), None)
    if not current:
        return None
    if current.get('start_time', 0) > 0 and 'stop_time' in current:
        days = business_day(now) - business_day(current['start_time'])
        if days >= 14:
            return None
        if days >= 7:
            phase = 1
    games, rewards = solo_heart_catalog()
    history, rows = state.get('obtained_reward_list'), state.get('info_list')
    if (edition not in games or not isinstance(rows, list) or not isinstance(history, list)
            or any(type(i) is not int or i not in rewards for i in history) or len(set(history)) != len(history)):
        return None
    seen, info = set(), []
    for row in rows:
        if not isinstance(row, dict) or any(type(row.get(k)) is not int or not 0 <= row[k] <= 0xffffffff
                                            for k in _FIELDS):
            return None
        level = row['difficulty']
        if level not in games[edition]['levels'] or level in seen or row['challenge_state'] > 2:
            return None
        seen.add(level)
        info.append({k: row[k] for k in _FIELDS})
    return dict(open_edition=edition, challenge_stage=phase, info_list=info, obtained_reward_list=history)


def solo_heart_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录恢复 75001 的三个难度记录与本期已领普通奖励."""
    page = _page(user, activities)
    return [(75001, page)] if page else []


def check_solo_heart_battle(user: dict, common: dict, stage: int) -> int:
    """按本期关卡限制单人出战, 失序难度只允许指定试用修正者."""
    page = _page(user, build_available_activities())
    if not page or page['challenge_stage'] != 0 or common.get('activity_id', 0) not in (0, page['open_edition']):
        raise ValueError('单人心象梦魇不在挑战期')
    if common['dest'] != stage or common.get('battle_times', 0) not in (0, 1):
        raise ValueError('单人心象梦魇关卡或倍率无效')
    game = solo_heart_catalog()[0][page['open_edition']]
    team = activity_battle_team(common, game['trials'])
    for difficulty, dest in game['stages']:
        if dest == stage:
            if len(team) != 1 or difficulty == 3 and team[0].kind != 2:
                raise ValueError('单人心象梦魇出战队伍无效')
            user.setdefault('solo_heart_demon', page)
            return difficulty
    raise ValueError('单人心象梦魇关卡不属于本期')


def complete_solo_heart_battle(user: dict, difficulty: int, result: int, info: dict) -> int | None:
    """累计有效参战的闪避, 胜利按配置计算本地时间和受击分, 最佳局独立留档."""
    if result not in (1, 2):
        return None
    records = activity_battle_records(info)
    state = user['solo_heart_demon']
    rows = state['info_list']
    row = next((r for r in rows if r['difficulty'] == difficulty), None)
    if row is None:
        row = dict.fromkeys(_FIELDS, 0)
        row['difficulty'] = difficulty
        rows.append(row)
    row['max_extremely_dodge_times'] = min(0xffffffff, row['max_extremely_dodge_times'] + records.get(8, 0))
    if result == 2:
        row['challenge_state'] = max(row['challenge_state'], 1)
        return None
    elapsed = activity_battle_millis(info)
    hits, damage = records.get(61, info.get('4', 0)), info.get('5', 0)
    if any(type(value) is not int or not 0 <= value <= 0xffffffff for value in (hits, damage)):
        raise ValueError('单人心象梦魇受击统计无效')
    rule = solo_heart_catalog()[0][state['open_edition']]['score']
    time_rate, time_limit = rule['time']
    hit_rate, hit_limit = rule['hits']
    score = rule['base'] + max(0, time_limit - elapsed * time_rate) + max(0, hit_limit - hits * hit_rate)
    seconds = elapsed // 1000
    first = row['challenge_state'] != 2
    if first or score > row['max_score']:
        row.update(max_score=score, best_seconds=seconds, best_hits=hits)
    for key, value in (('shortest_battle_clear_time', seconds), ('least_injure_num', damage), ('least_hit_num', hits)):
        if first or value < row[key]:
            row[key] = value
    row['challenge_state'] = 2
    return score


def _earned(rows: list[dict], tier: dict) -> bool:
    """参与按指定难度判断, 通关、限时与评分按已通关记录判断."""
    kind, need = tier['kind'], tier['need']
    for row in rows:
        if kind == 11002 and row['difficulty'] == need and row['challenge_state'] > 0:
            return True
        if kind == 11004 and row['max_extremely_dodge_times'] > need:
            return True
        if row['challenge_state'] != 2:
            continue
        if kind == 11001 and row['difficulty'] >= need:
            return True
        if kind == 11003 and row['shortest_battle_clear_time'] < need:
            return True
        if kind == 11005 and row['max_score'] > need:
            return True
    return False


def solo_heart_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """核验整批普通任务, 保留请求顺序合并物品并更新领取历史."""
    ids = request['reward_list']
    page = _page(user, build_available_activities())
    if command != 75002 or not page or not ids or len(ids) != len(set(ids)):
        raise ValueError('单人心象梦魇未开放或领奖列表无效')
    _, rewards = solo_heart_catalog()
    history = page['obtained_reward_list']
    items = []
    for key in ids:
        tier = rewards.get(key)
        if not tier or key in history or not _earned(page['info_list'], tier):
            raise ValueError('单人心象梦魇奖励无效、未达成或已领取')
        items.extend(dict(id=item, num=num) for item, num in tier['items'])
    gains = give_items(user, items)
    history.extend(ids)
    return dict(result=0, reward_list=gains), inventory_pushes(user)
