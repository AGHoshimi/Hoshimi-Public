"""江胡单人对局. 卡牌和关卡取客户端配置, 手牌与场地只在当前连接中有效."""

from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .blood_card import _ACTIVITY, _VISIBLE, _catalog, _open, _owned, _restore
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .spring_stamp import stamp_task_open

_DUEL_STAMP = 31002004

_WIDTH = 5
_HEIGHT = 3
_HAND = 5
_PLAYER = 1
_RIVAL = -1


@lru_cache(maxsize=1)
def _rules() -> dict:
    """读取固定教学牌序, 牌手卡组, 首通奖励和场地效果."""
    data = read_client_data("""(function()
        local stages=require('BloodCardGameStageCfg')
        local cards=require('BloodCardGameCardCfg')
        local effects=require('BloodCardGameEffectCfg')
        local data={stages={},cards={},effects={}}
        for _,id in ipairs(stages.all) do
            local s=stages[id]
            table.insert(data.stages,{id=id,activity=s.activity_id,previous=s.pre_id,fixed=s.freedom==1,
                deck=s.freedom==1 and s.player_cards or {},opponent=s.ai_cards,rewards=s.reward_list,level=s.ai_level})
        end
        for _,id in ipairs(cards.all) do
            local c=cards[id]
            table.insert(data.cards,{id=id,power=c.power,need=c.need_point,cover=c.type==2,
                control=c.c_grid_list,area=c.s_grid_list,effects=c.effect_list})
        end
        for _,id in ipairs(effects.all) do
            table.insert(data.effects,{id=id,amount=effects[id].param_list[1]})
        end
        return data
    end)()""")
    return {key: {row['id']: row for row in rows} for key, rows in data.items()}


def _cleared(user: dict) -> list:
    """按通关顺序检查前置关卡, 不从物品持有情况反推通关记录."""
    history = user.get('blood_card_stages', [])
    if not isinstance(history, list):
        raise ValueError('江胡通关记录无效')
    seen = set()
    for stage in history:
        row = _rules()['stages'].get(stage) if type(stage) is int else None
        if not row or stage in seen or row['previous'] and row['previous'] not in seen:
            raise ValueError('江胡通关顺序无效')
        seen.add(stage)
    return history


def _stage(user: dict, stage_id: int) -> dict:
    """开局和每次行动都检查主活动, 牌手子活动及前置通关."""
    activities = build_available_activities()
    row = _rules()['stages'].get(stage_id)
    if not row or not _open(activities):
        raise ValueError('江胡关卡未开放')
    now = int(time.time())
    if row['activity'] != _ACTIVITY and not any(
            a['activity_id'] == row['activity'] and a['template'] == 345 and a['state'] == 1
            and a.get('start_time', 0) <= now < a.get('stop_time', now + 1) for a in activities):
        raise ValueError('牌手未开放')
    history = _cleared(user)
    if row['previous'] and row['previous'] not in history:
        raise ValueError('前置关卡未通关')
    return row


@dataclass
class _Cell:
    owner: int = 0
    points: int = 0
    card: int = 0
    bonus: int = 0


@dataclass
class BloodCardDuel:
    """独立于永久存档的本局手牌, 牌堆和场地."""
    stage: int
    hand: list
    deck: list
    rival: list
    reserve: list
    board: list
    turn: int = 1
    phase: str = 'exchange'


def _start(user: dict, request: dict) -> BloodCardDuel:
    """固定关卡只使用指定牌序, 自由关卡使用已启用卡组的快照."""
    row = _stage(user, request['stage_id'])
    index = request['group_index']
    if row['fixed']:
        if index != 0:
            raise ValueError('教学关卡使用固定卡组')
        deck = row['deck']
    else:
        rules = _catalog()
        groups, current = _restore(user, rules, _owned(user, rules))
        if index != current or index > _VISIBLE:
            raise ValueError('未启用此卡组')
        deck = groups[index]['card_id_list']
    rival = row['opponent']
    board = [_Cell() for _ in range(_WIDTH * _HEIGHT)]
    for start in range(0, len(board), _WIDTH):
        board[start] = _Cell(_PLAYER, 1)
        board[start + _WIDTH - 1] = _Cell(_RIVAL, 1)
    return BloodCardDuel(row['id'], deck[:_HAND], deck[_HAND:], rival[:_HAND], rival[_HAND:], board)


def _targets(pos: int, owner: int, offsets: list):
    """协议位置从 1 开始, 对手的横向扩展方向镜像, 越界格不换行."""
    y, x = divmod(pos - 1, _WIDTH)
    for i, (dx, dy) in enumerate(offsets):
        xx, yy = x + owner * dx, y + dy
        if 0 <= xx < _WIDTH and 0 <= yy < _HEIGHT:
            yield i, yy * _WIDTH + xx + 1


def _can_place(cell: _Cell, card: dict, owner: int) -> bool:
    """覆盖牌要求已有己方侠士, 常规牌要求己方空位与足够声望."""
    if cell.owner != owner:
        return False
    return bool(cell.card) if card['cover'] else not cell.card and cell.points >= card['need']


def _auras(board: list) -> dict:
    """按场上仍存在的来源计算持续效果, 供计分与移除通知复用."""
    result = {}
    for pos, cell in enumerate(board, 1):
        if not cell.card:
            continue
        card = _rules()['cards'][cell.card]
        for i, target in _targets(pos, cell.owner, card['area']):
            other = board[target - 1]
            for effect in card['effects'][i]:
                if effect in (101, 110) and other.card and other.owner == cell.owner:
                    result[pos, effect, target] = _rules()['effects'][effect]['amount']
    return result


def _powers(board: list, auras: dict) -> list:
    """将基础能力, 本局加成和当前光环相加, 空格记零."""
    values = [(_rules()['cards'][c.card]['power'] + c.bonus) if c.card else 0 for c in board]
    for (_, _, target), amount in auras.items():
        values[target - 1] += amount
    return values


def _place(board: list, pos: int, owner: int, card_id: int) -> list:
    """落牌后处理场地归属, 吸收和退场, 再按稳定顺序发送持续效果变化."""
    card = _rules()['cards'][card_id]
    old = _auras(board)
    before = _powers(board, old)
    removed = int(bool(board[pos - 1].card))
    source = board[pos - 1] = _Cell(owner, board[pos - 1].points, card_id)
    changes = []
    for _, target in _targets(pos, owner, card['control']):
        cell = board[target - 1]
        if not cell.card:
            cell.points = min(3, cell.points + 1) if cell.owner == owner else 1
            cell.owner = owner
    for i, target in _targets(pos, owner, card['area']):
        cell = board[target - 1]
        if not cell.card:
            continue
        for effect in card['effects'][i]:
            if effect == 111:
                source.bonus += before[target - 1]
            elif effect == 114:
                cell.card = cell.bonus = 0
                removed += 1
            else:
                continue
            changes.append((pos, effect, target, False))
    if removed:
        for index, cell in enumerate(board, 1):
            if cell.card and any(112 in effects for effects in _rules()['cards'][cell.card]['effects']):
                cell.bonus += removed * _rules()['effects'][112]['amount']
                changes.extend([(index, 112, index, False)] * removed)
    new = _auras(board)
    changes.extend((*key, True) for key in sorted(old.keys() - new.keys()))
    changes.extend((*key, False) for key in sorted(new.keys() - old.keys()))
    return [{'launch_pos': start, 'effect_id': effect, 'pos': end, 'is_remove': remove}
            for start, effect, end, remove in changes]


def _rival_move(game: BloodCardDuel, level: int) -> tuple:
    """本地牌手按合法落点选择, 优先级由基础能力, 可占领格及配置难度决定."""
    best = None
    for card_id in game.rival:
        card = _rules()['cards'][card_id]
        for pos, cell in enumerate(game.board, 1):
            if not _can_place(cell, card, _RIVAL):
                continue
            space = sum(1 for _, target in _targets(pos, _RIVAL, card['control'])
                        if not game.board[target - 1].card and game.board[target - 1].owner != _RIVAL)
            score = card['power'] + space * level
            if best is None or score > best[0]:
                best = score, card_id, pos
    if best is None:
        return 0, 0
    return best[1], best[2]


def _score(board: list) -> dict:
    """逐线累计双方能力, 仅胜线计入总分, 平局不算首通."""
    powers = _powers(board, _auras(board))
    red = black = 0
    lines = []
    for i in range(_HEIGHT):
        cells = range(i * _WIDTH, (i + 1) * _WIDTH)
        player = sum(powers[j] for j in cells if board[j].owner == _PLAYER)
        rival = sum(powers[j] for j in cells if board[j].owner == _RIVAL)
        lines.append({'index': i + 1, 'red_score': rival, 'black_score': player})
        red += rival if rival > player else 0
        black += player if player > rival else 0
    return {'red_sum_score': red, 'black_sum_score': black, 'line_score_list': lines,
            'success_flag': int(black > red), 'reason': 0}


def _end_turn(game: BloodCardDuel, stage: dict) -> tuple:
    """对手摸牌并行动, 双方都跳过或耗尽卡牌时结束对局."""
    if game.phase not in ('place', 'end'):
        raise ValueError('当前不能结束回合')
    draw = int(bool(game.reserve))
    if draw:
        game.rival.append(game.reserve.pop(0))
    pushes = [(68063, {'round': game.turn, 'get_num': draw})]
    card, pos = _rival_move(game, stage['level'])
    if card:
        game.rival.remove(card)
        changes = _place(game.board, pos, _RIVAL, card)
        pushes.append((68067, {'round': game.turn, 'card_id': card, 'pos': pos, 'influence_list': changes}))
    if (not card and game.phase == 'place') or not (game.hand or game.deck or game.rival or game.reserve):
        score = _score(game.board)
        pushes.append((68071, score))
        return pushes, bool(score['success_flag'])
    game.turn += 1
    game.phase = 'draw'
    pushes.append((68059, {'round': game.turn}))
    return pushes, False


def blood_duel_request(user: dict, current: BloodCardDuel | None, command: int, request: dict) -> tuple:
    """结算时分别推进首通、盖章和预览胜场, 保持终局通知在最后并在写盘后结束对局."""
    response = {'result': 0}
    pushes = []
    if command == 68078:
        return None, None, response, pushes
    if command == 68052:
        if current is not None:
            raise ValueError('江胡对局尚未结束')
        game = _start(user, request)
        response.update(order=1, card_id_list=game.hand)
        return game, None, response, pushes
    if current is None:
        raise ValueError('没有进行中的江胡对局')
    stage = _stage(user, current.stage)
    game = deepcopy(current)
    updated = None
    if command == 68054 and game.phase == 'exchange':
        exchanged = request.get('exchange_card_id_list', [])
        if len(exchanged) > len(game.deck):
            raise ValueError('牌堆不足')
        for card in exchanged:
            game.hand.remove(card)
        returned = game.deck[:len(exchanged)]
        game.hand.extend(returned)
        game.deck = game.deck[len(exchanged):] + list(exchanged)
        game.phase = 'draw'
        response['return_card_id_list'] = returned
        pushes = [(68057, {'exchange_num': 0}), (68059, {'round': game.turn})]
    elif command == 68060 and game.phase == 'draw':
        drawn = game.deck[:1]
        game.hand.extend(drawn)
        del game.deck[:len(drawn)]
        game.phase = 'place'
        response['return_card_id_list'] = drawn
    elif command == 68064 and game.phase == 'place':
        pos, card = request['pos'], request['card_id']
        if (card not in game.hand or not 1 <= pos <= len(game.board)
                or not _can_place(game.board[pos - 1], _rules()['cards'][card], _PLAYER)):
            raise ValueError('江胡落点或手牌无效')
        game.hand.remove(card)
        game.phase = 'end'
        response.update(use_seconds=request['use_seconds'], influence_list=_place(game.board, pos, _PLAYER, card))
    elif command == 68068:
        pushes, won = _end_turn(game, stage)
        if won and game.stage not in _cleared(user):
            updated = deepcopy(user)
            updated.setdefault('blood_card_stages', []).append(game.stage)
            if stage['rewards']:
                gains = give_items(updated, [{'id': i, 'num': n} for i, n in stage['rewards']])
                pushes.insert(-1, (17023, {'normal_items': [
                    {'id': item['id'], 'num': updated['materials'][str(item['id'])]} for item in gains]}))
        if won and stamp_task_open(_DUEL_STAMP):
            from .gameplay_data import task_data
            from .task_progress import advance_activity_task
            entry = user.get('tasks', {}).get(str(_DUEL_STAMP), {})
            wins = entry.get('progress', 0)
            if wins < 4 and not entry.get('complete_flag'):
                if updated is None:
                    updated = deepcopy(user)
                advance_activity_task(updated.setdefault('tasks', {}), _DUEL_STAMP, wins + 1)
                pushes.insert(-1, (28001, task_data(updated)))
        if won:
            from .preview_task import preview_task_progress_pushes
            candidate = updated if updated is not None else deepcopy(user)
            changes = preview_task_progress_pushes(user, candidate, duel_win=_ACTIVITY)
            if changes:
                updated = candidate
                pushes[-1:-1] = changes
        if pushes[-1][0] == 68071:
            game = None
    else:
        raise ValueError('江胡回合操作顺序无效')
    return game, updated, response, pushes
