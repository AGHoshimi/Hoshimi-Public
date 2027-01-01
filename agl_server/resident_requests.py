"""常驻接口路由与操作后的定向同步。"""

from copy import deepcopy

from .resident_catalog import append_unique, resident_config
from .resident_data import resident_state, resident_pushes
from .resident_minigames import MINIGAME_COMMANDS, minigame_request
from .resident_rogue import ROGUE_COMMANDS, rogue_request, rogue_data
from .resident_world import WORLD_COMMANDS, world_activity_open, world_request
from .resident_board import BOARD_COMMANDS, board_request
from .resident_autochess import AUTOCHESS_COMMANDS, auto_request
from .resident_card import CARD_COMMANDS
from .resident_sidegames import SIDE_COMMANDS, side_request
from .resident_match import ONLINE_COMMANDS
from .resident_hodur import HODUR_COMMANDS, hodur_request

RESIDENT_COMMANDS = ROGUE_COMMANDS | MINIGAME_COMMANDS | WORLD_COMMANDS | BOARD_COMMANDS | AUTOCHESS_COMMANDS | CARD_COMMANDS | SIDE_COMMANDS | ONLINE_COMMANDS | {79602, 89422, 89424, 89426,
    90080, 89206, 89208, 12100, 85106, 28834, 83402, 83404}


def resident_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """分发常驻玩法, 按活动保存箱庭地图并同步春节曲目进度."""
    if command in (69004, 69006):
        from .resident_hodur_rank import hodur_rank_request
        return hodur_rank_request(user, command, request), []
    if command == 89206:
        from .resident_autochess_pvp import classic_history
        return classic_history(user.get('resident', {}).get('autochess', {})), []
    if command == 89208:
        from .resident_hodur_rank import classic_rank_team
        return classic_rank_team(user, request), []
    if command in BOARD_COMMANDS:
        return board_request(user, command, request)
    if command in AUTOCHESS_COMMANDS:
        return auto_request(user, command, request)
    if command in SIDE_COMMANDS:
        return side_request(user, command, request)
    if command in WORLD_COMMANDS:
        return world_request(user, command, request)
    if command in ROGUE_COMMANDS:
        result = rogue_request(user, command, request)
        from .resident_tasks import update_rogue_tasks
        update_rogue_tasks(user)
        return result, [] if command in (89620, 89622, 89626, 89628) else [(89601, rogue_data(user))]
    if command in HODUR_COMMANDS:
        return hodur_request(user, command, request)
    state = resident_state(user)
    result = {'result': 0}
    commands = set()
    if command in MINIGAME_COMMANDS:
        result = minigame_request(user, state, command, request)
        if command == 85102:
            claimed = state['point_rewards']
            return result, [(60107, {'reward_info_list': claimed}), (85101, {'reward_list': claimed})]
        commands = {24052: {24051}, 24054: {24051}, 12120: {12119},
            60054: {60107, 85101, 24051, 60201}, 61048: {61047}, 61050: {60107, 85101},
            84332: {84331}, 84334: {84331}, 89002: set(), 89004: set(),
            89006: set(), 89008: set(), 89402: {89401}, 89404: {89401},
            89702: {89701}, 89704: {89701}, 89706: {89701}, 89708: {89701}}[command]
    elif command == 79602:
        if not world_activity_open(request['activity_id']):
            raise ValueError('箱庭地图活动未开放')
        rows = state['world'].setdefault(str(request['activity_id']), {})
        for row in request['stage_list']:
            cfg = resident_config('SandPlayMapCfg', row['stage_id'])
            if cfg['activity_id'] != request['activity_id']:
                raise ValueError('地图不属于当前活动')
            rows[str(row['stage_id'])] = deepcopy(row)
    elif command == 90080:
        # 没有参与过对局的账号应返回空记录，而不是内部错误。
        result['record_list']=state['autochess'].get('records',[])
    elif command == 12100:
        if not request['language'] or len(request['language']) > 32:
            raise ValueError('语言设置无效')
        user['language'] = request['language']
    elif command == 28834:
        append_unique(user.setdefault('qworld_unlocked_functions', []), request['sys_id'])
    elif command == 85106:
        rows = state['unlock_states']
        row = next((r for r in rows if r['id'] == request['id']), None)
        if row is None:
            row = {'id': request['id'], 'opts': {}}
            rows.append(row)
        row['opts'][str(request['opt']['key'])] = request['opt']['value']
    else:
        raise ValueError('常驻请求尚未实现')
    pushes = [(c, v) for c, v in resident_pushes(user) if c in commands] if commands else []
    if command == 60054:
        from .historical_challenges import historical_challenge_claim_pushes
        pushes.extend(historical_challenge_claim_pushes(user, request.get('point_reward_id_list', [])))
    if command == 61048 and request['id'] == 62:
        from .resident_world import spring_world_pushes
        pushes.extend(spring_world_pushes(user, 10114))
    return result, pushes
