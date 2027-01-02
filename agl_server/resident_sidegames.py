"""棋盘机会调用的打地鼠、节奏、弹珠气泡、拼图和收藏品子玩法接口."""

import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .resident_catalog import append_unique, resident_config, resident_rows

SIDE_COMMANDS = {83126, 86002, 86006, 86009, 86028, 86030}
ILLUSTRATION_ACTIVITY = 313771
BLISTER_PARENTS = (283091, 3530901)
_BLISTER_SECTION_PARENTS = {283101: 283091, 283102: 283091,
                            3531001: 3530901, 3531002: 3530901}


def side_state(user: dict) -> dict:
    """保存所有子玩法完成、最高分、拼图进度和收藏品状态。"""
    state = user.setdefault('resident', {}).setdefault('sidegames', {})
    state.setdefault('whack', {})
    state.setdefault('rhythm', {})
    state.setdefault('blister', {'finish_list': [], 'reward_list': []})
    state.setdefault('tangram', {})
    state.setdefault('illustration', {})
    return state


def _blister_stage_parents() -> dict[int, int]:
    """按泡泡关卡配置把关卡编号映射到所属两期父活动."""
    return {row['id']: _BLISTER_SECTION_PARENTS[row['activity_id']]
            for row in resident_rows('ActivityBubbleCfg')
            if row['activity_id'] in _BLISTER_SECTION_PARENTS}


def _empty_blister_season() -> dict:
    return {'finish_list': [], 'scores': {}, 'reward_list': []}


def _blister_seasons(archive: dict) -> dict:
    """把旧共享泡泡存档按关卡归属拆分到两期, 后续读写只操作当期容器."""
    if not isinstance(archive, dict):
        raise ValueError('泡泡危机存档无效')
    seasons = archive.get('seasons')
    if isinstance(seasons, dict):
        for parent in BLISTER_PARENTS:
            row = seasons.setdefault(str(parent), _empty_blister_season())
            if (not isinstance(row, dict) or not isinstance(row.get('finish_list', []), list)
                    or not isinstance(row.get('scores', {}), dict)
                    or not isinstance(row.get('reward_list', []), list)):
                raise ValueError('泡泡危机分期存档无效')
            row.setdefault('finish_list', [])
            row.setdefault('scores', {})
            row.setdefault('reward_list', [])
        return seasons
    parents = _blister_stage_parents()
    legacy = archive.get('activity_id', 283091)
    if legacy not in BLISTER_PARENTS:
        legacy = 283091
    finish = archive.get('finish_list', [])
    scores = archive.get('scores', {})
    rewards = archive.get('reward_list', [])
    if (not isinstance(finish, list) or not isinstance(scores, dict) or not isinstance(rewards, list)):
        raise ValueError('泡泡危机旧存档无效')
    seasons = {str(parent): _empty_blister_season() for parent in BLISTER_PARENTS}
    for value in finish:
        try:
            stage = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError('泡泡危机通关记录无效') from error
        parent = parents.get(stage, legacy)
        if stage not in seasons[str(parent)]['finish_list']:
            seasons[str(parent)]['finish_list'].append(stage)
    for key, row in scores.items():
        try:
            stage = int(key)
        except (TypeError, ValueError) as error:
            raise ValueError('泡泡危机成绩记录无效') from error
        if not isinstance(row, dict):
            raise ValueError('泡泡危机成绩记录无效')
        seasons[str(parents.get(stage, legacy))]['scores'][str(stage)] = dict(row)
    for value in rewards:
        try:
            stage = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError('泡泡危机领奖记录无效') from error
        parent = parents.get(stage, legacy)
        if stage not in seasons[str(parent)]['reward_list']:
            seasons[str(parent)]['reward_list'].append(stage)
    archive['seasons'] = seasons
    return seasons


def _sync_blister_view(archive: dict, activity: int) -> dict:
    """让旧顶层字段镜像当前投影, 权威分期数据始终保存在 seasons."""
    seasons = _blister_seasons(archive)
    season = seasons[str(activity)]
    archive['activity_id'] = activity
    archive['finish_list'] = season['finish_list']
    archive['scores'] = season['scores']
    archive['reward_list'] = season['reward_list']
    return season


def _blister_projection(archive: dict) -> dict:
    projection = archive.get('projection')
    if projection is None:
        return {'activity_id': 0, 'audit': []}
    if (not isinstance(projection, dict)
            or type(projection.get('activity_id', 0)) is not int
            or projection.get('activity_id', 0) not in (0, *BLISTER_PARENTS)
            or not isinstance(projection.get('audit', []), list)
            or any(not isinstance(row, dict) for row in projection['audit'])):
        raise ValueError('泡泡危机投影记录无效')
    projection.setdefault('activity_id', 0)
    projection.setdefault('audit', [])
    return projection


def _record_blister_projection(user: dict, archive: dict, activity: int, source: str,
                               operator: str | None = None, now: int | None = None) -> int:
    projection = _blister_projection(archive)
    previous = projection['activity_id']
    if previous != activity:
        projection['audit'].append({
            'time': int(time.time()) if now is None else now,
            'target_uid': user.get('uid'),
            'from_activity_id': previous or None,
            'to_activity_id': activity,
            'source': source,
            'operator': operator,
        })
        projection['activity_id'] = activity
    archive['projection'] = projection
    return previous


def switch_blister_projection(user: dict, activity_id: int, operator: str,
                              source: str = 'gm', now: int | None = None) -> dict:
    """GM 只切换泡泡危机当前投影, 不迁移, 不合并也不重置两期数据."""
    if type(activity_id) is not int or activity_id not in BLISTER_PARENTS:
        raise ValueError('泡泡危机投影期次无效')
    if not isinstance(operator, str) or not operator.strip():
        raise ValueError('泡泡危机投影操作人无效')
    if not isinstance(source, str) or not source.strip():
        raise ValueError('泡泡危机投影来源无效')
    archive = side_state(user)['blister']
    previous = _record_blister_projection(user, archive, activity_id,
                                          source.strip(), operator.strip(), now)
    if previous == activity_id:
        return {'from_activity_id': previous or None, 'to_activity_id': activity_id, 'changed': False}
    return {**archive['projection']['audit'][-1], 'changed': True}


def select_blister_activity(user: dict, activity_id: int, source: str = 'player',
                            operator: str | None = None, now: int | None = None) -> int:
    """记录玩家进入或操作某一期, 不拆分, 迁移或重置任何分期内容."""
    if type(activity_id) is not int or activity_id not in BLISTER_PARENTS:
        raise ValueError('泡泡危机投影期次无效')
    archive = side_state(user)['blister']
    return _record_blister_projection(user, archive, activity_id, source, operator, now)


def _open_blister_parents(activities: list[dict]) -> list[int]:
    now = int(time.time())
    opened = {row['activity_id'] for row in activities
              if row.get('state', 1) == 1 and row.get('template') == 309
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    return [parent for parent in BLISTER_PARENTS if parent in opened]


def current_blister_activity(user: dict, activities: list[dict] | None = None,
                             *, persist: bool = False) -> int | None:
    """取已持久化且仍开放的投影; 缺失或失效时默认父编号最大的开放期."""
    opened = _open_blister_parents(build_available_activities() if activities is None else activities)
    if not opened:
        return None
    archive = side_state(user)['blister']
    projection = _blister_projection(archive)
    activity = projection['activity_id'] if projection['activity_id'] in opened else max(opened)
    if persist and projection['activity_id'] != activity:
        source = 'fallback' if projection['activity_id'] in BLISTER_PARENTS else 'default'
        _record_blister_projection(user, archive, activity, source)
    return activity


def side_pushes(user: dict) -> list[tuple]:
    """兼容旧档打地鼠整数标记, 分别按节奏剧情和图鉴的实际归属下发进度."""
    s = side_state(user)
    blister = s['blister']
    pushes = [(83121, {'activity_id': 282971, 'stage_info_list': [
                {'id': int(key), 'is_success': bool(int(row.get('is_success', 0))), 'history_max_score': row.get('score', 0)}
                for key, row in sorted(s['whack'].items())]}),
        (83124, {'rhythm_stage_list': [{'id': int(key), 'star_id_list': row.get('stars', []), 'use_seconds': row.get('seconds', 0)}
                for key, row in sorted(s['rhythm'].items())], 'story_id_list': s.get('rhythm_stories', [])}),
        ]
    activity = current_blister_activity(user, persist=True)
    if activity is not None:
        season = _sync_blister_view(blister, activity)
        scores = season['scores']
        pushes.append((86001, {'mini_game_info': {
            'activity_id': activity,
            'got_reward_list': season['reward_list'],
            'client_args': '',
            'finish_list': [{'stage_id': int(i), 'value': scores.get(str(i), {}).get('value', 0),
                             'star': scores.get(str(i), {}).get('star', 0)}
                            for i in season['finish_list']]}}))
    pushes.extend([
        (86008, {'activity_id': 283121, 'tangram_info_list': [{'stage_id': int(k), 'tips_id_list': v.get('tips', []), 'is_animation_finish': bool(v.get('watched', 0))}
                for k, v in s['tangram'].items()]}),
        (86033, {'activity_id': ILLUSTRATION_ACTIVITY, 'data': {'item_list': [
                {'id': int(key), 'state': status} for key, status in sorted(s['illustration'].items())]}})])
    return pushes


def _record_blister(user: dict, archive: dict, request: dict) -> None:
    """校验泡泡危机的期次, 棋盘章节与前置关卡, 按最高分累计同分区的星数."""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task

    stages = resident_rows('ActivityBubbleCfg')
    stage = next((r for r in stages if r['id'] == request['stage_id']), None)
    if not stage or stage['activity_id'] not in _BLISTER_SECTION_PARENTS:
        raise ValueError('无效泡泡关卡')
    section = stage['activity_id']
    parent = _BLISTER_SECTION_PARENTS[section]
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
    _blister_projection(archive)
    season = _blister_seasons(archive)[str(parent)]
    finished = {int(i) for i in season['finish_list']}
    previous = 3508 if stage['id'] == 3509 else stage['pre']
    if previous and previous not in finished:
        raise ValueError('泡泡前置关卡尚未通关')
    value = request['value']
    if request['star'] != sum(value >= threshold for threshold in stage['score_level']):
        raise ValueError('泡泡星级与分数不一致')
    if stage['id'] not in finished:
        season['finish_list'].append(stage['id'])
    scores = season.setdefault('scores', {})
    key = str(stage['id'])
    best = max(value, scores.get(key, {}).get('value', 0))
    scores[key] = dict(value=best, star=sum(best >= threshold for threshold in stage['score_level']))
    total = sum(scores.get(str(r['id']), {}).get('star', 0) for r in stages if r['activity_id'] == section)
    for task in client_catalog()['tasks']:
        if (task['condition'] == 170003 and task['additional_parameter'] == [section]
                and task['activity_id'] in opened):
            advance_activity_task(user.setdefault('tasks', {}), task['id'], min(task['need'], total))
    _record_blister_projection(user, archive, parent, 'player', now=now)
    _sync_blister_view(archive, parent)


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
