"""活动翻牌的开局消耗、分期线索、新牌确认和胜场任务。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_data import task_data
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取各期翻牌的牌组、线索解锁顺序和关联任务。"""
    return read_client_data("""(function()
        local cfg=require('FlipCardCfg')
        local clues=require('FlipCardClueCfg')
        local assignments=require('AssignmentCfg')
        local result={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            local game={id=id,cost=row.cost_id,pairs=#row.normal_card,clues={},tasks={}}
            for _,detail in ipairs(row.details) do
                local clue=clues[detail]
                local cards={}
                for _,card in ipairs(type(clue.special_card)=='table' and clue.special_card or {}) do
                    local unlock=0
                    for _,pair in ipairs(row.clue_card_activity) do
                        if pair[1]==card then unlock=pair[2] end
                    end
                    cards[#cards+1]={id=card,unlock=unlock}
                end
                game.clues[#game.clues+1]={id=detail,unlock=clue.sub_activity,cards=cards}
            end
            result[tostring(id)]=game
        end
        for _,id in ipairs(assignments.all) do
            local task=assignments[id] or require('AssignmentCfg2')[id]
            local condition=task.condition
            if condition==50407 or condition==50408 or condition==50416 then
                local params=task.additional_parameter
                local game=result[tostring(params[1])]
                if game then
                    game.tasks[#game.tasks+1]={id=id,activity=task.activity_id,condition=condition,
                        target=params[2],need=task.need}
                end
            end
        end
        return result
    end)()""")


def _active_ids(activities: list[dict]) -> set[int]:
    """主活动与分期使用同一个时间点判定。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _page(game: dict, state: dict, active: set[int]) -> dict:
    """由已获线索和开放期次计算特殊牌，普通牌由客户端自行追加。"""
    clues = state.get('clues', [])
    viewed = state.get('viewed', [])
    seen = state.get('cards', [])
    cards = [card['id'] for clue in game['clues'] if clue['id'] in clues
             for card in clue['cards'] if not card['unlock'] or card['unlock'] in active]
    return {'activity_id': game['id'],
            'clue_list': [{'clue_id': clue, 'is_viewed': clue in viewed} for clue in clues],
            'new_unlock_card': [card for card in cards if card not in seen],
            'unlock_card': [card for card in cards if card in seen]}


def flip_card_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """仅在翻牌活动排期内恢复页面，登录不创建空存档。"""
    games = [row['activity_id'] for row in activities if row['template'] == 216]
    if not games:
        return []
    active = _active_ids(activities)
    saved = user.get('flip_card', {})
    return [(68001, _page(_catalog()[str(game)], saved.get(str(game), {}), active))
            for game in games if game in active and str(game) in _catalog()]


def _win_tasks(user: dict, game: dict, active: set[int], pairs: int, seconds: int, clues: int) -> None:
    """按用时、开局牌对数及实际线索总量更新对应的可领取任务。"""
    tasks = user.setdefault('tasks', {})
    for task in game['tasks']:
        condition, target = task['condition'], task['target']
        if task['activity'] not in active or (condition == 50407 and target and seconds > target):
            continue
        if condition == 50416 and pairs != target:
            continue
        row = tasks.setdefault(str(task['id']), {'progress': 0, 'complete_flag': 0})
        if row['complete_flag']:
            continue
        progress = row['progress'] + 1
        if condition == 50408:
            progress = clues if task['need'] == target else int(clues >= target)
        row['progress'] = min(task['need'], max(row['progress'], progress))


def flip_card_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """开局保存牌对数供重连复用，每局只结算一次，查看请求整批校验。"""
    active = _active_ids(build_available_activities())
    activity = request['activity_id']
    key = str(activity)
    if activity not in active or key not in _catalog():
        raise ValueError('翻牌活动未开放')
    game = _catalog()[key]
    state = user.setdefault('flip_card', {}).setdefault(key, {'clues': [], 'viewed': [], 'cards': []})
    response = {'result': 0}
    pushes = []
    if command == 68002:
        if 'pairs' not in state:
            if game['cost']:
                spend_items(user, [{'id': game['cost'], 'num': 1}])
                pushes = inventory_pushes(user)
            page = _page(game, state, active)
            state['pairs'] = game['pairs'] + len(page['new_unlock_card']) + len(page['unlock_card'])
    elif command == 68004:
        pairs = state.pop('pairs', 0)
        if not pairs or request['is_success'] and request['pairing_times'] < pairs:
            raise ValueError('翻牌未开局或配对次数不足')
        response['clue_id'] = 0
        if request['is_success']:
            clues = state['clues']
            if len(clues) < len(game['clues']):
                clue = game['clues'][len(clues)]
                if not clue['unlock'] or clue['unlock'] in active:
                    clues.append(clue['id'])
                    response['clue_id'] = clue['id']
            _win_tasks(user, game, active, pairs, request['use_seconds'], len(clues))
            pushes = [(68001, _page(game, state, active)), (28001, task_data(user))]
    elif command == 68006:
        clue = request['clue_id']
        if clue not in state['clues']:
            raise ValueError('尚未获得该线索')
        if clue not in state['viewed']:
            state['viewed'].append(clue)
    else:
        cards = request['card_id_list']
        pending = _page(game, state, active)['new_unlock_card']
        if not cards or sorted(cards) != sorted(pending):
            raise ValueError('待确认的新牌列表不匹配')
        state['cards'].extend(pending)
    return response, pushes
