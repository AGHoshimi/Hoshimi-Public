"""春节春联、剪纸和烟花的子活动进度及单次领奖。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .resident_points import activity_point_claims, point_reward_history, point_reward_index


SPRING_GAME_COMMANDS = {61080: 175, 61084: 175, 61086: 177, 61088: 177, 64052: 171, 64054: 171}


@lru_cache(maxsize=1)
def _games() -> dict[int, dict]:
    """按客户端主活动的子列表建立索引，保留各关可选下联数量。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local result={}
        local function group(parent,template,cfg)
            for _,id in ipairs(activities[parent].sub_activity_list) do
                local game=cfg[id]
                assert(game and activities[id].activity_template==template, '春节小游戏子活动无效')
                result[#result+1]={id=id,parent=parent,kind=template,
                    main=activities[parent].activity_template,choices=game.result_picture and #game.result_picture or 0,
                    rewards=game.reward_item_list}
            end
        end
        group(111741,175,require('ActivitySpringFestivalCoupletsCfg'))
        group(111761,177,require('PaperCutCfg'))
        group(111831,171,require('ActivityFireWorkCfg'))
        return result
    end)()""")
    return {row['id']: row for row in rows}


def _open_templates(activities: list[dict]) -> dict[int, int]:
    """仅索引三种玩法处于有效时间窗口的主子活动。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities
            if row['template'] in (171, 174, 175, 176, 177, 183) and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _available(game: dict, opened: dict[int, int]) -> bool:
    """主子活动必须同时开放且与原模板一致。"""
    return opened.get(game['parent']) == game['main'] and opened.get(game['id']) == game['kind']


def spring_game_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按子活动恢复选择、成绩及领取历史，零分与未玩分开表示。"""
    opened = _open_templates(activities)
    if not opened.keys() & {111741, 111761, 111831}:
        return []
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    saved = user.get('spring_games', {})
    pushes = []
    for child, game in _games().items():
        if not _available(game, opened):
            continue
        state = saved.get(str(child), {})
        if game['kind'] == 175:
            pushes.append((61083, {'activity_id': child, 'select_id': state.get('choice', 0),
                                   'is_already_receive': bool(state.get('claimed'))}))
        elif game['kind'] == 177:
            pushes.append((61091, {'activity_id': child, 'score': state.get('score', 0),
                                   'got_reward_list': activity_point_claims(history, child),
                                   'is_play': 'score' in state}))
        else:
            pushes.append((64051, {'activity_id': child, 'is_invited': state.get('invited', 0),
                                   'is_admitted': state.get('claimed', 0)}))
    return pushes


def paper_cut_score(user: dict, child: int) -> int | None:
    """专用和通用领奖共用剪纸最高分，其他活动继续使用各自积分来源。"""
    game = _games().get(child)
    if not game or game['kind'] != 177:
        return None
    if not _available(game, _open_templates(build_available_activities())):
        raise ValueError('剪纸活动未开放')
    return user.get('spring_games', {}).get(str(child), {}).get('score', 0)


def spring_game_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按玩法校验进度和归属，剪纸与通用积分档位共用领取记录。"""
    if command == 61088:
        from .resident_data import resident_state
        from .resident_minigames import claim_point_rewards
        tier = point_reward_index().get(request['id'])
        if not tier or _games().get(tier['activity_id'], {}).get('kind') != 177:
            raise ValueError('剪纸奖励编号无效')
        rewards = claim_point_rewards(user, resident_state(user), [request['id']], board_only=False)
        return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)

    child = request['activity_id']
    game = _games().get(child)
    if not game or game['kind'] != SPRING_GAME_COMMANDS.get(command):
        raise ValueError('春节小游戏编号无效')
    if not _available(game, _open_templates(build_available_activities())):
        raise ValueError('春节小游戏未开放')
    state = user.setdefault('spring_games', {}).setdefault(str(child), {})
    if command == 61084:
        choice = request['select_id']
        if not 1 <= choice <= game['choices']:
            raise ValueError('下联编号无效')
        state['choice'] = choice
    elif command == 61086:
        state['score'] = max(state.get('score', 0), request['score'])
    elif command == 64052:
        state['invited'] = 1
    else:
        progress = 'choice' if command == 61080 else 'invited'
        if not state.get(progress) or state.get('claimed'):
            raise ValueError('尚未完成或已经领取')
        rewards = give_items(user, [{'id': item, 'num': count} for item, count in game['rewards']])
        state['claimed'] = 1
        return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)
    return {'result': 0}, []
