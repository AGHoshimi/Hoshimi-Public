"""按开放模板和隶属关系查找活动榜, 不跨活动复用同一关卡的成绩."""

import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .local_rank import _Record


def _rank_hero(template: int) -> int:
    """只将业务目录验证过的试用模板投影为实际英雄."""
    return read_client_data(f"require('HeroStandardSystemCfg')[{template}]")['hero_id']


def _box_board(parent: int, opened: dict) -> tuple:
    """破箱只读取对应特殊关, 旧总分没有出战证据时不推算角色榜."""
    from .destroy_box import _catalog
    games = [row for row in _catalog()['game_rows'].values() if row['activity_id'] == parent
             and row['difficult'] == 9 and opened.get(row['main_activity_id'], {}).get('template') == 236]
    if len(games) != 1:
        return (), None
    game = games[0]
    trials = {key: _rank_hero(key) for key in game['trial_hero']}

    def box_scores(account: dict) -> dict:
        """单角色分不能超过同一关的已提交最高分."""
        state = account.get('destroy_box', {}).get(str(game['main_activity_id']), {})
        key = str(game['id'])
        maximum = state.get('scores', {}).get(key, 0)
        if type(maximum) is not int or not 0 < maximum <= 2147483647:
            return {}
        records = state.get('trial_scores', {}).get(key, {})
        scores = {0: _Record(maximum)}
        for template, hero in trials.items():
            score = records.get(str(template), 0)
            if type(score) is int and 0 < score <= maximum:
                scores[template] = _Record(score, heroes=(hero,))
                if score == maximum and not scores[0].heroes:
                    scores[0] = scores[template]
        return scores

    return (0, *trials), box_scores


def _arena_board(user: dict, parent: dict) -> tuple:
    """只比较请求人当前业务日的同轮擂台, 无固定窗口时沿用已存轮次."""
    from .attribute_arena import _arena_page
    active = _arena_page(user, parent)
    if not active:
        return (), None
    indexes = {row['index']: row['id'] for row in active['arena_list']}

    def arena_scores(account: dict) -> dict:
        """使用同一擂台保存的分数和阵容, 已重置的队伍不上榜."""
        page = _arena_page(account, parent)
        if not page or page['rounds'] != active['rounds']:
            return {}
        scores = {}
        for row in page['arena_list']:
            if indexes.get(row['index']) == row['id'] and row['score']:
                heroes = tuple(_rank_hero(member['hero_id']) if member['hero_type'] == 2 else member['hero_id']
                               for member in row['team_list'])
                scores[row['index']] = _Record(row['score'], heroes=heroes)
        return scores

    return tuple(sorted(indexes)), arena_scores


def _activity_board(user: dict, activity: int) -> tuple:
    """同一批排期中必须同时存在开放榜和唯一所属玩法, 无来源时返回榜单不可用."""
    activities = build_available_activities()
    now = int(time.time())
    opened = {row['activity_id']: row for row in activities if row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    template = opened.get(activity, {}).get('template')
    parents = {153: 150, 225: 224, 238: 237, 256: 255, 324: 323, 347: 0, 394: 393, 404: 403, 418: 417, 434: 433}
    matches = [key for key, row in opened.items() if row['template'] == parents.get(template)
               and activity in row.get('sub_activity_id_list', [])]
    if len(matches) != 1:
        return (), None
    parent = matches[0]
    if template == 434:
        from .activity_periods import neural_period
        current, start = neural_period()
        if current == parent:
            def neural_scores(account: dict) -> dict:
                """相同主题再次轮换时仍需核对周期起点."""
                state = account.get('neural_matrix', {})
                if state.get('activity_id') == current and state.get('period_start') == start:
                    return {0: _Record(state.get('max_point', 0))}
                return {}

            return (0,), neural_scores
    elif template in (394, 404, 418):
        from .core_challenge import _opened, _state
        edition = next((entry for entry in _opened(activities) if entry[0]['id'] == parent), None)
        if edition:
            return (0,), lambda account: {0: _Record(_state(account, edition)['max_point'])}
    elif template == 324:
        from .block_challenge import _catalog, _cleared
        season = _catalog()[0].get(parent)
        if season:
            def block_scores(account: dict) -> dict:
                """只取当季无尽关的已通关纪录."""
                state = account.get('block_challenge', {}).get(str(parent), {})
                stage = season['endless']
                if _cleared(state, stage):
                    return {0: _Record(state['missions'][str(stage)]['max_score'])}
                return {}

            return (0,), block_scores
    elif template == 153:
        from .activity_race import _active, _read
        courses = [cfg for cfg in _active(activities).values() if cfg['main_activity_id'] == parent]
        if courses:
            return (0,), lambda account: {0: _Record(sum(_read(account, cfg)['boss_challenge_score'] for cfg in courses))}
    elif template == 347:
        from .area_battle import area_battle_catalog, _page
        area = area_battle_catalog().get(parent)
        if area and opened.get(area['parent'], {}).get('template') == 342:
            def area_scores(account: dict) -> dict:
                """分区最高分只展示该次挑战留存的实际角色, 不猜测旧记录阵容."""
                page, _ = _page(account, parent, area)
                team = account.get('area_battle', {}).get(str(parent), {}).get('best_heroes')
                heroes = tuple(team) if isinstance(team, list) and len(team) <= 3 else ()
                return {0: _Record(page['max_challenge_value'], heroes=heroes)}

            return (0,), area_scores
    elif template == 225:
        from .advance_trial import advance_trial_board
        return advance_trial_board(opened[parent], opened[activity])
    elif template == 238:
        return _box_board(parent, opened)
    elif template == 256:
        return _arena_board(user, opened[parent])
    return (), None
