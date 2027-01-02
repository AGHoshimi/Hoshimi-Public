"""协作邀请偏好与本机好友候选。"""

from .friends import friend_book, friend_lists
from .local_social import public_profile
from .user_storage import get_user_manager
from . import user_storage

_TYPES = (1, 2, 3)
_RESTRICTIONS = 'cooperation_invite_restrictions'


def cooperation_history(user: dict) -> list:
    """共享记录优先于旧账号字段, 供近期玩家和邀请候选共同读取."""
    manager = get_user_manager()
    records = manager._load_json(user_storage.CHAT_DIR / 'cooperation.json', {})
    return records.get(str(user['uid']), user.get('cooperation_recent', []))


def record_cooperation_players(users: list[dict]) -> None:
    """同房成员关系在一个文件内原子保存, 每人保留最近五十位玩家."""
    import time

    if len(users) < 2:
        return
    manager = get_user_manager()
    with manager._lock:
        records = manager._load_json(user_storage.CHAT_DIR / 'cooperation.json', {})
        now = int(time.time())
        for user in users:
            peers = [dict(uid=peer['uid'], timestamp=now) for peer in users if peer['uid'] != user['uid']]
            seen = {entry['uid'] for entry in peers}
            previous = records.get(str(user['uid']), user.get('cooperation_recent', []))
            records[str(user['uid'])] = (peers + [entry for entry in previous if entry['uid'] not in seen])[:50]
        manager._save_json(user_storage.CHAT_DIR / 'cooperation.json', records)


def can_receive_invitation(sender: dict, recipient: dict, kind: int) -> bool:
    """按好友, 当前社团或近期同房关系验证来源与双向屏蔽."""
    if kind not in _TYPES or kind in invite_restrictions(recipient):
        return False
    book = friend_book()
    own, target = friend_lists(book, sender), friend_lists(book, recipient)
    uid, peer = sender['uid'], recipient['uid']
    if peer == uid or peer in own['blacklist'] or uid in target['blacklist']:
        return False
    if kind == 1:
        return peer in own['friends']
    if kind == 2:
        from .local_guild import _guild
        from .guild_members import club_id
        first, second = _guild(sender), _guild(recipient)
        return bool(first and second and club_id(first) == club_id(second)
                    and first.get('generation', 0) == second.get('generation', 0))
    return any(entry['uid'] == peer for entry in cooperation_history(sender))


def invite_restrictions(user: dict) -> list[int]:
    """登录和修改共用一份独立列表，忽略旧档中的非法或重复类型。"""
    saved = user.get(_RESTRICTIONS)
    if not isinstance(saved, list):
        return []
    return list(dict.fromkeys(kind for kind in saved if type(kind) is int and kind in _TYPES))


def update_invite_restrictions(user: dict, kind: int, op: int) -> bool:
    """操作 1 限制指定来源，操作 2 解除限制，重复请求不写盘。"""
    if kind not in _TYPES or op not in (1, 2):
        raise ValueError('协作邀请设置无效')
    restrictions = invite_restrictions(user)
    if (kind in restrictions) == (op == 1):
        return False
    if op == 1:
        restrictions.append(kind)
    else:
        restrictions.remove(kind)
    user[_RESTRICTIONS] = restrictions
    return True


def _invite_friends(user: dict, online: set[int]) -> list[dict]:
    """按 UID 展示可见好友，在线时间戳为零，离线沿用最后登录记录。"""
    manager = get_user_manager()
    rows = []
    with manager._lock:
        book = friend_book()
        own = friend_lists(book, user)
        for uid in sorted(own['friends'].keys() - own['blacklist'].keys() - {user['uid']}):
            target = manager.read_social_user(uid)
            if not target or user['uid'] in friend_lists(book, target)['blacklist']:
                continue
            stamp = 0
            if uid not in online:
                stamp = target.get('last_login_at', target.get('created_at'))
                if type(stamp) is not int or not 0 < stamp < 2**32:
                    continue
            rows.append({'uid': uid, 'user_base_info': public_profile(target),
                         'level': target.get('level', 1), 'timestamp': stamp})
    return rows


def recent_cooperation_players(user: dict) -> dict:
    """按本地协作记录顺序返回可见玩家的公开名片, 保留原协作时间, 不创建账号."""
    history = cooperation_history(user)
    if not isinstance(history, list):
        raise ValueError('近期协作记录无效')
    players = []
    if not history:
        return {'result': 0, 'player_list': players}
    manager = get_user_manager()
    with manager._lock:
        book = friend_book()
        blocked = friend_lists(book, user)['blacklist']
        for entry in history:
            if not isinstance(entry, dict):
                raise ValueError('近期协作记录无效')
            uid, stamp = entry.get('uid'), entry.get('timestamp')
            if (type(uid) is not int or not 0 < uid < 2**63
                    or type(stamp) is not int or not 0 < stamp < 2**32):
                raise ValueError('近期协作记录无效')
            if uid == user['uid'] or uid in blocked:
                continue
            target = manager.read_social_user(uid)
            if not target or user['uid'] in friend_lists(book, target)['blacklist']:
                continue
            profile = public_profile(target)
            level = target.get('level', 1)
            if (not isinstance(profile['nick'], str) or type(level) is not int or not 0 < level < 2**32
                    or any(type(profile[key]) is not int or not 0 <= profile[key] < 2**32
                           for key in ('icon', 'icon_frame'))):
                raise ValueError('近期协作玩家名片无效')
            players.append(dict(uid=uid, timestamp=stamp, level=level, user_base_info=profile))
    return {'result': 0, 'player_list': players}


def invite_candidates(user: dict, kinds: list[int], online: set[int]) -> dict:
    """按请求顺序返回好友, 已有社团与近期玩家的可见候选."""
    if not kinds or any(kind not in _TYPES for kind in kinds):
        raise ValueError('协作邀请来源无效')
    groups = []
    for kind in dict.fromkeys(kinds):
        if kind == 1:
            players = _invite_friends(user, online)
        elif kind == 3:
            players = recent_cooperation_players(user)['player_list']
        else:
            from .guild_members import guild_members
            players = [dict(uid=peer['uid'], user_base_info=public_profile(peer),
                            level=peer.get('level', 1), timestamp=peer.get('last_login_at', peer.get('created_at', 1)))
                       for peer in guild_members(user) if peer['uid'] != user['uid']
                       and can_receive_invitation(user, peer, kind)]
        players = [dict(row, timestamp=0 if row['uid'] in online else row['timestamp']) for row in players]
        groups.append({'type': kind, 'player_list': players})
    return {'result': 0, 'invite_list': groups}
