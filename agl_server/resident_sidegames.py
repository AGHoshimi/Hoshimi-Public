"""棋盘机会调用的抓鸭、节奏、弹珠气泡、拼图和收藏品子玩法接口。"""

from copy import deepcopy

from .resident_catalog import append_unique, resident_config, resident_rows

SIDE_COMMANDS = {83123, 83126, 86002, 86006, 86009, 86028, 86030}


def side_state(user: dict) -> dict:
    """保存所有子玩法完成、最高分、拼图进度和收藏品状态。"""
    state = user.setdefault('resident', {}).setdefault('sidegames', {})
    state.setdefault('whack', {})
    state.setdefault('rhythm', {})
    state.setdefault('blister', {'finish_list': [], 'reward_list': []})
    state.setdefault('tangram', {})
    state.setdefault('illustration', {})
    return state


def side_pushes(user: dict) -> list[tuple]:
    """登录按主活动恢复泡泡最高分, 旧存档只保留通关记录, 缺失成绩显示为零."""
    s = side_state(user)
    blister = s['blister']
    scores = blister.get('scores', {})
    return [(83121, {'activity_id': 282971, 'stage_info_list': [
                {'id': int(k), 'is_success': v.get('is_success', 0), 'history_max_score': v.get('score', 0)}
                for k, v in s['whack'].items()]}),
        (83124, {'rhythm_stage_list': [{'id': int(k), 'star_id_list': v.get('stars', []), 'use_seconds': v.get('seconds', 0)}
                for k, v in s['rhythm'].items()], 'story_id_list': []}),
        (86001, {'mini_game_info': {'activity_id': blister.get('activity_id', 283091),
                'got_reward_list': blister['reward_list'], 'client_args': '',
                'finish_list': [{'stage_id': int(i), 'value': scores.get(str(i), {}).get('value', 0),
                                 'star': scores.get(str(i), {}).get('star', 0)} for i in blister['finish_list']]}}),
        (86008, {'activity_id': 283121, 'tangram_info_list': [{'stage_id': int(k), 'tips_id_list': v.get('tips', []), 'is_animation_finish': bool(v.get('watched', 0))}
                for k, v in s['tangram'].items()]}),
        (86033, {'activity_id': 323641, 'data': {'item_list': [{'id': int(k), 'state': v} for k, v in s['illustration'].items()]}})]


def _record_blister(user: dict, archive: dict, request: dict) -> None:
    """校验泡泡危机的期次, 棋盘章节与前置关卡, 按最高分累计同分区的星数."""
    import time
    from .activity_data import build_available_activities
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task

    stages = resident_rows('ActivityBubbleCfg')
    stage = next((r for r in stages if r['id'] == request['stage_id']), None)
    parents = {283101: 283091, 283102: 283091, 3531001: 3530901, 3531002: 3530901}
    if not stage or stage['activity_id'] not in parents:
        raise ValueError('无效泡泡关卡')
    section = stage['activity_id']
    parent = parents[section]
    now = int(time.time())
    opened = {r['activity_id']: r['template'] for r in build_available_activities()
              if r['state'] == 1 and r.get('start_time', 0) <= now < r.get('stop_time', now+1)}
    if (request['activity_id'] not in (parent, section)
            or opened.get(parent) != 309 or opened.get(section) != 310):
        raise ValueError('泡泡危机关卡未开放')
    if stage['session']:
        session = resident_config('ActivitySummerChessConditionCfg', stage['session'])
        condition = resident_config('ConditionCfg', session['condition'])
        if (condition['type'] != 11501
                or condition['params'][0] not in user.get('resident_board', {}).get('cleared', [])):
            raise ValueError('棋盘章节尚未解锁')
    finished = {int(i) for i in archive['finish_list']}
    previous = 3508 if stage['id'] == 3509 else stage['pre']
    if previous and previous not in finished:
        raise ValueError('泡泡前置关卡尚未通关')
    value = request['value']
    if request['star'] != sum(value >= threshold for threshold in stage['score_level']):
        raise ValueError('泡泡星级与分数不一致')
    if stage['id'] not in finished:
        archive['finish_list'].append(stage['id'])
    archive['activity_id'] = parent
    scores = archive.setdefault('scores', {})
    key = str(stage['id'])
    best = max(value, scores.get(key, {}).get('value', 0))
    scores[key] = dict(value=best, star=sum(best >= threshold for threshold in stage['score_level']))
    total = sum(scores.get(str(r['id']), {}).get('star', 0) for r in stages if r['activity_id'] == section)
    for task in client_catalog()['tasks']:
        if (task['condition'] == 170003 and task['additional_parameter'] == [section]
                and task['activity_id'] in opened):
            advance_activity_task(user.setdefault('tasks', {}), task['id'], min(task['need'], total))


def side_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """保存子玩法结算和收藏品查看, 泡泡重复通关只按最佳成绩更新任务."""
    s = side_state(user)
    response = {'result': 0}
    if command == 83123:
        stage = int(request['id']); row = s['whack'].setdefault(str(stage), {'is_success': 0, 'score': 0})
        row['score'] = max(row['score'], request['settle_score']); row['is_success'] = max(row['is_success'], request['is_success'])
        response.update(id=stage, is_success=row['is_success'], settle_score=request['settle_score'])
    elif command == 83126:
        append_unique(user.setdefault('read_stories', []), request['story_id'])
    elif command == 86002:
        _record_blister(user, s['blister'], request)
        response.update(activity_id=request['activity_id'], reward_list=[])
    elif command == 86006:
        row = s['tangram'].setdefault(str(request['stage_id']), {'tips': [], 'watched': 0})
        row['tips'] = []
        for tip in request['tips_id_list']:
            append_unique(row['tips'], tip)
        response['activity_id'] = request['activity_id']
    elif command == 86009:
        row = s['tangram'].setdefault(str(request['stage_id']), {'tips': [], 'watched': 0}); row['watched'] = 1
        response['activity_id'] = request['activity_id']
    elif command == 86028:
        if str(request['id']) not in s['illustration']:
            raise ValueError('收藏品尚未获得')
        s['illustration'][str(request['id'])] = 1
    elif command == 86030:
        value = s['illustration'].get(str(request['id']))
        if value != 1: raise ValueError('收藏品未阅读或已领取')
        s['illustration'][str(request['id'])] = 2; response['item_list'] = []
    else:
        raise ValueError('未知子玩法请求')
    return response, side_pushes(user)
