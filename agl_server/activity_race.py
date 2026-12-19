"""升阶回廊按子活动保存关卡、词缀、首领积分和领奖历史。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_collection import owned_characters
from .item_catalog import give_items
from .resident_catalog import resident_rows
from .resident_points import point_reward_history, point_reward_index


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """把掉落池中的词缀类型映射到客户端使用的五级配置编号。"""
    data = read_client_data("""(function()
        local pool=require('ActivityAffixPoolCfg')
        local levels=require('ActivityRaceAffixLevelUpCfg')
        local chains={}
        for _,id in ipairs(levels.all) do
            chains[tostring(pool[id].affix[1])]=levels[id].affix_list
        end
        return {chains=chains,score=require('GameSetting').race_boss_point_cal.value}
    end)()""")
    result = {}
    for row in resident_rows('ActivityRaceCfg'):
        chains = [data['chains'][str(kind)] for kind in row['buff_pool']]
        row['chains'] = {chain[0]: chain for chain in chains}
        row['base'] = {key: chain[0] for chain in chains for key in chain}
        row['formula'] = data['score']
        row['limit'] = max(point_reward_index()[key]['need'] for key in row['task_list_id'])
        result[row['activity_id']] = row
    return result


def _active(activities: list[dict]) -> dict:
    """同时检查主活动、子活动的模板、隶属关系和窗口。"""
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities if row['template'] in (150, 151)
              and row.get('state') == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not opened:
        return {}
    result = {}
    for key, cfg in _catalog().items():
        parent = opened.get(cfg['main_activity_id'], {})
        if (parent.get('template') == 150 and opened.get(key, {}).get('template') == 151
                and key in parent['sub_activity_id_list']):
            result[key] = cfg
    return result


def _read(user: dict, cfg: dict) -> dict:
    """验证关卡前缀、词缀等级、分数和领奖资格，查询不初始化存档。"""
    raw = user.get('activity_race', {})
    if not isinstance(raw, dict):
        raise ValueError('升阶回廊存档无效')
    entry = raw.get(str(cfg['activity_id']), {})
    if not isinstance(entry, dict):
        raise ValueError('升阶回廊子活动无效')
    state = dict(boss_challenge_score=0, total_score=0)
    state.update(entry)
    for field in ('clear_progress', 'affix_list', 'admitted_award_list'):
        values = entry.get(field, [])
        if (not isinstance(values, list) or any(type(key) is not int for key in values)
                or len(set(values)) != len(values)):
            raise ValueError('升阶回廊进度无效')
        state[field] = list(values)
    stages = cfg['stage_list']
    clears = state['clear_progress']
    bases = {cfg['base'].get(key) for key in state['affix_list']}
    best, total = state['boss_challenge_score'], state['total_score']
    maximum = sum(cfg['formula'][:2])
    if (clears != stages[:len(clears)] or None in bases or len(bases) != len(state['affix_list'])
            or type(best) is not int or type(total) is not int or not 0 <= best <= maximum
            or not best <= total < cfg['limit'] + maximum or total and len(clears) != len(stages)):
        raise ValueError('升阶回廊关卡、词缀或分数无效')
    for key in state['admitted_award_list']:
        _tier(cfg, state, key)
    return state


def _tier(cfg: dict, state: dict, key: int) -> dict:
    """同一组奖励编号在各回廊独立领取，按配置区分最高分和累计分。"""
    tier = point_reward_index().get(key)
    if not tier or tier['activity_id'] != cfg['main_activity_id']:
        raise ValueError('回廊奖励归属无效')
    if key in cfg['task_list']:
        score = state['boss_challenge_score']
    elif key in cfg['task_list_id']:
        score = state['total_score']
    else:
        raise ValueError('未知回廊奖励')
    if score < tier['need']:
        raise ValueError('回廊积分不足')
    return tier


def _page(user: dict, cfg: dict) -> dict:
    """从连续通关记录计算可进入关卡，按实际关卡编号下发。"""
    info = _read(user, cfg)
    info['chapter_progress'] = cfg['stage_list'][:len(info['clear_progress']) + 1]
    return {'result': 0, 'activity_id': cfg['activity_id'], 'info': info}


def activity_race_pushes(user: dict, activities: list[dict]) -> list:
    """登录按配置顺序恢复可见子活动，单个异常存档不阻断其他回廊。"""
    pages = []
    for cfg in _active(activities).values():
        try:
            pages.append((61041, _page(user, cfg)))
        except ValueError:
            continue
    return pages


def activity_race_query(user: dict, activity: int) -> dict:
    """只读查询一个子活动，无效时返回原请求编号。"""
    cfg = _active(build_available_activities()).get(activity)
    if cfg:
        try:
            return _page(user, cfg)
        except ValueError:
            pass
    return {'result': 1, 'activity_id': activity}


def activity_race_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """与通用积分旧记录防重，和物品在同一份副本中落盘。"""
    activity, key = request['activity_id'], request['reward_id']
    cfg = _active(build_available_activities()).get(activity)
    if not cfg or command != 61042:
        raise ValueError('升阶回廊未开放')
    state = _read(user, cfg)
    tier = _tier(cfg, state, key)
    resident = user.get('resident', {})
    history, valid = point_reward_history(resident.get('point_rewards', []) if isinstance(resident, dict) else None)
    if not valid or key in history or key in state['admitted_award_list']:
        raise ValueError('回廊积分奖励已领取或历史损坏')
    rewards = give_items(user, [{'id': item, 'num': num} for item, num in tier['reward_item_list']])
    state['admitted_award_list'].append(key)
    user.setdefault('activity_race', {})[str(activity)] = state
    return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)


def prepare_activity_race(user: dict, common: dict) -> int:
    """按子活动内序号解锁，只允许本神系的已拥有角色，首领限单场。"""
    cfg = _active(build_available_activities()).get(common.get('activity_id'))
    position = common['dest']
    if not cfg or not 1 <= position <= len(cfg['stage_list']):
        raise ValueError('回廊未开放或序号错误')
    state = _read(user, cfg)
    if (position > len(state['clear_progress']) + 1
            or position == len(cfg['stage_list']) and common.get('battle_times', 0) > 1):
        raise ValueError('回廊关卡未解锁或首领倍率无效')
    allowed = {hero['id'] for hero, data in owned_characters(user) if data['race'] == cfg['race_id']}
    team = [row for row in common.get('hero_list', []) if row.get('hero_id')]
    if (not 1 <= len(team) <= 3 or len({row['hero_id'] for row in team}) != len(team)
            or any(row.get('hero_type') != 1 or row['hero_id'] not in allowed for row in team)):
        raise ValueError('回廊队伍神系、角色或人数无效')
    return cfg['stage_list'][position - 1]


def _boss_score(common: dict, cfg: dict, result: int, info: dict) -> int:
    """按上报角色总伤害占首领血量的比例计分，胜利才加整秒时间分。"""
    elapsed = info.get('2', 0)
    if not 0 < elapsed <= 0x7fffffff:
        raise ValueError('回廊战斗用时无效')
    members = {row['hero_id'] for row in common['hero_list'] if row['hero_id']}
    seen = set()
    damage = 0
    for row in info.get('characters', []):
        hero, amount = row.get('1', 0), row.get('4', 0)
        if not hero and not amount:
            continue
        if type(hero) is not int or hero not in members or hero in seen or type(amount) is not int or not 0 <= amount < 2**63:
            raise ValueError('回廊首领战报无效')
        seen.add(hero)
        damage += amount
    if not seen:
        raise ValueError('回廊首领缺少角色战报')
    base, bonus, penalty = cfg['formula']
    timed = max(0, bonus - elapsed // 1000 * penalty) if result == 1 else 0
    return int(min(damage / cfg['boss_hp'][0], 1) * base + timed)


def complete_activity_race(user: dict, battle: dict, result: int, info: dict, times: int) -> None:
    """普通关掉落基础词缀并逐级升级，首领非退出场次更新最高分和封顶前累计分。"""
    common = battle['common']
    activity, stage = common['activity_id'], battle['config']['id']
    cfg = _catalog()[activity]
    state = _read(user, cfg)
    if stage == cfg['stage_list'][-1]:
        if result not in (1, 2):
            return
        score = _boss_score(common, cfg, result, info)
        state['boss_challenge_score'] = max(state['boss_challenge_score'], score)
        if state['total_score'] < cfg['limit']:
            state['total_score'] += score
    elif result == 1:
        drops = []
        for _ in range(times):
            options = [base for base, chain in cfg['chains'].items() if chain[-1] not in state['affix_list']]
            if not options:
                break
            base = random.choice(options)
            chain = cfg['chains'][base]
            drops.append(base)
            for index, key in enumerate(state['affix_list']):
                if key in chain:
                    state['affix_list'][index] = chain[chain.index(key) + 1]
                    break
            else:
                state['affix_list'].append(base)
        battle['race_drops'] = {'nothing': 0, 'affix_list': drops}
    else:
        return
    if stage not in state['clear_progress']:
        state['clear_progress'].append(stage)
    user.setdefault('activity_race', {})[str(activity)] = state
