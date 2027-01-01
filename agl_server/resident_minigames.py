"""常驻音游、弹珠、料理、机装与赛车的结果及奖励。"""

import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .resident_catalog import append_unique, resident_config
from .resident_points import point_reward_history, point_reward_index
from .spring_shop import SPRING_SHOP

BOARD_REWARD_PHASES = {280004, 280005, 280006}
MINIGAME_COMMANDS = {24052, 24054, 12120, 60054, 61048, 61050, 84332, 84334, 85102,
                     89002, 89004, 89006, 89008, 89402, 89404, 89702, 89704, 89706, 89708}


def reward_pairs(user: dict, pairs: list) -> list[dict]:
    """使用配置中的奖励数量，不允许请求指定奖励内容。"""
    rewards = [{'id': i, 'num': n} for i, n in pairs]
    grant_rewards(user, rewards)
    return rewards


def require_activity(request: dict, activity: int) -> None:
    """防止跨活动请求污染另一期的记录。"""
    if request.get('activity_id', activity) != activity:
        raise ValueError('常驻活动编号不匹配')


def pub_level_complete(pub: dict, level: int) -> bool:
    """按玩法类型读取料理、弹珠或战斗关卡的实际完成记录。"""
    from .resident_pub import pub_level_complete as complete
    return complete(pub, level)


def claim_point_rewards(user: dict, state: dict, ids: list[int], *, board_only: bool) -> list[dict]:
    """整批核验排期与积分, 团雪按单关成绩判断, 排除需要专属领奖入口的档位."""
    from .push_snowball import SNOWBALL_STAGES, push_snowball_scores
    from .sail_game import SAIL_ACTIVITY
    from .tower_game import tower_game_catalog
    from .cultivate_hero import cultivate_coin
    from .spring_blessing import PREHEAT, WELFARE, spring_blessing_score
    from .capture_game import CAPTURE_REWARDS, capture_scores
    from .cowboy import cowboy_score
    from .affix_select import affix_select_catalog, affix_select_points
    from .resident_combat import tactical_stage_count
    from .spring_games import paper_cut_score
    from .activity_matrix import activity_matrix_claim
    from .historical_challenges import historical_challenge_points
    history, valid = point_reward_history(state['point_rewards'])
    if not valid:
        raise ValueError('积分领奖记录无效')
    if not ids or len(ids) != len(set(ids)) or set(ids).intersection(history):
        raise ValueError('积分领奖列表为空、重复或已领取')
    balances = build_currency_balances(user)
    index = point_reward_index()
    tactical = None
    open_phases = None
    open_affix = None
    captures = None
    snowball = None
    matrix_claims = []
    pairs = []
    for item in ids:
        cfg = index.get(item)
        if cfg is None:
            raise ValueError('积分奖励编号不存在')
        activity = cfg['activity_id']
        if activity == SAIL_ACTIVITY:
            raise ValueError('航海钓鱼奖励仅在航程结束时发放')
        if activity in tower_game_catalog():
            raise ValueError('塔防奖励需通过专属活动领取')
        if activity == SPRING_SHOP:
            raise ValueError('春节商店奖励必须指定自选序号')
        if activity == 91501:
            raise ValueError('回廊奖励需按子活动领取')
        if activity == 71271:
            raise ValueError('渔获积分奖励需通过专属活动领取')
        if activity == 111781:
            raise ValueError('灯谜奖励由答题结算自动发放')
        if activity in (242791, 312791):
            raise ValueError('弹珠目标材料由关卡结算自动发放')
        if activity in BOARD_REWARD_PHASES:
            if open_phases is None:
                open_phases = {row['activity_id'] for row in build_available_activities() if row['state'] == 1}
            if activity not in open_phases:
                raise ValueError('棋盘探索阶段尚未开放')
        elif board_only:
            raise ValueError('奖励不属于棋盘探索')
        if activity in SNOWBALL_STAGES:
            if snowball is None:
                snowball = push_snowball_scores(user, build_available_activities())
            if activity not in snowball:
                raise ValueError('团雪关卡未开放或成绩无效')
            score = snowball[activity]
        elif 81431 <= activity <= 81436:
            matrix, score = activity_matrix_claim(user, activity, item)
            matrix_claims.append((matrix, item))
        elif (challenge_score := historical_challenge_points(user, activity)) is not None:
            score = challenge_score
        elif cfg['need_item_id']:
            score = balances.get(cfg['need_item_id'], 0)
        elif activity in (PREHEAT, WELFARE):
            score = spring_blessing_score(user, activity, item, history)
        elif activity in CAPTURE_REWARDS:
            if captures is None:
                captures = capture_scores(user)
            if activity not in captures:
                raise ValueError('拍照奖励未开放')
            score = captures[activity]
        elif activity == 323801:
            if tactical is None:
                tactical = tactical_stage_count(state)
            score = tactical
        elif coin := cultivate_coin(activity):
            score = balances.get(coin, 0)
        elif str(activity) in affix_select_catalog()['parents']:
            if open_affix is None:
                now = int(time.time())
                open_affix = {row['activity_id'] for row in build_available_activities()
                              if row.get('state', 1) == 1 and row.get('start_time', 0) <= now
                              < row.get('stop_time', now + 1)}
            if activity not in open_affix:
                raise ValueError('词缀主活动未开放')
            score = affix_select_points(user, activity)
        else:
            score = cowboy_score(user, activity)
            if score is None:
                score = paper_cut_score(user, activity)
            if score is None:
                score = state['scores'].get(str(cfg['system_key']), 0)
        if score < cfg['need']:
            raise ValueError('积分不足')
        pairs.extend(cfg['reward_item_list'])
    items = reward_pairs(user, pairs)
    for matrix, item in matrix_claims:
        matrix.setdefault('got_reward_list', []).append(item)
    history.extend(ids)
    return items


def minigame_request(user: dict, state: dict, command: int, request: dict) -> dict:
    """复用路由已恢复的常驻状态，校验关卡、前置和领取记录。"""
    response = {'result': 0}
    if command == 24052:
        require_activity(request, 321201)
        if not 1 <= request['key'] <= 10:
            raise ValueError('溯梦标记无效')
        append_unique(state['skuld']['client_opt'], request['key'])
    elif command == 24054:
        require_activity(request, 321201)
        from .resident_skuld import validate_skuld_level, complete_skuld_level
        cfg = validate_skuld_level(user, request['id'])
        if cfg['type'][0] != 2:
            raise ValueError('拼图关卡未开放或类型不匹配')
        response['reward_list'] = complete_skuld_level(user, cfg)
        grant_rewards(user, response['reward_list'])
    elif command == 12120:
        resident_config('StageArchivesCollectMomoTalkCfg', request['momotalk'], 'momotalk_plot_id')
        from .resident_combat import validate_train_momotalk
        validate_train_momotalk(user, request['momotalk'])
        append_unique(state['momotalk'], request['momotalk'])
    elif command == 60054:
        response['reward_list'] = claim_point_rewards(user, state, request.get('point_reward_id_list', []), board_only=False)
    elif command == 85102:
        response['item_list'] = claim_point_rewards(user, state, request.get('reward_id_list', []), board_only=True)
    elif command == 61048:
        from .resident_music import complete_music
        return complete_music(user, request)
    elif command == 61050:
        ids = request['id_list']
        if not ids or len(ids) != len(set(ids)):
            raise ValueError('音游奖励列表无效')
        pairs = []
        for item in ids:
            cfg = resident_config('ActivityMusicCfg', item)
            row = next((r for r in state['music']['challenge_info'] if r['id'] == item), {})
            grade = read_client_data(f"require('GameSetting').attach_music_grade.value[{int(cfg['target'])}] or 0")
            if item in state['music_rewards'] or not row.get('sign') or row.get('score', 0) * 100 < cfg['total_score'] * grade:
                raise ValueError('音游目标未完成或已经领取')
            pairs.extend(cfg['reward'])
        response['reward_list'] = reward_pairs(user, pairs)
        state['music_rewards'].extend(ids)
    elif command in (89402, 89404):
        from .resident_pinball import pinball_request
        return pinball_request(user, command, request)
    elif command in (89002, 89004, 89006, 89008):
        from .resident_pub import pub_request
        return pub_request(user, command, request)
    elif command in (89702, 89704, 89706, 89708):
        from .resident_vehicle import vehicle_request
        return vehicle_request(user, command, request)
    elif command in (84332, 84334):
        from .resident_race import race_request
        return race_request(user, command, request)
    else:
        raise ValueError('未知常驻小游戏请求')
    return response
