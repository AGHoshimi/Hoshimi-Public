"""拾梦绘卷滑块拼图，按客户端点击的格子位置结算。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _stages() -> dict[int, dict]:
    """读取每关布局、目标和可求助的步数门槛。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivityPuzzleCfg')
        local result={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            assert(row.main_activity_id==81341 and row.block==0 and #row.default_array==row.type^2, '拾梦绘卷布局无效')
            result[#result+1]={id=id,width=row.type,initial=row.default_array,answer=row.correct_array,
                help=row.max_step,rewards=row.reward_item_list}
        end
        return result
    end)()""")
    return {row['id']: row for row in rows}


def _opened(activities: list[dict]) -> set[int]:
    """只开放拾梦绘卷主活动下处在有效窗口内的子关卡。"""
    now = int(time.time())
    opened = {row['activity_id']: row['template'] for row in activities if row['template'] in (134, 140)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if opened.get(81341) != 134:
        return set()
    return {stage for stage in _stages() if opened.get(stage) == 140}


def _board(stage: dict, saved: dict) -> list[int]:
    """恢复完整布局，拒绝有缺块或重复块的存档。"""
    board = saved.get('board', stage['initial'])
    if sorted(board) != sorted(stage['answer']):
        raise ValueError('拾梦绘卷布局无效')
    return list(board)


def sliding_puzzle_pushes(user: dict, activities: list[dict], activity: int | None = None) -> list[tuple]:
    """登录按关卡顺序下发，查询只回指定关卡，空格在完整数组中占一位。"""
    opened = _opened(activities)
    if not opened:
        return []
    pages = []
    archive = user.get('sliding_puzzle', {})
    for child, stage in _stages().items():
        if child not in opened or activity is not None and activity != child:
            continue
        saved = archive.get(str(child), {})
        board = _board(stage, saved)
        pages.append((60101, {
            'activity_id': child, 'is_clear': 2 if saved.get('cleared') else 1,
            'is_reward_admitted': 2 if saved.get('claimed') else 1,
            'change_times': saved.get('steps', 0), 'least_change_times': saved.get('best', 0),
            'puzzle': {'vacant_position': board.index(0) + 1, 'puzzle_data': board},
        }))
    return pages


def _move(stage: dict, saved: dict, position: int, final: bool) -> None:
    """只允许空格相邻的正交移动，最后一次交换必须与完成指令相符。"""
    board = _board(stage, saved)
    if not 1 <= position <= len(board) or board == stage['answer']:
        raise ValueError('拾梦绘卷格子无效或已完成')
    target, empty = position - 1, board.index(0)
    row, column = divmod(target, stage['width'])
    other_row, other_column = divmod(empty, stage['width'])
    if abs(row - other_row) + abs(column - other_column) != 1:
        raise ValueError('拾梦绘卷格子不相邻')
    board[target], board[empty] = board[empty], board[target]
    if final != (board == stage['answer']):
        raise ValueError('拾梦绘卷完成状态不符')
    steps = saved.get('steps', 0) + 1
    if steps > 0xffffffff:
        raise ValueError('拾梦绘卷步数超出范围')
    saved.update(board=board, steps=steps)
    if final:
        saved.update(cleared=1, best=min(saved.get('best') or steps, steps))


def sliding_puzzle_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """求助不记最少步数，重置保留通关及领奖资格，每关仅发奖一次。"""
    child = request['activity_id']
    if command != 60102 or child not in _opened(build_available_activities()):
        raise ValueError('拾梦绘卷关卡未开放')
    stage = _stages()[child]
    saved = user.setdefault('sliding_puzzle', {}).setdefault(str(child), {})
    operation = request['operate_type']
    if operation in (1, 5):
        _move(stage, saved, request.get('puzzle_id', 0), operation == 5)
    elif operation == 2:
        if saved.get('steps', 0) < stage['help'] or _board(stage, saved) == stage['answer']:
            raise ValueError('拾梦绘卷暂不可求助')
        saved.update(board=list(stage['answer']), cleared=1)
    elif operation == 3:
        saved.update(board=list(stage['initial']), steps=0)
    elif operation == 4:
        if not saved.get('cleared') or saved.get('claimed'):
            raise ValueError('拾梦绘卷尚未通关或已领奖')
        gains = give_items(user, [{'id': item, 'num': num} for item, num in stage['rewards']])
        saved['claimed'] = 1
        return {'result': 0, 'reward_list': gains}, inventory_pushes(user)
    else:
        raise ValueError('拾梦绘卷操作无效')
    return {'result': 0, 'reward_list': []}, []
