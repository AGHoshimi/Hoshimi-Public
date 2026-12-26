"""预览任务的角色培养、玩法存档和首次胜利事件. 次数条件不从历史最高分反推."""

from .hero_collection import owned_characters
from .hero_training_data import training_catalog


RECORD_CONDITIONS = (17003, 50003, 50432, 411001)
MYTHIC_CONDITIONS = (452, 454, 1004, 1005, 1006, 1015)
VICTORY_CONDITIONS = MYTHIC_CONDITIONS + (470, 472, 490, 496, 498, 1011, 190001, 190002, 370001, 370002, 370003)


def preview_growth_value(user: dict, cfg: dict) -> int:
    """只统计已解锁的可玩角色, 同一角色的五个属性槽各取一次当前强化等级."""
    if cfg['condition'] == 2:
        level = user.get('level', 0)
        return level if type(level) is int and level > 0 else 0
    target, need = cfg['additional_parameter']
    maximum = training_catalog()['settings']['hero_skill_attr_level_max'][0] if cfg['condition'] == 218 else 0
    count = 0
    for hero, _ in owned_characters(user):
        if target and hero['id'] != target:
            continue
        if cfg['condition'] == 102:
            value = hero.get('level', 0)
        else:
            levels = hero.get('skill_attr_levels', {})
            if not isinstance(levels, dict):
                continue
            attrs = [levels.get(str(index), hero.get('skill_attr_level', 0)) for index in range(1, 6)]
            if not all(type(level) is int and 0 <= level <= maximum for level in attrs):
                continue
            value = sum(attrs)
        if type(value) is int and value >= need:
            count += 1
    return count


def preview_reforge_chapter(user: dict, chapter: int) -> int:
    """危机预演必须归档本章和所有前置章, 不把刚完成的波次算作整章通关."""
    from .reforge import _catalog
    state = user.get('reforge', {})
    finished = state.get('finished') if isinstance(state, dict) else None
    if not isinstance(finished, list):
        return 0
    passed = {row['stage_id'] for row in finished if isinstance(row, dict) and type(row.get('stage_id')) is int
              and type(row.get('times')) is int and row['times'] > 0}
    complete = {0}
    for key, rule in _catalog()['chapters'].items():
        if rule['front'] in complete and rule['levels'] and passed.issuperset(rule['levels']):
            complete.add(key)
    return int(chapter > 0 and chapter in complete)


def _arena_score(user: dict, attribute: int) -> int:
    """匹配灰盒测试配置的属性, 只接受通过轮次校验且有实际编队的擂台成绩."""
    from .attribute_arena import _arena_page, attribute_arena_catalog
    page = _arena_page(user, {'activity_id': 212551})
    if not page:
        return 0
    games = attribute_arena_catalog()[212551, page['rounds']]
    return max((row['score'] for row in page['arena_list']
                if row['team_list'] and games[row['id']]['attribute'] == attribute), default=0)


def _area_result(user: dict, params: list) -> int:
    """累计调查进度按分区读取, 单关积分按主活动和真实关卡共同定位分区."""
    from .area_battle import _page, area_battle_catalog
    catalog = area_battle_catalog()
    if len(params) == 2:
        area, target = params
        if area not in catalog:
            return 0
        page, _ = _page(user, area, catalog[area])
        return int(page['acc_challenge_value'] >= target)
    parent, stage, target = params
    for area, rule in catalog.items():
        if rule['parent'] == parent and stage in rule['stages']:
            _, stages = _page(user, area, rule)
            return int(stages.get(stage, {}).get('point', 0) >= target)
    return 0


def preview_record_value(user: dict, cfg: dict, kind: int = 0) -> int:
    """恢复有明确活动归属的成绩, 缺档或损坏时不推进, 也不影响其他预览任务."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    try:
        if condition == 17003 and cfg['activity_id'] == 212001 and kind in (0, 62):
            return _arena_score(user, params[0])
        if condition == 50003 and kind in (0, 45):
            from .affix_select import affix_select_points
            return int(affix_select_points(user, params[0]) >= params[1])
        if condition in (50432, 411001) and kind in (0, 80):
            return _area_result(user, params)
    except ValueError:
        return 0
    return 0


def _abyss_layer(user: dict, level: int, stage: int) -> bool:
    """仅在本场属于目标层且整层真实通关时推进, 不以已解锁层或曾领奖代替."""
    from .abyss import abyss_catalog
    from .battle_progress import progress
    for layer in abyss_catalog()['layers']:
        if layer['level'] != level:
            continue
        stages = [entry[1] for entry in layer['stage_list']]
        if stage not in stages:
            return False
        for key in stages:
            clears = progress(user, 1003, key).get('clear_times')
            if type(clears) is not int or clears <= 0:
                return False
        return True
    return False


def _core_challenge_clear(battle: dict, condition: int, params: list) -> bool:
    """只认本场挑战关选择的积分和增益词缀, 总分使用本次写入锁队后的合计."""
    snapshot = battle.get('core_challenge', {})
    if not snapshot.get('challenge') or battle['common']['dest'] != params[0]:
        return False
    if condition == 370001:
        return True
    if condition == 370003:
        return snapshot.get('total', 0) >= params[1]
    (penalties, minimum), (bonuses, maximum) = params[1]
    selected = set(snapshot['selected'])
    return len(selected.intersection(penalties)) >= minimum and len(selected.intersection(bonuses)) <= maximum


def _mythic_clear(user: dict, battle: dict, cfg: dict) -> bool:
    """末路胜利核验两队总用时和阵容, 同调任务仅前三项明确允许更高怨念等级."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    count = battle['mythic'].get('completed_teams', 0)
    if count not in (1, 2):
        return False
    difficulty = battle['final_difficulty']
    if condition == 452:
        return params == [difficulty]
    if condition == 454:
        return params == [1, difficulty, 0]
    if condition == 1015:
        allow_higher = cfg['id'] in (150240, 150259, 150275)
        if len(params) != 2 or difficulty < params[1] or difficulty > params[1] and not allow_higher:
            return False
    elif difficulty != 20:
        return False
    runs = user['mythic_final_runs'][str(difficulty)]
    teams = [runs[str(index)] for index in range(1, count + 1)]
    if condition in (1004, 1006):
        times = [team.get('elapsed_ms') for team in teams]
        if (len(params) != 3 or any(type(value) is not int or value <= 0 for value in times)
                or sum(times) > params[2] * 1000):
            return False
    for team in teams:
        formation = team.get('formation')
        if not isinstance(formation, dict):
            continue
        heroes = formation.get('heroes')
        if not isinstance(heroes, list) or not heroes or not params:
            continue
        if condition == 1006:
            if params[1] == 0 and params[0] in heroes[1:]:
                return True
        elif heroes[0] == params[0]:
            if condition == 1004 and formation.get('suit') == params[1]:
                return True
            if condition in (1005, 1015) and formation.get('module') == 3:
                return True
    return False


def preview_victory_matches(user: dict, cfg: dict, battle: dict, stage: int) -> bool:
    """按首次胜利的黑区整轮、梦境开战选项、当场介质成绩和活动关卡计次, 不借历史最高分补次数."""
    from .battle_data import _resolve_battle_hero_id
    condition, params = cfg['condition'], cfg['additional_parameter']
    common = battle['common']
    kind = common['type']
    if condition in MYTHIC_CONDITIONS:
        return kind == 35 and _mythic_clear(user, battle, cfg)
    if condition in (470, 472):
        if kind != 100:
            return False
        dream = battle['dream']
        if condition == 470:
            return params == [dream['advance_id'], 0]
        return (len(params) == 3 and params[0] == 1 and dream['advance_id'] >= params[1]
                and dream['options'].get('diffculty_index', 1) == params[2])
    if condition == 1011:
        record = battle.get('seizure_settlement', {})
        return kind == 53 and record.get('is_valid') is True and len(params) == 1 and record['score'] >= params[0]
    if condition == 490:
        return kind == 1003 and _abyss_layer(user, params[0], stage)
    if condition in (370001, 370002, 370003):
        return kind in (88, 90, 91) and stage == params[0] and _core_challenge_clear(battle, condition, params)
    if condition in (190001, 190002):
        if kind != 1009 or stage != params[0] or common['activity_id'] != 283411:
            return False
        if condition == 190001:
            return battle['affix_select']['point'] >= params[1]
        heroes = [params[1]]
    elif condition in (496, 498) and kind == 67:
        from .challenge_data import core_cycle_info
        boss, minimum = params[-2:]
        rules = core_cycle_info()[0]
        if not any(row['id'] == common['dest'] and row['stage_id'] == stage and row['boss_type'] == boss
                   and row['difficult'] >= minimum and row['stage_type'] == 0 for row in rules):
            return False
        if condition == 496:
            return True
        heroes = params[0]
    else:
        return False
    return any(_resolve_battle_hero_id(row['hero_id'], row['hero_type']) in heroes
               for row in common['hero_list'] if row['hero_id'])
