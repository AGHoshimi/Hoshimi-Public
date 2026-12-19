"""神系收集与成就共用的可玩角色范围及收集奖励。"""

from collections import Counter
from functools import lru_cache

from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """只读取可玩角色和当前版本实际使用的神系档距、奖励。"""
    return read_client_data('''(function()
        local settings, cfg = require('GameSetting'), require('HeroCfg')
        local heroes = {}
        for _, id in ipairs(cfg.get_id_list_by_private[0]) do
            local h = cfg[id]
            heroes[tostring(id)] = {race=h.race, rare=h.rare, skills=h.skills, template=h.star_up_skill_template}
        end
        return {heroes=heroes, races=require('RaceEffectCfg').all,
                step=settings.hero_race_collect_each_tier.value[1],
                reward=settings.hero_race_collect_reward_list.value}
    end)()''')


def owned_characters(user: dict):
    """只按首条已解锁记录计数，排除皮肤占位和非可玩角色。"""
    heroes = _catalog()['heroes']
    seen = set()
    for hero in user.get('heroes', []):
        key = str(hero['id'])
        if key in heroes and key not in seen and hero.get('unlock', 1):
            seen.add(key)
            yield hero, heroes[key]


def _valid_collection(row: dict) -> bool:
    """按协议检查历史记录，不用当前版本的神系和档距过滤旧奖励。"""
    if not isinstance(row, dict):
        return False
    race, levels = row.get('race_type'), row.get('cnt_list')
    return (type(race) is int and 0 < race <= 0xffffffff and isinstance(levels, list)
            and all(type(n) is int and 0 < n <= 0xffffffff for n in levels))


def collection_rows(user: dict, *, claiming: bool = False) -> list:
    """登录只恢复有效行，领奖要求历史完整，防止覆盖损坏的已领记录。"""
    saved = user.get('hero_race_collect', [])
    if isinstance(saved, list):
        rows = [row for row in saved if _valid_collection(row)]
        if not claiming or len(rows) == len(saved):
            return rows
    if claiming:
        raise ValueError('神系收集记录无效')
    return []


def claim_collection(user: dict, request: dict) -> dict:
    """在账号副本上校验全部神系档位，任一重复或未达标都取消整批。"""
    cfg = _catalog()
    counts = Counter(hero['race'] for _, hero in owned_characters(user))
    received = {}
    for row in collection_rows(user, claiming=True):
        received.setdefault(row['race_type'], set()).update(row['cnt_list'])
    tiers = 0
    for row in request.get('collect_info_list', []):
        race = row['race_type']
        if race not in cfg['races'] or not row.get('cnt_list'):
            raise ValueError('神系或档位列表无效')
        claimed = received.setdefault(race, set())
        for n in row['cnt_list']:
            if n <= 0 or n % cfg['step'] or n > counts[race] or n in claimed:
                raise ValueError('神系收集档位不可领取')
            claimed.add(n)
            tiers += 1
    if not tiers:
        raise ValueError('神系收集列表为空')
    items = give_items(user, [{'id': i, 'num': n * tiers} for i, n in cfg['reward']])
    user['hero_race_collect'] = [{'race_type': race, 'cnt_list': sorted(received[race])}
                                 for race in sorted(received)]
    return {'result': 0, 'item_list': items, 'inventory': inventory_pushes(user)}
