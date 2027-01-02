"""试玩协作的开战屏障, 原生输入广播与个人战果持久化."""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import count
import struct
import time

from config import TCP_GATEWAY_PORT
from .account_auth import matches_game_account
from .gameplay_protocol import encode_message
from .native_protocol import battle_report, fields, integer, message, read_varint
from .user_storage import get_user_manager

# The client Lua decoder cannot safely materialize a microsecond-scale uint64.
# Seconds plus an in-process counter remain unique for this service and stay within its supported range.
_numbers = count(int(time.time()))
_battles = {}
_FRAME_SECONDS = 0.033


def _packet(opcode, payload=b''):
    """广播包使用原生三字节头, 不带 TCP 长度或 RPC 标识."""
    return struct.pack('<BH', 0, opcode) + payload


@dataclass
class Seat:
    player: object
    position: int
    context: dict | None = None
    ready: bool = False
    offline: bool = False
    report: dict | None = None
    commands: dict = field(default_factory=dict)


@dataclass
class Battle:
    number: int
    room: object
    seats: list
    created: float = field(default_factory=time.monotonic)
    started: float = 0
    frame: int = 0
    inputs: list = field(default_factory=list)
    history: deque = field(default_factory=lambda: deque(maxlen=3600))

    def broadcast(self, packet):
        """向已绑定的席位排队, 由 UDP 事件循环按通道顺序投递."""
        for seat in self.seats:
            if seat.context is not None and not seat.offline:
                seat.context.setdefault('outbox', []).append(packet)

    def team(self, tag):
        """成员字典按房间阵容顺序绑定一基站位和网络实体编号."""
        return b''.join(message(tag, integer(1, seat.player.session.user_id) +
                               message(2, integer(1, seat.position) + integer(2, seat.position)))
                        for seat in self.seats)


def start_cooperation_battle(room):
    """先编码全员开战推送, 再登记本场唯一编号与固定阵容."""
    if room.battle is not None:
        return 6107, []
    number = next(_numbers)
    body = encode_message(54107, {'battle_start': {'result': 0, 'battle_id': number,
                          'battle_server_ip': '127.0.0.1', 'battle_server_port': str(TCP_GATEWAY_PORT)}})
    seats = [Seat(player, index) for index, player in enumerate(room.players.values(), 1)]
    battle = Battle(number, room, seats)
    _battles[number] = battle
    room.battle = battle
    return 0, [(seat.player.session, 54107, body) for seat in seats]


def disconnect_cooperation_battle(context):
    """只释放仍绑定此通道的席位, 新通道重连后旧通道失效."""
    battle = _battles.get(context.get('cooperation_battle'))
    if battle is None:
        return
    for seat in battle.seats:
        if seat.context is context:
            seat.context = None
            seat.offline = True
            battle.broadcast(_packet(145, integer(1, seat.position)))


def leave_cooperation_battle(room, uid):
    """离房同步离线席位, 战斗快照保留至成员完成结算或超时."""
    battle = room.battle
    if battle is None:
        return
    seat = next(seat for seat in battle.seats if seat.player.session.user_id == uid)
    if seat.context is not None:
        disconnect_cooperation_battle(seat.context)
    seat.offline = True


def tick_cooperation_battles(now=None):
    """按客户端默认 33 毫秒推进逻辑帧, 保存两分钟历史供通道重连补帧."""
    now = time.monotonic() if now is None else now
    for number, battle in list(_battles.items()):
        if now - battle.created > 1800:
            if battle.room.battle is battle:
                battle.room.battle = None
            del _battles[number]
            continue
        if not battle.started or all(seat.report is not None or seat.offline for seat in battle.seats):
            continue
        target = int((now - battle.started) / _FRAME_SECONDS)
        while battle.frame < target:
            battle.frame += 1
            payload = struct.pack('<I', battle.frame)
            payload += b''.join(struct.pack('<I', len(raw)) + raw for raw in battle.inputs)
            battle.inputs.clear()
            packet = _packet(124, payload)
            battle.history.append((battle.frame, packet))
            battle.broadcast(packet)


def _bind(battle, context, seat):
    """绑定席位并撤销旧通道, 仅在保有完整历史时允许重新加载战斗."""
    if seat.player.session.closed:
        raise ValueError('协作游戏连接已关闭')
    if seat.context is context:
        return
    if context.get('cooperation_battle') not in (None, battle.number):
        raise ValueError('协作通道已绑定其他战斗')
    if battle.history and battle.history[0][0] != 1:
        raise ValueError('协作重连历史已过期')
    if seat.context is not None:
        seat.context.pop('cooperation_battle', None)
        seat.context.pop('cooperation_uid', None)
        seat.context['outbox'] = []
    context['cooperation_battle'] = battle.number
    context['cooperation_uid'] = seat.player.session.user_id
    seat.context = context
    seat.offline = False


def _input(battle, seat, payload):
    """读取 Command.Write 的四个无标签整数, 校验所有权和指令重发."""
    if not battle.started or seat.report is not None or len(payload) > 4096:
        raise ValueError('协作输入阶段或长度无效')
    offset = 0
    values = []
    for _ in range(4):
        value, offset = read_varint(payload, offset)
        values.append(value)
    opcode, owner, command, frame = values
    if (opcode not in (*range(109, 123), *range(139, 149)) or owner != seat.position
            or not 0 < command < 2**31 or frame >= 2**32):
        raise ValueError('协作输入身份或指令无效')
    previous = seat.commands.get(command)
    if previous is not None:
        if previous != payload:
            raise ValueError('协作输入编号重复')
        return
    if sum(len(raw) + 4 for raw in battle.inputs) + len(payload) + 4 > 60000:
        raise ValueError('协作输入队列已满')
    seat.commands[command] = payload
    battle.inputs.append(payload)


def _record_result(battle, seat, values):
    """战果与个人结算快照同次保存, 重发返回首次结果且不重复发奖."""
    uid = seat.player.session.user_id
    result = values.get(3, [0])[0]
    if values.get(2, [0])[0] != uid or result not in (1, 2, 3, 4) or not battle.started:
        raise ValueError('协作战果身份或阶段无效')
    if seat.report is not None:
        return
    info = battle_report(values.get(4, [b''])[0])
    elapsed = info.get('2', 0)
    if type(elapsed) is not int or not 0 <= elapsed <= 1_800_000:
        raise ValueError('协作战斗时长无效')
    players = [{'player_id': peer.player.session.user_id, 'player_battle_info': peer.player.battle,
                'player_room_info': {'is_master': int(peer.player.session.user_id == battle.room.master),
                                     'is_ready': 0, 'be_liked_uids': list(peer.player.likes)}}
               for peer in battle.seats]
    page = {'battle_id': battle.number, 'result': min(result, 3), 'dest': 106,
            'timestamp': int(time.time()), 'use_seconds': elapsed // 1000,
            'star_list': [], 'all_drop_list': [], 'player_list': players, 'battle_record': []}
    encode_message(54111, {'result': 0, 'battle_result': page})
    manager = get_user_manager()
    with manager._lock:
        user = deepcopy(manager.get_user_by_uid(uid))
        user['cooperation_result'] = page
        manager.save_user(user)
    seat.report = page
    seat.player.session.user_data = user
    if all(peer.report is not None or peer.offline for peer in battle.seats):
        battle.room.battle = None
        for player in battle.room.players.values():
            player.ready = False


def cooperation_result(session, number):
    """读取本人保存的协作结果, 校验战斗编号与成员列表包含当前账号."""
    page = session.user_data.get('cooperation_result')
    if (type(number) is not int or number <= 0 or not isinstance(page, dict)
            or page.get('battle_id') != number):
        return {'result': 6106}
    players = page.get('player_list')
    if not isinstance(players, list):
        return {'result': 6106}
    members = set()
    for player in players:
        if not isinstance(player, dict):
            return {'result': 6106}
        uid = player.get('player_id')
        if type(uid) is not int or uid <= 0 or uid in members:
            return {'result': 6106}
        members.add(uid)
    if session.user_id not in members:
        return {'result': 6106}
    return {'result': 0, 'battle_result': page}


def handle_cooperation_battle(opcode, payload, context, reply):
    """先路由协作场次, 未命中时交还现有单人战斗处理入口."""
    if opcode == 123:
        battle = _battles.get(context.get('cooperation_battle'))
        if battle is None:
            return None
        seat = next(seat for seat in battle.seats if seat.context is context)
        _input(battle, seat, payload)
        return []
    values = fields(payload)
    number = values.get(2 if opcode == 130 else 1, [context.get('cooperation_battle', 0)])[0]
    battle = _battles.get(number)
    if battle is None:
        return None
    if opcode == 126:
        account = values.get(2, [b''])[0]
        if not isinstance(account, bytes):
            raise ValueError('协作账号格式无效')
        account = account.decode('utf-8')
        seat = next((seat for seat in battle.seats
                     if matches_game_account(seat.player.session.user_data, account)), None)
        if seat is None:
            raise ValueError('协作账号不属于此房间')
        _bind(battle, context, seat)
        return [reply(127, integer(1, number) + integer(2, seat.position) +
                      integer(3, values.get(3, [0])[0]))]
    if opcode == 128:
        return [reply(129, battle.team(1))]
    if opcode == 130:
        uid = values.get(1, [0])[0]
        seat = next((seat for seat in battle.seats if seat.player.session.user_id == uid), None)
        if (seat is None or context.get('cooperation_uid') != uid
                or seat.context is not context or values.get(4, [0])[0] != battle.room.version):
            raise ValueError('协作席位或战斗版本不匹配')
        was_ready = seat.ready
        seat.ready = True
        if not battle.started and all(peer.ready and peer.context is not None and not peer.offline
                                      for peer in battle.seats):
            battle.started = time.monotonic()
            battle.broadcast(_packet(125, integer(1, number) + battle.team(2)))
        elif battle.started and was_ready:
            context.setdefault('outbox', []).append(_packet(125, integer(1, number) + battle.team(2)))
            context['outbox'].extend(packet for _, packet in battle.history)
        return [reply(131, integer(1, uid))]
    seat = next((seat for seat in battle.seats if seat.context is context), None)
    if seat is None or seat.offline:
        raise ValueError('协作通道尚未绑定')
    if opcode == 137:
        _record_result(battle, seat, values)
        return [_packet(135, integer(1, 1)), reply(134, b'')]
    return []
