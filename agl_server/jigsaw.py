"""分区拼图与旋转拼图，按活动隔离布局、线索和领取记录。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """统一两类配置的位置编号，旋转区额外保留同组内的局部位置。"""
    games = read_client_data("""(function()
        local result={}
        local clues=require('PuzzleNewClueCfg')
        local function add(cfg,template)
            for _,id in ipairs(cfg.all) do
                local row=cfg[id]
                local game={id=id,template=template,coin=row.coin_id[1],regions={},groups={},clues={},answer={},initial={}}
                local groups={}
                if template==214 then
                    game.fragment=row.fragment_id[1]
                    game.tip=row.clue_tips_id[1]
                    game.answer=row.correct_array
                    for index in ipairs(game.answer) do game.initial[index]=0 end
                else
                    game.final=row.final_reward
                    for _,group in ipairs(row.area_type_list) do
                        game.groups[#game.groups+1]=group[1]
                        for _,key in ipairs(group[2]) do groups[key]=group[1] end
                    end
                end
                for index,area in ipairs(template==214 and row.area_fragment_list or row.correct_array) do
                    local key=area[1]
                    local region={id=key,group=groups[key] or 0,pieces=area[2],rewards=row.reward_area_list[index][2]}
                    game.regions[index]=region
                    if template==226 then
                        for pos,piece in ipairs(area[2]) do
                            game.answer[#game.answer+1]=piece
                            game.initial[#game.initial+1]=row.default_array[index][2][pos]
                        end
                    end
                end
                for _,key in ipairs(row.clue_id or clues.get_id_list_by_main_activity_id[id]) do
                    game.clues[#game.clues+1]={id=key,group=clues[key].area_type}
                end
                result[#result+1]=game
            end
        end
        add(require('PuzzleNewCfg'),214)
        add(require('TangramPuzzleCfg'),226)
        return result
    end)()""")
    for game in games:
        positions = {piece: index for index, piece in enumerate(game['answer'])}
        game['positions'] = positions
        game['slots'] = {}
        for region in game['regions']:
            region['indices'] = [positions[piece] for piece in region['pieces']]
            for offset, index in enumerate(region['indices']):
                game['slots'][index] = (region, offset)
        game['regions'] = {region['id']: region for region in game['regions']}
        game['clues'] = {clue['id']: clue['group'] for clue in game['clues']}
    return {game['id']: game for game in games}


def _opened(activities: list[dict]) -> dict:
    """排期同时匹配活动编号、模板和有效期才允许读取配置。"""
    now = int(time.time())
    active = {row['activity_id']: row['template'] for row in activities if row['template'] in (214, 226)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not active:
        return {}
    return {key: game for key, game in _catalog().items() if active.get(key) == game['template']}


def _state(user: dict, game: dict) -> dict:
    """恢复配置布局和顺序开放状态, 拒绝重复碎片, 跨组移动和无效领取记录."""
    archive = user.get('jigsaw', {})
    if not isinstance(archive, dict):
        raise ValueError('拼图存档无效')
    key = str(game['id'])
    exists = key in archive
    saved = archive.get(key, {}) if exists else {}
    if not isinstance(saved, dict):
        raise ValueError('拼图存档无效')
    progressive = saved.get('progressive', 0) if exists else 1
    if type(progressive) is not int or progressive not in (0, 1):
        raise ValueError('拼图开放状态无效')
    if 'board' in saved:
        board = saved['board']
    elif progressive:
        board = [0] * len(game['answer'])
        _open_next_groups(game, board)
    else:
        board = game['initial']
    if not isinstance(board, list) or len(board) != len(game['answer']):
        raise ValueError('拼图格数无效')
    if progressive:
        _validate_progressive(game, board)
    seen = set()
    for index, piece in enumerate(board):
        if type(piece) is not int:
            raise ValueError('拼图编号无效')
        if not piece and (game['template'] == 214 or progressive and game['template'] == 226):
            continue
        if piece not in game['positions'] or piece in seen:
            raise ValueError('拼图碎片错误或重复')
        seen.add(piece)
        if game['slots'][index][0]['group'] != game['slots'][game['positions'][piece]][0]['group']:
            raise ValueError('拼图碎片分组错误')
    state = dict(saved, board=list(board), progressive=progressive)
    awards = set(game['regions'])
    if game['template'] == 226:
        awards.add(0)
    tips = game['clues'] if game['template'] == 214 else set()
    for field, allowed in [('claimed', awards), ('clues', game['clues']), ('tips', tips)]:
        values = saved.get(field, [])
        if (not isinstance(values, list) or any(type(key) is not int or key not in allowed for key in values)
                or len(values) != len(set(values))):
            raise ValueError('拼图领取或线索记录无效')
        state[field] = list(values)
    if any(not _clue_ready(game, state, key) for key in state['clues'] + state['tips']):
        raise ValueError('拼图线索未解锁')
    if 0 in state['claimed'] and len(state['clues']) != len(game['clues']):
        raise ValueError('拼图最终奖励记录无效')
    return state


def _page(game: dict, state: dict) -> tuple:
    """65301 用有序空位和压紧的非空碎片还原布局，两者均从一开始计数。"""
    board = state['board']
    puzzle = dict(vacant_position=[index for index, piece in enumerate(board, 1) if not piece],
                  puzzle_data=[piece for piece in board if piece])
    return 65301, dict(activity_id=game['id'], area_award_id=state['claimed'], puzzle=puzzle,
                       clue_list=state['clues'], clue_tip_list=state['tips'])


def jigsaw_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录按两类配置顺序下发开放的拼图。"""
    return [_page(game, _state(user, game)) for game in _opened(activities).values()]


def _solved(game: dict, board: list, region: dict) -> bool:
    """按区域配置的真实位置逐格比较，不假设碎片编号连续。"""
    return all(board[index] == game['answer'][index] for index in region['indices'])


def _group_indices(game: dict, group: int) -> list[int]:
    """返回该分组在旋转棋盘中的全部位置."""
    return [index for index, slot in game['slots'].items() if slot[0]['group'] == group]


def _group_solved(game: dict, board: list, group: int) -> bool:
    """分组内每个旋转区都逐格正确时才视为完成."""
    return all(_solved(game, board, region) for region in game['regions'].values()
               if region['group'] == group)


def _open_next_groups(game: dict, board: list) -> None:
    """按配置分组顺序开放布局, 只在更早分组全部完成后填入下一组碎片."""
    unlocked = True
    for group in game['groups']:
        indices = _group_indices(game, group)
        if unlocked:
            for index in indices:
                if not board[index]:
                    board[index] = game['initial'][index]
        unlocked = unlocked and _group_solved(game, board, group)


def _validate_progressive(game: dict, board: list) -> None:
    """已开放分组须完整, 后续分组须全空, 防止存档跳过分组开放顺序."""
    unlocked = True
    for group in game['groups']:
        indices = _group_indices(game, group)
        occupied = [bool(board[index]) for index in indices]
        if unlocked and not all(occupied) or not unlocked and any(occupied):
            raise ValueError('拼图分组开放状态无效')
        unlocked = unlocked and _group_solved(game, board, group)


def _move(game: dict, board: list, move: dict) -> None:
    """普通拼图交换未就位格，旋转拼图只允许首格转动或同组相同局部位置对调。"""
    piece, target = move['puzzle_id'], move['target_position'] - 1
    if not piece or piece not in board or not 0 <= target < len(board) or board[target] == piece:
        raise ValueError('拼图移动目标无效')
    source = board.index(piece)
    if game['template'] == 214:
        if piece == game['answer'][source] or board[target] == game['answer'][target]:
            raise ValueError('已就位碎片不能移动')
    else:
        region, offset = game['slots'][source]
        other, position = game['slots'][target]
        group = region['group']
        if other['group'] != group or all(_solved(game, board, area) for area in game['regions'].values()
                                         if area['group'] == group):
            raise ValueError('拼图分组无效或已完成')
        if region == other:
            indices = region['indices']
            if offset or position not in (1, len(indices) - 1):
                raise ValueError('旋转方向无效')
            pieces = [board[index] for index in indices]
            for index, value in enumerate(pieces):
                board[indices[(index + position) % len(indices)]] = value
            _open_next_groups(game, board)
            return
        if offset != position:
            raise ValueError('拼图交换位置不符')
    board[source], board[target] = board[target], board[source]
    _open_next_groups(game, board)


def _clue_ready(game: dict, state: dict, key: int) -> bool:
    """普通拼图须领完分区奖，旋转拼图仅检查线索所属组。"""
    return key in game['clues'] and all(region['id'] in state['claimed'] for region in game['regions'].values()
                                       if region['group'] == game['clues'][key])


def _operate(game: dict, state: dict, request: dict) -> list:
    """按配置扣除单次费用，放置优先用首个空位和倒序首块未出现的碎片。"""
    board, answer = state['board'], game['answer']
    kind, key = request['type'], request.get('extra', 0)
    if kind in (3, 5):
        if not _clue_ready(game, state, key) or key in state['clues']:
            raise ValueError('线索未解锁或已经查看')
        if kind == 3:
            state['clues'].append(key)
            return []
        if game['template'] != 214 or key in state['tips']:
            raise ValueError('线索提示不可用')
        state['tips'].append(key)
        return game['tip']
    if kind == 2 and game['template'] == 214 and 0 in board:
        board[board.index(0)] = next(piece for piece in reversed(answer) if piece not in board)
        return game['fragment']
    if kind == 6 and game['template'] == 214:
        for index, piece in enumerate(board):
            if piece and piece != answer[index]:
                target = game['positions'][piece]
                board[index], board[target] = board[target], piece
                return game['coin']
    if kind == 8 and game['template'] == 226 and board != answer:
        state['board'] = list(answer)
        return game['coin']
    raise ValueError('拼图操作不可用')


def _claim(user: dict, game: dict, state: dict, ids: list) -> list:
    """整批验证区域后一次发奖，零号最终奖要求已查看全部线索。"""
    if not ids or len(ids) != len(set(ids)) or set(ids).intersection(state['claimed']):
        raise ValueError('分区奖励列表为空或重复')
    rewards = []
    for key in ids:
        if key == 0 and game['template'] == 226 and len(state['clues']) == len(game['clues']):
            pairs = game['final']
        elif key in game['regions'] and _solved(game, state['board'], game['regions'][key]):
            pairs = game['regions'][key]['rewards']
        else:
            raise ValueError('拼图区域未完成')
        rewards.extend({'id': item, 'num': amount} for item, amount in pairs)
    state['claimed'].extend(ids)
    return give_items(user, rewards)


def jigsaw_request(user: dict, command: int, request: dict) -> tuple[dict, list, list]:
    """活动事务统一提交布局、奖励与消耗，服务端放置后在应答前准备最新布局。"""
    game = _opened(build_available_activities()).get(request['activity_id'])
    if not game:
        raise ValueError('拼图活动未开放')
    state = _state(user, game)
    result, before, pushes = {'result': 0}, [], []
    if command == 65302:
        _move(game, state['board'], request)
    elif command == 65308:
        moves = request['operate_list']
        if not moves or any(move['is_force'] for move in moves):
            raise ValueError('拼图批量移动为空或包含未知强制操作')
        for move in moves:
            _move(game, state['board'], move)
    elif command == 65304:
        result['reward_list'] = _claim(user, game, state, request['award_id'])
        pushes = inventory_pushes(user)
    elif command == 65306:
        cost = _operate(game, state, request)
        if cost:
            spend_items(user, [{'id': cost[0], 'num': cost[1]}])
            pushes = inventory_pushes(user)
        if request['type'] in (2, 6, 8):
            before.append(_page(game, state))
    else:
        raise ValueError('未知拼图操作')
    user.setdefault('jigsaw', {})[str(game['id'])] = state
    return result, before, pushes
