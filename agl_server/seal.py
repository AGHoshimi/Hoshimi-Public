"""百解钤印的九宫格、连线奖励与末票重置。"""

from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items

SEAL_ACTIVITY = 141931
_CELLS = (11, 12, 13, 21, 22, 23, 31, 32, 33)
_LINES = {
    0: 0b100010001, 4: 0b001010100,
    1: 0b001001001, 2: 0b010010010, 3: 0b100100100,
    10: 0b000000111, 20: 0b000111000, 30: 0b111000000,
}


@lru_cache(maxsize=1)
def _catalog() -> tuple:
    """按票面坐标加载格奖和线奖，以主奖线决定后续票的开放条件。"""
    data = read_client_data("""(function()
        local game=require('ActivitySealCfg')[141931]
        local cfg=require('ActivitySealTicketCfg')
        local result={cost=game.cost_item,tickets={}}
        for _,ticket in ipairs(game.ticket_list) do
            local rows={}
            for _,id in ipairs(cfg.get_id_list_by_ticket_id[ticket]) do
                local row=cfg[id]
                table.insert(rows,{pos=10*row.row+row.column,main=row.is_main_reward,items=row.reward_item_list})
            end
            table.insert(result.tickets,{id=ticket,rows=rows})
        end
        return result
    end)()""")
    tickets = {}
    for ticket in data['tickets']:
        prizes = {row['pos']: row['items'] for row in ticket['rows']}
        main, = (row['pos'] for row in ticket['rows'] if row['main'])
        if prizes.keys() != set(_CELLS).union(_LINES) or main not in _LINES:
            raise ValueError('钤印票面配置无效')
        tickets[ticket['id']] = (prizes, _LINES[main])
    key, num = data['cost']
    return [{'id': key, 'num': num}], tickets


def _active(activities: list[dict]) -> bool:
    """核对百解钤印活动、模板和排期。"""
    now = int(time.time())
    return any(row['activity_id'] == SEAL_ACTIVITY and row['template'] == 193 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _boards(user: dict, tickets: dict) -> list[int]:
    """按配置顺序恢复已使用的票，每格占一位，连线资格直接从印记推导。"""
    boards = user.get('seal_tickets', [])
    if not isinstance(boards, list) or len(boards) > len(tickets):
        raise ValueError('钤印存档无效')
    unlocked = True
    for mask, (_, main) in zip(boards, tickets.values()):
        if not unlocked or type(mask) is not int or not 0 <= mask < 512:
            raise ValueError('钤印票面或前置无效')
        unlocked = mask & main == main
    return boards


def _coordinate(pos: int) -> dict:
    """将十进制坐标还原为客户端的行和列。"""
    return {'row': pos // 10, 'column': pos % 10}


def seal_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """同步每张已使用的票，包括重置后的空白末票。"""
    if not _active(activities):
        return []
    _, tickets = _catalog()
    try:
        boards = _boards(user, tickets)
    except ValueError:
        return []
    rows = []
    for key, mask in zip(tickets, boards):
        stamps = [_coordinate(pos) for index, pos in enumerate(_CELLS) if mask & (1 << index)]
        rewards = [_coordinate(pos) for pos, line in _LINES.items() if mask & line == line]
        rows.append({'ticket_id': key, 'stamp_list': stamps, 'reward_list': rewards})
    return [(64101, {'activity_id': SEAL_ACTIVITY, 'ticket_list': rows})]


def seal_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """从空格中抽取一格，结算本次新增的全部连线；末票取得主奖后才能重置。"""
    if request['activity_id'] != SEAL_ACTIVITY or not _active(build_available_activities()):
        raise ValueError('钤印活动未开放')
    cost, tickets = _catalog()
    key = request['ticket_id']
    ids = list(tickets)
    index = ids.index(key)
    boards = _boards(user, tickets)
    if index > len(boards):
        raise ValueError('前置票未开启')
    if index == len(boards):
        if index:
            previous = tickets[ids[index - 1]][1]
            if boards[-1] & previous != previous:
                raise ValueError('前置主奖未领取')
        boards.append(0)
    prizes, main = tickets[key]
    mask = boards[index]
    if command == 64102:
        if key != ids[-1] or mask & main != main:
            raise ValueError('未取得末票主奖')
        boards[index] = 0
        return {'result': 0}, []
    empty = [offset for offset in range(9) if not mask & (1 << offset)]
    if not empty:
        raise ValueError('该票已满')
    spend_items(user, cost)
    offset = secrets.choice(empty)
    pos = _CELLS[offset]
    updated = mask | (1 << offset)
    normal = [{'id': item, 'num': num} for item, num in prizes[pos]]
    special = [{'id': item, 'num': num} for coord, line in _LINES.items()
               if updated & line == line and mask & line != line for item, num in prizes[coord]]
    give_items(user, normal + special)
    boards[index] = updated
    user['seal_tickets'] = boards
    return {'result': 0, 'coordinate': _coordinate(pos), 'cost_item_list': cost,
            'normal_reward_list': normal, 'special_reward_list': special}, inventory_pushes(user)
