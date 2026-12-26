"""单人公会的古远虚影当期成员榜."""

from .mult_heart_demon import current_edition, demon_catalog


def _guild_rank_team(user: dict, difficulty: int, heroes: list) -> list:
    """按当期编队规则还原三个角色, 保持战绩中的出场顺序."""
    if not isinstance(heroes, list) or len(heroes) != 3:
        raise ValueError('古远虚影公会榜队伍无效')
    trials = {row['id']: row['hero_id'] for row in demon_catalog()['trials']}
    team = []
    for hero in heroes:
        if type(hero) is not int or not 0 < hero <= 0xffffffff:
            raise ValueError('古远虚影公会榜角色无效')
        if hero not in trials and (difficulty != 1 or not any(row['id'] == hero for row in user.get('heroes', []))):
            raise ValueError('古远虚影公会榜角色无效')
        team.append(trials.get(hero, hero))
    if len(set(team)) != 3:
        raise ValueError('古远虚影公会榜角色重复')
    return [dict(hero_id=hero, skin_id=hero) for hero in team]


def _guild_rank(user: dict, request: dict) -> dict:
    """仅从本人的当期已保存战绩选最高分, 同分取高难度, 不初始化挑战状态."""
    if (type(request.get('rank_id')) is not int or request['rank_id'] != 7
            or type(request.get('children_id')) is not int or request['children_id'] != 0):
        raise ValueError('本地公会排名分组无效')
    empty = dict(result=0, rank_list=[])
    state = user.get('mult_heart_demon', {})
    if not isinstance(state, dict) or (state and type(state.get('activity_id')) is not int):
        raise ValueError('古远虚影公会榜期次无效')
    if state.get('activity_id') != current_edition():
        return empty
    best = state.get('best', {})
    if not isinstance(best, dict) or best.keys() - {'1', '2'}:
        raise ValueError('古远虚影公会榜难度无效')
    best_score = 0
    selected = None
    for difficulty in (1, 2):
        record = best.get(str(difficulty), {})
        if not isinstance(record, dict):
            raise ValueError('古远虚影公会榜战绩无效')
        score = record.get('score', 0)
        if type(score) is not int or not 0 <= score <= 0xffffffff:
            raise ValueError('古远虚影公会榜分数无效')
        if score and score >= best_score:
            best_score = score
            selected = difficulty, record
    if selected is None:
        return empty
    difficulty, record = selected
    timestamp = record.get('time')
    if type(timestamp) is not int or not 0 < timestamp <= 0xffffffff:
        raise ValueError('古远虚影公会榜时间无效')
    heroes = _guild_rank_team(user, difficulty, record.get('heroes'))
    stage = dict(stage_id=0, team_info_list=[dict(index=1, hero_info_list=heroes)])
    row = dict(user_id=user['uid'], score=best_score, difficulty=difficulty, rank=1,
               nick=user.get('nick', user['account']), portrait=user.get('icon', 1084),
               frame=user.get('icon_frame', 2001), timestamp=timestamp, stage_team_list=[stage],
               extra_info=[], static_info=dict(clear_time=0, hit_num=0))
    return dict(result=0, rank_list=[row])
