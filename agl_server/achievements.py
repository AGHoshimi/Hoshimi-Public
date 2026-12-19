"""由账号和角色实际状态计算的成就进度、完成记录及批量领奖。"""

from collections import Counter
from functools import lru_cache
from time import time

from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_affinity import archive_data
from .hero_collection import owned_characters
from .hero_training_data import skill_level, training_catalog
from .item_catalog import give_items, item_catalog
from .profile_likes import profile_snapshot


@lru_cache(maxsize=1)
def _catalog() -> tuple[dict, dict, dict]:
    """仅读取可核实的公开成就，预换算权钥经验和五个技能的超越加级。"""
    cfg = read_client_data('''(function()
        local a, levels = require('AchievementCfg'), require('GameLevelSetting')
        local allowed = {[2]=true,[101]=true,[102]=true,[105]=true,[106]=true,
            [109]=true,[110]=true,[160]=true,[206]=true,[218]=true}
        local rows, bonuses = {}, {}
        for _, id in ipairs(a.all) do
            local v = a[id]
            if allowed[v.condition] and v.system == '' and v.is_hide == 0 then
                local p = v.parameter
                if not p[2] or p[1] == 0 then
                    local target = p[2] or p[1] or 0
                    if v.condition == 109 then
                        local exp = 0
                        for i=1,target-1 do exp = exp + levels[i].hero_love_exp end
                        target = exp
                    end
                    if v.condition == 206 then target = levels[target].weapon_lv_exp_sum end
                    rows[#rows+1] = {id=id, kind=v.condition, target=target, need=v.need, reward=v.reward}
                end
            end
        end
        local t, effects = require('HeroStarUpTemplateCfg'), require('HeroStarSkillCfg')
        for _, id in ipairs(t.all) do
            local v = t[id]
            local effect = effects[v.skill_id]
            if effect.type == 2 then
                local n = 0
                for _, pair in ipairs(effect.params) do
                    if pair[1] >= 1 and pair[1] <= 5 then n = n + pair[2] end
                end
                bonuses[#bonuses+1] = {template=v.template, stage=v.stage, amount=n}
            end
        end
        return {rows=rows, bonuses=bonuses}
    end)()''')
    rules, thresholds, bonuses = {}, {}, {}
    for row in cfg['rows']:
        rules[row['id']] = row
        thresholds.setdefault(row['kind'], set()).add(row['target'])
    for row in cfg['bonuses']:
        bonuses.setdefault(row['template'], []).append((row['stage'], row['amount']))
    return rules, thresholds, bonuses


def _progress(user: dict) -> dict[int, int]:
    """每个角色只统计一次，各档成就共用同一条件的计数。"""
    rules, thresholds, bonuses = _catalog()
    counts = Counter({(2, 0): user.get('level', 80)})
    records = training_catalog()['HeroRecordCfg']
    love = {i: int(row['exp']) for row in archive_data(user)
            for i in records[str(row['archive_id'])]['hero_id']}
    for hero, cfg in owned_characters(user):
        counts[101, cfg['race']] += 1
        counts[160, 0] += 1
        counts[160, cfg['rare']] += 1
        star = hero.get('star', 0)
        skills = sum(skill_level(hero, i) for i in cfg['skills'][:5])
        skills += sum(n for stage, n in bonuses.get(cfg['template'], ()) if star >= stage)
        attrs = hero.get('skill_attr_levels', {})
        attr = sum(attrs.get(str(i), hero.get('skill_attr_level', 0)) for i in range(1, 6))
        for kind, value in ((102, hero.get('level', 1)), (105, star), (106, skills),
                            (109, love.get(hero['id'], 0)), (110, hero.get('clear_times', 0)),
                            (206, hero.get('weapon_exp', 0)), (218, attr)):
            for target in thresholds.get(kind, ()):
                if value >= target:
                    counts[kind, target] += 1
    return {i: min(row['need'], counts[row['kind'], row['target']]) for i, row in rules.items()}


def _valid_record(record: dict) -> bool:
    """缺失或损坏的领取标记不能当作未领取。"""
    if not isinstance(record, dict):
        return False
    completed, claimed = record.get('achieve_time'), record.get('complete_flag')
    return (type(completed) is int and 0 < completed <= 0xffffffff
            and type(claimed) is int and claimed in (0, 1))


def _update_achievements(user: dict, previous: dict | None, rows: list | None) -> dict:
    """补记首次达标，领奖时只更新存档，不构造登录推送。"""
    records = user.setdefault('achievement_records', {})
    if not isinstance(records, dict):
        return {}
    rules = _catalog()[0]
    before = _progress(previous) if previous is not None else {}
    now = int(time())
    for i, progress in _progress(user).items():
        key = str(i)
        if key in records:
            if rows is None or previous is not None or not _valid_record(records[key]):
                continue
            progress = rules[i]['need']
        elif progress == rules[i]['need']:
            records[key] = {'achieve_time': now, 'complete_flag': 0}
        elif progress == before.get(i, 0):
            continue
        if rows is not None:
            record = records.get(key)
            rows.append({'id': i, 'progress': progress, 'achieve_time': record['achieve_time'] if record else 0,
                         'complete_flag': record['complete_flag'] if record else 0})
    return records


def achievement_rows(user: dict, previous: dict | None = None) -> list:
    """登录补记已经达标的成就，增量推送仅包含已变化的进度。"""
    rows = []
    _update_achievements(user, previous, rows)
    return rows


def achievement_pushes(previous: dict, user: dict) -> list:
    """在现有业务推送之后同步本次操作实际改变的成就。"""
    rows = achievement_rows(user, previous)
    return [(53003, {'achievement_progress': rows})] if rows else []


def claim_achievements(user: dict, request: dict) -> dict:
    """成就点数和其他物品随领奖标记一并提交，成就物语已读状态独立保存。"""
    ids = request.get('id', [])
    rules = _catalog()[0]
    if not ids or len(ids) > len(rules) or len(ids) != len(set(ids)):
        raise ValueError('成就列表无效')
    records = _update_achievements(user, None, None)
    rewards = []
    for i in ids:
        record = records.get(str(i))
        if i not in rules or not _valid_record(record) or record['complete_flag'] != 0:
            raise ValueError('成就不可领取')
        record['complete_flag'] = 1
        rewards.extend({'id': item, 'num': count} for item, count in rules[i]['reward'])
    items = give_items(user, rewards)
    pushes = inventory_pushes(user)
    if any(item_catalog()[item['id']]['type'] in (12, 13) for item in items):
        pushes.append((32009, profile_snapshot(user)))
    return {'result': 0, 'reward_list': items, 'inventory': pushes}
