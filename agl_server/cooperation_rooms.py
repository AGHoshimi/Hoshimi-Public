"""联机试玩的房间、匹配队列和好友邀请，按在线连接维护。"""

from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import count
import time

from .battle_heroes import trial_battle_hero
from .cooperation_invites import invite_restrictions, can_receive_invitation, record_cooperation_players
from .friends import friend_book, friend_lists
from .gameplay_protocol import encode_message, read_client_data
from .local_social import public_profile
from .user_storage import get_user_manager

COOPERATION_COMMANDS = {37010, 37012, 37014, 37016, 37018, 37020, 37022, 37024, 37026, 37028,
                        37030, 37034, 37036, 37038, 37110, 37112, 37120}
_DEMO = {'dest': 106, 'type': 1001, 'activity_id': 0}
_PUBLIC = 1
_CAPACITY = 3
_INVITE_SECONDS = 300


@dataclass
class Invitation:
    data: dict
    accepted: bool = False


@dataclass
class Player:
    session: object
    hero: int
    battle: dict
    ready: bool = False
    invitations: dict[int, Invitation] = field(default_factory=dict)
    likes: tuple[int, ...] = ()


@dataclass
class Room:
    number: int
    version: int
    available: int
    master: int
    players: dict[int, Player]
    battle: object = None

    def snapshot(self, full: bool) -> tuple[int, bytes]:
        """成员或角色变化发送完整阵容, 准备, 点赞和房主变化只发房间字段."""
        info = dict(_DEMO, room_id=self.number, available=self.available, player_list=[])
        if not full:
            del info['activity_id']
        for uid, player in self.players.items():
            state = {'is_master': int(uid == self.master), 'is_ready': int(player.ready or uid == self.master)}
            state['be_liked_uids'] = list(player.likes)
            row = {'player_id': uid, 'player_room_info': state}
            if full:
                row['player_battle_info'] = player.battle
            info['player_list'].append(row)
        command = 54101 if full else 54103
        return command, encode_message(command, {'room_info': info})


_numbers = count(100001)
_messages = count(1)
_rooms: dict[int, Room] = {}
_waiting: dict[int, tuple[int, Player]] = {}


@lru_cache(maxsize=1)
def _settings() -> dict:
    """试用模板、聊天长度和贴纸编号取自当前客户端。"""
    return read_client_data('''(function()
        local demo=require('ActivityCooperationDemoCfg')[106]
        return {heroes=demo.hero_standard_system_id_list,limit=require('GameSetting').chat_length_max.value[1],
                stickers=require('ChatStickerCfg').all}
    end)()''')


def _player(session, heroes: list, room: Room | None = None) -> Player | None:
    """只允许单个试玩角色，按房号空阵容加入时选首个未占用模板。"""
    allowed = _settings()['heroes']
    if not heroes and room is not None:
        occupied = {player.hero for player in room.players.values()}
        template = next((hero for hero in allowed if hero not in occupied), None)
    elif len(heroes) == 1 and heroes[0]['hero_type'] == 2 and not heroes[0].get('owner_id'):
        template = heroes[0]['hero_id']
    else:
        return None
    if template not in allowed:
        return None
    hero = trial_battle_hero(template)
    if not hero:
        return None
    user = session.user_data
    battle = {'channel': 1, 'server': 1, 'hero_list': [hero], 'nick': user.get('nick', 'Developer'),
              'level': user.get('level', 80), 'icon': user.get('icon', 1084), 'frame': user.get('icon_frame', 2001)}
    return Player(session, template, battle)


def _room_of(uid: int) -> Room | None:
    """同一账号的其他连接不能重复入房。"""
    return next((room for room in _rooms.values() if uid in room.players), None)


def _compatible(user: dict, players: dict[int, Player]) -> bool:
    """入房和匹配都重新核对全体成员的双向黑名单。"""
    book = friend_book()
    blocked = friend_lists(book, user)['blacklist']
    for uid in players:
        peer = get_user_manager().read_social_user(uid)
        if not peer or uid in blocked or user['uid'] in friend_lists(book, peer)['blacklist']:
            return False
    return True


def _can_invite(sender: int, recipient: dict, kind: int) -> bool:
    """邀请发出, 恢复, 接受和入房时重新验证来源关系."""
    source = get_user_manager().read_social_user(sender)
    return bool(source and can_receive_invitation(source, recipient, kind))


def _invitation(player: Player, uid: int, now: int) -> Invitation | None:
    """客户端在发出后第 301 秒将邀请标记过期。"""
    invite = player.invitations.get(uid)
    if invite and now - invite.data['timestamp'] > _INVITE_SECONDS:
        del player.invitations[uid]
        return None
    return invite


def cooperation_login(user: dict) -> dict:
    """只恢复仍有空位且未接受的好友邀请。"""
    invites = []
    now = int(time.time())
    for room in _rooms.values():
        if len(room.players) == _CAPACITY:
            continue
        for sender, player in room.players.items():
            invite = _invitation(player, user['uid'], now)
            if invite and not invite.accepted and _can_invite(sender, user, invite.data['type']) and _compatible(user, room.players):
                invites.append(invite.data)
    return {'type_list': invite_restrictions(user), 'invite_list': invites}


def _publish(room: Room, *, full: bool, entering: tuple = (), leaving: Player | None = None,
             kicked: bool = False) -> list:
    """先编码本次所有通知，再替换房间，入房者先收阵容再打开界面。"""
    events = []
    if room.players:
        command, body = room.snapshot(full)
        events.extend((player.session, command, body) for player in room.players.values())
    if entering:
        opened = encode_message(37097, {'result': 0})
        events.extend((room.players[uid].session, 37097, opened) for uid in entering)
    if leaving:
        events.append((leaving.session, 37099, encode_message(37099, {'reason': 330009 if kicked else 0})))
    if entering:
        record_cooperation_players([player.session.user_data for player in room.players.values()])
    if room.players:
        _rooms[room.number] = room
        if room.battle is not None:
            room.battle.room = room
    else:
        _rooms.pop(room.number, None)
    for uid in entering:
        _waiting.pop(uid, None)
        for active in _rooms.values():
            for player in active.players.values():
                player.invitations.pop(uid, None)
    return events


def _leave(room: Room, uid: int, kicked: bool = False) -> list:
    """离开时撤销本人的点赞, 房主由最早加入的剩余成员接任."""
    from .cooperation_battle import leave_cooperation_battle
    leave_cooperation_battle(room, uid)
    players = room.players.copy()
    leaving = players.pop(uid)
    for other, player in players.items():
        if uid in player.likes:
            players[other] = replace(player, likes=tuple(v for v in player.likes if v != uid))
    master = next(iter(players), 0) if room.master == uid else room.master
    return _publish(replace(room, players=players, master=master), full=True, leaving=leaving, kicked=kicked)


def cooperation_disconnect(session) -> list:
    """断线只释放当前连接占用的排队位置或房间席位。"""
    uid = session.user_id
    if uid in _waiting and _waiting[uid][1].session is session:
        del _waiting[uid]
    room = _room_of(uid)
    if room and room.players[uid].session is session:
        return _leave(room, uid)
    return []


def _match(player: Player, version: int) -> list:
    """按战斗版本优先补入公开房间，其次与最早排队的真实玩家组房。"""
    user = player.session.user_data
    uid = user['uid']
    for room in _rooms.values():
        if (room.battle is None and room.available == _PUBLIC and room.version == version and len(room.players) < _CAPACITY
                and _compatible(user, room.players)):
            return _publish(replace(room, players=room.players | {uid: player}), full=True, entering=(uid,))
    for other, (wanted, peer) in _waiting.items():
        if wanted == version and _compatible(user, {other: peer}):
            room = Room(next(_numbers), version, _PUBLIC, other, {other: peer, uid: player})
            return _publish(room, full=True, entering=(other, uid))
    _waiting[uid] = version, player
    return []


def _join(session, request: dict) -> tuple[int, list]:
    """按房号仅加入公开房间，邀请入房要求已确认且仍有效的同房邀请。"""
    room = _rooms.get(request['room_id'])
    if not room:
        return 6111, []
    if room.battle is not None:
        return 6103, []
    source = request['source']
    if request['battle_vs'] != room.version or source not in (0, 1):
        return 6103, []
    if len(room.players) == _CAPACITY:
        return 6120, []
    uid = session.user_id
    if source == 1:
        now = int(time.time())
        if not any((invite := _invitation(peer, uid, now)) and invite.accepted
                   and _can_invite(sender, session.user_data, invite.data['type'])
                   for sender, peer in room.players.items()):
            return 6125, []
    elif room.available != _PUBLIC:
        return 6111, []
    if not _compatible(session.user_data, room.players):
        return 6125, []
    player = _player(session, request['hero_list'], room if source == 0 else None)
    if not player:
        return 6103, []
    return 0, _publish(replace(room, players=room.players | {uid: player}), full=True, entering=(uid,))


def _invite(room: Room, sender: int, request: dict, online) -> tuple[int, list]:
    """好友邀请绑定发起人当前席位，只向目标的在线连接投递。"""
    uid = request['uid']
    if uid == sender:
        return 6114, []
    if len(room.players) == _CAPACITY:
        return 6120, []
    if request['type'] not in (1, 2, 3) or _room_of(uid) or uid in _waiting:
        return 6125, []
    recipients = [peer for peer in online if peer.user_id == uid and not peer.closed and not peer.writer.is_closing()]
    if not recipients:
        return 6104, []
    target = get_user_manager().read_social_user(uid)
    if not target or not _can_invite(sender, target, request['type']) or not _compatible(target, room.players):
        return 6125, []
    player = room.players[sender]
    user = player.session.user_data
    now = int(time.time())
    if _invitation(player, uid, now):
        return 0, []
    data = {'uid': sender, 'type': request['type'], 'user_base_info': public_profile(user), 'level': user.get('level', 1),
            'dest': _DEMO['dest'], 'battle_type': _DEMO['type'], 'activity_id': 0, 'room_id': room.number,
            'timestamp': now}
    body = encode_message(37103, {'invite': data})
    player.invitations[uid] = Invitation(data)
    return 0, [(peer, 37103, body) for peer in recipients]


def _accept(user: dict, sender: int) -> tuple[int, list]:
    """确认邀请只授予本次房号入场资格，由随后的 37012 选择角色。"""
    room = _room_of(sender)
    if not room:
        return 6111, []
    if len(room.players) == _CAPACITY:
        return 6120, []
    invite = _invitation(room.players[sender], user['uid'], int(time.time()))
    if not invite or not _can_invite(sender, user, invite.data['type']) or not _compatible(user, room.players):
        return 6125, []
    invite.accepted = True
    return 0, []


def _chat(room: Room, user: dict, request: dict) -> tuple[int, list]:
    """按聊天配置限制文本和贴纸，只向同房席位同步消息。"""
    kind, content = request['type'], request['content']
    settings = _settings()
    if kind not in (1, 2) or not content.strip() or len(content) > settings['limit']:
        return 6103, []
    if kind == 2 and (not content.isascii() or not content.isdecimal() or content.startswith('0')
                       or int(content) not in settings['stickers']):
        return 6103, []
    message = {'id': user['uid'], 'user_profile_base': public_profile(user), 'type': kind, 'content': content,
               'timestamp': int(time.time()), 'msg_id': next(_messages),
               'chat_bubble': user.get('profile', {}).get('chat_bubble', 9001)}
    body = encode_message(37033, {'msg': message})
    return 0, [(peer.session, 37033, body) for peer in room.players.values()]


def _change_room(room: Room, uid: int, cmd: int, request: dict) -> tuple[int, list]:
    """校验房主权限, 准备与阵容, 满员后分配同一场原生协作战斗."""
    player = room.players[uid]
    if room.battle is not None:
        return 6103, []
    if cmd in (37014, 37020, 37022, 37028) and uid != room.master:
        return 6112, []
    if cmd == 37014:
        if len(room.players) < _CAPACITY:
            return 6124, []
        if any(not peer.ready for other, peer in room.players.items() if other != uid):
            return 6115, []
        if len({peer.hero for peer in room.players.values()}) != len(room.players):
            return 6121, []
        from .cooperation_battle import start_cooperation_battle
        return start_cooperation_battle(room)
    if cmd in (37020, 37022, 37034):
        target = request['uid']
        if target == uid:
            return 6114, []
        if target not in room.players:
            return 6116, []
        if cmd == 37020:
            return 0, _leave(room, target, kicked=True)
        if cmd == 37034:
            peer = room.players[target]
            if uid in peer.likes:
                return 0, []
            members = room.players | {target: replace(peer, likes=(*peer.likes, uid))}
            return 0, _publish(replace(room, players=members), full=False)
        members = room.players | {target: replace(room.players[target], ready=False)}
        return 0, _publish(replace(room, master=target, players=members), full=False)
    if cmd == 37028:
        if request['available'] not in (1, 2):
            return 6103, []
        return 0, _publish(replace(room, available=request['available']), full=False)
    if cmd == 37016:
        if player.ready and uid != room.master:
            return 6118, []
        selected = _player(player.session, request['hero_list'])
        if not selected:
            return 6103, []
        selected.invitations = player.invitations
        selected.likes = player.likes
    else:
        if uid == room.master:
            return 6113, []
        if player.ready == (cmd == 37024):
            return (6118 if player.ready else 6119), []
        if cmd == 37024 and any(peer.hero == player.hero and other != uid for other, peer in room.players.items()):
            return 6121, []
        selected = replace(player, ready=cmd == 37024)
    return 0, _publish(replace(room, players=room.players | {uid: selected}), full=cmd == 37016)


def cooperation_request(session, cmd: int, request: dict, online) -> tuple[int, list]:
    """校验试玩入口, 所属连接和请求阶段, 投递已编码的房间与开战通知."""
    uid = session.user_id
    if cmd == 37112:
        for sender in set(request['uid_list']):
            room = _room_of(sender)
            if room:
                room.players[sender].invitations.pop(uid, None)
        return 0, []
    if cmd == 37038:
        if uid not in _waiting or _waiting[uid][1].session is not session:
            return 6103, []
        del _waiting[uid]
        return 0, []
    room = _room_of(uid)
    if cmd in (37010, 37012, 37036, 37120):
        if room:
            return 6117, []
        if uid in _waiting:
            return 6122, []
        if cmd == 37120:
            return _accept(session.user_data, request['uid'])
        if cmd == 37012:
            return _join(session, request)
        if any(request[key] != value for key, value in _DEMO.items()):
            return 6123, []
        player = _player(session, request['hero_list'])
        if not player or request.get('available', 1) not in (1, 2):
            return 6103, []
        if cmd == 37036:
            return 0, _match(player, request['battle_vs'])
        room = Room(next(_numbers), request['battle_vs'], request['available'], uid, {uid: player})
        return 0, _publish(room, full=True, entering=(uid,))
    if not room or room.players[uid].session is not session:
        return 6102, []
    if cmd == 37018:
        if request.get('battle_id', 0) != (room.battle.number if room.battle is not None else 0):
            return 6106, []
        return 0, _leave(room, uid)
    if cmd == 37110:
        return _invite(room, uid, request, online)
    if cmd == 37030:
        return _chat(room, session.user_data, request)
    return _change_room(room, uid, cmd, request)
