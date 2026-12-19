"""旧版决斗者之战的本地对手、结算规则、计分与进阶徽章事实。"""

from copy import deepcopy
import time

from .resident_catalog import resident_config, resident_rows
from .resident_autochess_round import chess_setting, chess_stat


def match_distance(left: int, right: int) -> int:
    """整数差距使用双端都能精确执行的最大／最小值，不依赖额外运行函数。"""
    return max(left,right)-min(left,right)


def classic_enemy(game: dict) -> dict:
    """只使用本机type=2队伍，以回合／胜场／生命匹配并按ID稳定选择。"""
    rows=[r for r in resident_rows('AutoChessTeamCfg') if r['type']==2]
    if not rows:raise ValueError('本机缺少决斗者之战对手')
    return min(rows,key=lambda r:(match_distance(r['round'],game['round']),match_distance(r['win_num'],game['player']['wins']),
        match_distance(r['hp_num'],game['player']['hp']),r['id']))


def player_damage(rows: list) -> int:
    """312为持有期间的玩家伤害，独立于准备格子／玩家回合键，不重复安装。"""
    return 1+sum(resident_config('AutoChessBuffCfg',b['buff_id'])['param'][2]
        for row in rows for b in row['buff_list'] if b['buff_id'] in (3121,3122,3123))


def classic_score(game: dict) -> tuple:
    """明确本地基础计分，只计算可确定的胜场、生命、回合与无败，不猜特殊成就。"""
    wins=game['player']['wins'];hp=max(0,game['player']['hp'])
    win_limit=chess_setting('auto_chess_win_limit');hp_limit=chess_setting('auto_chess_lose_limit')
    points={10011:resident_config('AutoChessPVPScoreCfg',10011)['param1'] if wins>=win_limit and game['losses']==0 else 0,
        10021:resident_config('AutoChessPVPScoreCfg',10021)['param1']*wins//win_limit,
        10031:max(0,resident_config('AutoChessPVPScoreCfg',10031)['param1']-(hp_limit-hp)*resident_config('AutoChessPVPScoreCfg',10031)['param2']),
        10041:max(0,resident_config('AutoChessPVPScoreCfg',10041)['param2']-game['round'])*resident_config('AutoChessPVPScoreCfg',10041)['param1']}
    details=[{'key':key,'value':points[key]} for key in sorted(points)]
    return sum(points.values()),details


def confirm_medal_facts(state: dict, game: dict, facts: dict) -> list:
    """已确认单局统计推进进阶，召唤仅取单回合，失败也只计实际发生的效果。"""
    stats=game.setdefault('medal_stats',{'max_body':0,'max_summons':0,'shields':0,'hurt_effects':0})
    stats['max_body']=max(stats['max_body'],game.get('prepare_max_body',0),facts.get('max_body',0))
    stats['max_summons']=max(stats['max_summons'],facts.get('summons',0))
    stats['shields']+=facts.get('shields',0);stats['hurt_effects']+=facts.get('hurt_effects',0)
    targets={1001:stats['max_body']>=200,1002:stats['max_summons']>=6,
        1003:stats['shields']>=30,1004:stats['hurt_effects']>=120}
    unlocked=[]
    for row in state.get('medal',[]):
        if row['level']==1 and targets.get(row['id'],False):
            row.update(level=2,upgrade_time=int(time.time()));unlocked.append(row['id'])
    game.setdefault('earned_medals',[]).extend(unlocked)
    return unlocked


def classic_record(game: dict, result: int) -> dict:
    """保存原始p89 battle_record，荣誉记录与普通历史共享完整对局描述。"""
    from .resident_autochess_round import player_base
    point,details=classic_score(game)
    return {'time':int(time.time()),'result':result,'auto_chessboard_info':{
        'base_info_list':player_base(game),'chess_list':deepcopy(game['chess_list'])},
        'point':point,'point_detail':details,'medal_ids':list(game.get('earned_medals',[]))}


def classic_history(state: dict) -> dict:
    """登录和查询逐条筛选可编码的战绩，保留原顺序、零分局和中途获得的徽章。"""
    def records(key: str) -> list:
        rows = state.get(key) if isinstance(state, dict) else None
        if not isinstance(rows, list):
            return []
        return [deepcopy(row) for row in rows if _valid_classic_record(row)]

    return {'result': 0, 'record': records('classic_records'), 'medal_record': records('medal_records')}


def _classic_uint(value) -> bool:
    """棋盘编号按协议的无符号 32 位整数读取，拒绝布尔值和文本。"""
    return type(value) is int and 0 <= value < 2**32


def _classic_values(rows: list) -> bool:
    """校验棋盘属性、计分和增益参数共用的 chess_kv，保留有符号值和战斗编号。"""
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict) or row.keys() - {'key', 'value', 'value2'}:
            return False
        if not _classic_uint(row.get('key')) or type(row.get('value')) is not int or not -2**31 <= row['value'] < 2**31:
            return False
        extra = row.get('value2', 0)
        if type(extra) is not int or not -2**63 <= extra < 2**63:
            return False
    return True


def _classic_piece(piece: dict) -> bool:
    """只接收可按原始棋子和增益描述编码的记录，缺失的可选列表按空列表处理。"""
    ids = ('unique_id', 'chess_id', 'index')
    if not isinstance(piece, dict) or piece.keys() - {*ids, 'chess_attr_list', 'buff_list'}:
        return False
    if not all(_classic_uint(piece.get(k)) for k in ids) or not _classic_values(piece.get('chess_attr_list', [])):
        return False
    buffs = piece.get('buff_list', [])
    if not isinstance(buffs, list):
        return False
    optional = ('owner_type', 'source_type', 'source_uid', 'source_cfg_id')
    for buff in buffs:
        if not isinstance(buff, dict) or buff.keys() - {'unique_id', 'buff_id', *optional, 'other_param'}:
            return False
        if not _classic_uint(buff.get('unique_id')) or not _classic_uint(buff.get('buff_id')):
            return False
        if not all(_classic_uint(buff.get(k, 0)) for k in optional) or not _classic_values(buff.get('other_param', [])):
            return False
    return True


def _valid_classic_record(record: dict) -> bool:
    """按 p89 的字段类型检查对局，历史记录允许省略空列表。"""
    required = ('time', 'result', 'point')
    if not isinstance(record, dict) or record.keys() - {*required, 'auto_chessboard_info', 'point_detail', 'medal_ids'}:
        return False
    if not all(_classic_uint(record.get(key)) for key in required):
        return False
    board = record.get('auto_chessboard_info')
    if not isinstance(board, dict) or board.keys() - {'base_info_list', 'chess_list'}:
        return False
    if not _classic_values(board.get('base_info_list', [])) or not _classic_values(record.get('point_detail', [])):
        return False
    pieces = board.get('chess_list', [])
    medals = record.get('medal_ids', [])
    return (isinstance(pieces, list) and all(_classic_piece(piece) for piece in pieces)
            and isinstance(medals, list) and all(_classic_uint(medal) for medal in medals))


def classic_best_record(account: dict) -> dict | None:
    """榜单和阵容共用已结算的最高分单局，同分保留先写入的完整记录。"""
    resident = account.get('resident')
    state = resident.get('autochess') if isinstance(resident, dict) else None
    records = state.get('classic_records') if isinstance(state, dict) else None
    if not isinstance(records, list):
        return None
    best = None
    score = 0
    for record in records:
        if not isinstance(record, dict) or type(record.get('point')) is not int:
            continue
        if record['point'] <= score or record.get('result') not in (4, 5) or not _valid_classic_record(record):
            continue
        board = record['auto_chessboard_info']
        if not record['time'] or not board.get('base_info_list') or 'chess_list' not in board:
            continue
        if sum(row['value'] for row in record.get('point_detail', [])) != record['point']:
            continue
        score, best = record['point'], record
    return best
