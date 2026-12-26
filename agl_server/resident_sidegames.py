"""棋盘机会调用的打地鼠、节奏、弹珠气泡、拼图和收藏品子玩法接口."""

import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .resident_catalog import append_unique, resident_config, resident_rows

SIDE_COMMANDS = {83126, 86002, 86006, 86009, 86028, 86030}
ILLUSTRATION_ACTIVITY = 313771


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
    """兼容旧档打地鼠整数标记, 分别按节奏剧情和图鉴的实际归属下发进度."""
    s = side_state(user)
    blister = s['blister']
    scores = blister.get('scores', {})
    return [(83121, {'activity_id': 282971, 'stage_info_list': [
                {'id': int(key), 'is_success': bool(int(row.get('is_success', 0))), 'history_max_score': row.get('score', 0)}
                for key, row in sorted(s['whack'].items())]}),
        (83124, {'rhythm_stage_list': [{'id': int(key), 'star_id_list': row.get('stars', []), 'use_seconds': row.get('seconds', 0)}
                for key, row in sorted(s['rhythm'].items())], 'story_id_list': s.get('rhythm_stories', [])}),
        (86001, {'mini_game_info': {'activity_id': blister.get('activity_id', 283091),
                'got_reward_list': blister['reward_list'], 'client_args': '',
                'finish_list': [{'stage_id': int(i), 'value': scores.get(str(i), {}).get('value', 0),
                                 'star': scores.get(str(i), {}).get('star', 0)} for i in blister['finish_list']]}}),
        (86008, {'activity_id': 283121, 'tangram_info_list': [{'stage_id': int(k), 'tips_id_list': v.get('tips', []), 'is_animation_finish': bool(v.get('watched', 0))}
                for k, v in s['tangram'].items()]}),
        (86033, {'activity_id': ILLUSTRATION_ACTIVITY, 'data': {'item_list': [
                {'id': int(key), 'state': status} for key, status in sorted(s['illustration'].items())]}})]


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


def _update_illustration(user: dict, items: dict, request: dict, response: dict, claim: bool) -> None:
    """兼容旧登录页的活动号, 查看不回退已领状态, 领奖与库存共用事务."""
    from .resident_minigames import reward_pairs

    if request.get('activity_id') not in (ILLUSTRATION_ACTIVITY, 323641):
        raise ValueError('收藏品活动编号不匹配')
    groups = {row['id'] for row in resident_rows('SandplayIlluGroupCfg')
              if row['activity_id'] == ILLUSTRATION_ACTIVITY}
    item = next((row for row in resident_rows('SandplayIlluCfg')
                 if row['id'] == request.get('id') and row['type'] in groups), None)
    key = str(request.get('id'))
    status = items.get(key)
    if not item or type(status) is not int or status not in (0, 1, 2):
        raise ValueError('收藏品尚未获得或状态无效')
    if not claim:
        if status == 0:
            items[key] = 1
        return
    if status != 1:
        raise ValueError('收藏品未阅读或已领取')
    if not item.get('reward'):
        raise ValueError('收藏品奖励配置为空')
    response['item_list'] = reward_pairs(user, item['reward'])
    items[key] = 2


def _rhythm_story(request: dict) -> int:
    """按节奏视图的主活动和配置第二列校验剧情, 不接受关卡子活动或普通剧情."""
    catalog = read_client_data("""(function()
        local main=require('ActivityConst').SUMMER_CHESS_BOARD_RHYTHM_MAIN
        local activity=type(main)=='number' and main>0 and require('ActivityCfg')[main]
        local setting=require('GameSetting').activity_rhythm_game_story
        local ids=setmetatable({},{json_array=true})
        if not activity or activity.id~=main or not setting or type(setting.value)~='table' then
            return {activity=0,stories=ids}
        end
        local stories=require('StoryCfg')
        for _,row in ipairs(setting.value) do
            local id=type(row)=='table' and row[2]
            if type(id)=='number' and id>0 and stories[id] and stories[id].id==id then
                ids[#ids+1]=id
            end
        end
        return {activity=main,stories=ids}
    end)()""")
    activity = request.get('activity_id')
    story = request.get('story_id')
    if (type(activity) is not int or activity != catalog['activity']
            or type(story) is not int or story not in catalog['stories']):
        raise ValueError('节奏活动或剧情编号无效')
    return story


def _puzzle_finished(saved: dict, stage: int) -> bool:
    """拼图关要求按本关线索总数收齐编号, 不用观看动画替代."""
    cfg = resident_config('ActivityTangramGameStageCfg', stage, 'stageID')
    tips = saved.get(str(stage), {}).get('tips', [])
    return cfg['stage_type'] == 1 and sorted(tips) == list(range(1, cfg['clue_num'] + 1))


def tangram_solved(saved: dict, child: int, stage: int) -> bool:
    """按所属章节校验全部拼图与有序推理答案, 用于旧档恢复及结算投影."""
    chapter = resident_config('ActivityTangramGameChapterCfg', child, 'activityID')
    if stage not in chapter['inference_stage_list']:
        return False
    answer = resident_config('ActivityTangramGameStageCfg', stage, 'stageID')['answer']
    return (saved.get(str(stage), {}).get('tips') == answer and bool(answer)
            and all(_puzzle_finished(saved, key) for key in chapter['puzzle_stage_list']))


def _check_tangram(saved: dict, request: dict) -> None:
    """校验行踪的研究的分区、前置和线索, 棋盘机会关沿用独立进度."""
    stage = request['stage_id']
    cfg = resident_config('ActivityTangramGameStageCfg', stage, 'stageID')
    if cfg['stage_type'] == 3:
        return
    chapter = next((row for row in resident_rows('ActivityTangramGameChapterCfg')
                    if stage in row['inference_stage_list'] or stage in row['puzzle_stage_list']), None)
    now = int(time.time())
    if (not chapter or request['activity_id'] not in (283111, 283121, chapter['activityID'])
            or not any(row['activity_id'] == chapter['activityID'] and row['template'] == 312
                       and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
                       for row in build_available_activities())):
        raise ValueError('拼图章节未开放')
    tips = request['tips_id_list']
    if cfg['stage_type'] == 2:
        if tips != cfg['answer'] or not all(_puzzle_finished(saved, key) for key in chapter['puzzle_stage_list']):
            raise ValueError('推理线索未齐或顺序错误')
    elif (len(tips) != len(set(tips)) or any(not 1 <= tip <= cfg['clue_num'] for tip in tips)
          or cfg['pre_stage'] and not _puzzle_finished(saved, cfg['pre_stage'])
          or not set(saved.get(str(stage), {}).get('tips', [])).issubset(tips)):
        raise ValueError('拼图线索或前置关卡无效')


def side_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """同步节奏剧情、有效拼图进度及图鉴奖励, 失败不改动旧记录."""
    response = {'result': 0}
    if command == 83126:
        story = _rhythm_story(request)
        append_unique(side_state(user).setdefault('rhythm_stories', []), story)
        append_unique(user.setdefault('read_stories', []), story)
        return response, side_pushes(user)
    s = side_state(user)
    if command == 86002:
        _record_blister(user, s['blister'], request)
        response.update(activity_id=request['activity_id'], reward_list=[])
    elif command == 86006:
        _check_tangram(s['tangram'], request)
        row = s['tangram'].setdefault(str(request['stage_id']), {'tips': [], 'watched': 0})
        row['tips'] = []
        for tip in request['tips_id_list']:
            append_unique(row['tips'], tip)
        response['activity_id'] = request['activity_id']
    elif command == 86009:
        row = s['tangram'].setdefault(str(request['stage_id']), {'tips': [], 'watched': 0}); row['watched'] = 1
        response['activity_id'] = request['activity_id']
    elif command in (86028, 86030):
        _update_illustration(user, s['illustration'], request, response, command == 86030)
    else:
        raise ValueError('未知子玩法请求')
    return response, side_pushes(user)
