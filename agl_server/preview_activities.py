"""从本地玩法的已结算记录恢复预览任务, 不初始化未参与的活动."""

import time

from .resident_catalog import resident_config, resident_rows


PREVIEW_COMMANDS = {
    28820: (310002,), 61048: (50103, 50104), 65424: (2101,), 68104: (50409,),
    76006: (50410,), 76010: (50411,), 78052: (2301, 2303), 79002: (310201,), 79102: (171002, 171003),
    79414: (172002,), 79511: (170003,), 80100: (50412,), 83132: (50430,),
    84212: (170004,), 84222: (170004,), 84332: (423001, 423003), 85028: (163001,),
    86002: (170003,), 86006: (170004,), 86014: (170004,),
    89002: (350002,), 89006: (350005,), 89402: (392001,),
    89604: (411008,), 89612: (411008,), 89616: (411009,),
    89702: (422001, 422002), 89708: (422002,),
}
PREVIEW_BATTLES = {60: (2201,), 68: (391001,), 71: (51312,), 72: (162001,),
                   73: (161010, 50414), 74: (50103, 50104, 180002), 81: (50421,),
                   84: (330001,), 87: (350001, 350005), 92: (400002, 400003, 400004)}
_BLOCK_SEASONS = {292001: 293231, 332001: 333231, 4020001: 4032301}
_CLEAR_KINDS = {162001: 72, 161010: 73, 180002: 74, 391001: 68}


def _clear_count(user: dict, kind: int, stage: int) -> int:
    """只读结算事务保存的非负胜场, 缺档为零, 损坏记录不参与任务恢复."""
    value = user.get('battle_progress', {}).get(f'{kind}:{stage}', {}).get('clear_times', 0)
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError('预览任务通关次数无效')
    return value


def _swimsuit_count(user: dict, cfg: dict) -> int:
    """热音舞步按本期难度的唯一地图累计胜场, 七个角色入口不重复累计同一地图."""
    from .swimsuit_battle import swimsuit_battle_catalog
    if cfg['activity_id'] != 282001 or len(cfg['additional_parameter']) != 1:
        return 0
    subtype = cfg['additional_parameter'][0]
    stages = {row['stage'] for row in swimsuit_battle_catalog()['entries']
              if row['parent'] == 282951 and row['subtype'] == subtype}
    return sum(_clear_count(user, 71, stage) for stage in stages)


def _block_progress(user: dict, cfg: dict) -> int:
    """无尽模式用本期配置的真实关卡, 普通关校验通关标记与同局技能."""
    from .block_challenge import _catalog, _cleared
    parent = _BLOCK_SEASONS.get(cfg['activity_id'])
    state = user.get('block_challenge', {}).get(str(parent), {})
    if not state.get('missions'):
        return 0
    season = _catalog()[0][parent]
    params = cfg['additional_parameter']
    if cfg['condition'] == 171002 and params == [1]:
        return state['missions'].get(str(season['endless']), {}).get('max_score', 0)
    if cfg['condition'] == 171003 and params[0] in season['stages']:
        return int(_cleared(state, params[0], skills=params[1]))
    return 0


def _music_progress(music: dict, params: list) -> int:
    """按结算上限筛选已完成的乐曲, 评价仍使用配置原分数作为准确率基准."""
    from .resident_music import music_grades, music_score_limit
    songs = {row['id']: row for row in resident_rows('ActivityMusicCfg') if row['activity_id'] == params[0]}
    for row in music.get('challenge_info', []):
        song = songs.get(row['id'])
        if not song or row['sign'] not in (1, 2, 3):
            continue
        if not 0 <= row['score'] <= music_score_limit(song['total_score']):
            continue
        if len(params) == 1:
            return 1
        grades = music_grades()
        if (song['difficult'] == params[1] and 1 <= params[2] <= len(grades)
                and row['score'] * 100 >= song['total_score'] * grades[params[2] - 1]):
            return 1
    return 0


def _section_stars(user: dict, resident: dict, section: int) -> int:
    """珠绣按有效关卡目标计数, 泡泡仅累计指定分区已完成且分数与星级一致的关卡."""
    from .stage_minigames import SNAKE, _snake_page
    if section == SNAKE:
        return sum(row['target'] for row in _snake_page(user)['stage_list'])
    blister = resident.get('sidegames', {}).get('blister', {})
    cleared = set(blister.get('finish_list', []))
    scores = blister.get('scores', {})
    total = 0
    for stage in resident_rows('ActivityBubbleCfg'):
        if stage['activity_id'] != section or stage['id'] not in cleared:
            continue
        record = scores.get(str(stage['id']), {})
        score = record.get('value')
        if type(score) is int and score >= 0:
            stars = sum(score >= level for level in stage['score_level'])
            if stars == record.get('star'):
                total += stars
    return total


def _pub_progress(pub: dict, condition: int, params: list) -> int:
    """分别核对已通关剧情、困难子关和已学会的料理, 重复记录不叠加."""
    if condition == 350001:
        return int(params[0] in pub.get('battle_stage_list', []))
    if condition == 350002:
        hard = {row['stage_id'][1] for row in resident_rows('SummerPubLevelCfg')
                if row['type'] == 2 and len(row['stage_id']) == 2}
        return len(hard.intersection(pub.get('stage_list', [])))
    recipes = {row['id'] for row in resident_rows('SummerPubCookCfg')}
    return len({row['stage_id'] for row in pub.get('cook_stage_list', [])
                if row['state'] == 2 and row['stage_id'] in recipes})


def _rogue_progress(rogue: dict, condition: int, params: list) -> int:
    """诡谈挑战只认已通关的牌组难度或已完成的封盘, 不把开局或放弃算作成功."""
    if condition == 411008:
        return int(params[0] in rogue.get('story', {}).get('finish_thread_list', []))
    deck, difficulty = params
    if any(row['deck'] == deck and row['max_diff'] >= difficulty
           for row in rogue.get('challenge', {}).get('status_list', [])):
        return 1
    return int(any(run.get('battle_type') == 2 and run.get('closed') is True and run.get('completed') is True
                   and run.get('deck') == deck and run.get('diff', 0) >= difficulty
                   for run in rogue.get('runs', {}).values()))


def _fish_count(user: dict) -> int:
    """按去重且张数合法的鱼卡恢复钓鱼次数, 不使用每日计数或花札战绩."""
    from .kagutsuchi import _rules
    rules = _rules()
    seen, count = set(), 0
    for row in user.get('kagutsuchi', {}).get('fish_list', []):
        key, num = row['id'], row['num']
        if key in seen or key not in rules['species'] or type(num) is not int or not 1 <= num <= rules['copies']:
            return 0
        seen.add(key)
        count += num
    return count


def _cleared_minigame(user: dict, child: int, stage: int) -> int:
    """同一任务条件由多个玩法共用, 必须同时匹配子活动和关卡配置."""
    if child == 293356:
        from .kali import _rules
        row = _rules()['tug'].get(stage)
        return int(bool(row) and row['activity'] == child and stage in user.get('kali', {}).get('tug', []))
    if child == 3035706:
        from .water_pipe import _stages
        row = _stages().get(stage)
        status = user.get('water_pipe', {}).get(str(stage))
        return int(bool(row) and row['child'] == child and status in (1, 2))
    if child == 283121:
        from .resident_sidegames import tangram_solved
        saved = user.get('resident', {}).get('sidegames', {}).get('tangram', {})
        return int(tangram_solved(saved, child, stage))
    return 0


def _record_value(user: dict, cfg: dict) -> int:
    """从有效的出航、探索和关卡记录恢复进度, 不将库存、连胜或动画状态当作战果."""
    condition, params = cfg['condition'], cfg['additional_parameter']
    resident = user.get('resident', {})
    if condition in _CLEAR_KINDS:
        return int(len(params) == 1 and _clear_count(user, _CLEAR_KINDS[condition], params[0]) > 0)
    if condition == 50414 and len(params) == 1:
        row = resident_config('ActivityCatchDuckCfg', params[0])
        return int(row['type'] == 1 and _clear_count(user, 73, row['stage_id']) > 0)
    if condition == 51312:
        return _swimsuit_count(user, cfg)
    if condition == 50421 and len(params) == 2:
        from .dodge_barrage import _progress
        record = _progress(user, params[0])
        return int(record.get('clear_times', 0) > 0 and record.get('clear_point', 0) >= params[1])
    if condition == 310201 and cfg['activity_id'] == 312002 and len(params) == 1:
        score = user.get('marble', {}).get('312791', {}).get('endless', 0)
        return int(type(score) is int and params[0] <= score <= 0xffffffff)
    if condition == 2101 and params[1] == 1:
        score = user.get('snowball', {}).get('scores', {}).get(str(params[0]), 0)
        return int(params[2] <= score <= 2147483647)
    if condition == 2201:
        from .destroy_box import _catalog
        for key, game in _catalog()['game_rows'].items():
            if game['stage_id'] == params[0]:
                state = user.get('destroy_box', {}).get(str(game['main_activity_id']), {})
                return int(params[1] <= state.get('scores', {}).get(key, 0) <= 2147483647)
    if condition in (2301, 2303):
        from .combine_game import combine_game_facts
        days, completed, score = combine_game_facts(user)
        return days if condition == 2301 else int(completed and score >= params[0])
    if condition in (50103, 50104):
        return _music_progress(resident.get('music', {}), params)
    if condition == 50409 and 'sail_game' in user:
        from .sail_game import SAIL_ACTIVITY, _load
        return int(params[0] == SAIL_ACTIVITY and _load(user, int(time.time()))['serial'] >= params[1])
    if condition == 50410 and cfg['activity_id'] == 202002:
        return _fish_count(user)
    if condition == 50412:
        chapters = user.get('new_warchess', {}).get('chapters', {})
        return int(chapters.get(str(params[0]), {}).get('explore') == 100)
    if condition == 50430:
        collection = 'challenge_stage_list' if params[0] == 201 else 'wave_stage'
        return int(any(row['id'] == params[0] and row.get('is_clear') is True
                       for row in user.get('sim_business', {}).get(collection, [])))
    if condition == 163001:
        return int(params[0] in user.get('resident_board', {}).get('cleared', []))
    if condition == 170003:
        return _section_stars(user, resident, params[0])
    if condition == 170004:
        return _cleared_minigame(user, *params)
    if condition in (171002, 171003):
        return _block_progress(user, cfg)
    if condition == 172002 and params[1] == 1:
        page = user.get('marbles', {})
        return int(page.get('activity_id') == 303481 and any(row['id'] == params[0] for row in page['stage_list']))
    if condition == 310002:
        quests = user.get('resident_world', {}).get('quests', {})
        return int(quests.get(str(params[0]), {}).get('status') == 9)
    if condition == 330001:
        row = resident_config('SeaWarfareStageCfg', params[0], 'stage_id')
        return int(row['id'] in user.get('resident_world', {}).get('sea_stages', []))
    if condition in (350001, 350002, 350005):
        return _pub_progress(resident.get('pub', {}), condition, params)
    if condition == 392001:
        return int(params[0] in resident.get('pinball', {}).get('stage_list', []))
    if condition == 400002:
        return int(any(row['challenge_max_score'] >= params[0]
                       for row in resident.get('hodur', {}).get('challenge_stage_info', [])))
    if condition == 400003:
        return int(any(count >= params[0] for count in resident.get('hodur_completed_affix_counts', [])))
    if condition == 400004:
        return int(any(boss['boss_id'] == params[0] for row in resident.get('hodur', {}).get('normal_stage_info', [])
                       for boss in row['normal_boss_id_list']))
    if condition in (411008, 411009):
        return _rogue_progress(user.get('resident_rogue', {}), condition, params)
    if condition == 422001:
        return int(params[0] in resident.get('vehicle', {}).get('stages', []))
    if condition == 422002:
        ids = {row['id'] for row in resident_rows('MergeBallBuffCfg') if len(row['reward']) == 2}
        return len({row['key'] for row in resident.get('vehicle', {}).get('unlock_buffs', []) if row['key'] in ids})
    race = resident.get('race', {})
    if condition in (423001, 423003) and race.get('activity_id') == 4343601:
        if condition == 423001:
            return int(params[0] in race.get('mission_list', []))
        return int(race.get('challenge_stage_info', {}).get('max_score', 0) >= params[0])
    return 0


def preview_activity_value(user: dict, cfg: dict) -> int:
    """旧档不兼容时只略过受影响的预览条件, 不改动原玩法记录."""
    try:
        value = _record_value(user, cfg)
        return value if type(value) is int and 0 <= value <= 2147483647 else 0
    except (KeyError, TypeError, ValueError, AttributeError):
        return 0
