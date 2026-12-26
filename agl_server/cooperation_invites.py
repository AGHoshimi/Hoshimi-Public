"""协作邀请偏好与本机好友候选。"""

from .friends import friend_book, friend_lists
from .local_social import public_profile
from .user_storage import get_user_manager

_TYPES = (1, 2, 3)
_RESTRICTIONS = 'cooperation_invite_restrictions'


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
    history = user.get('cooperation_recent', [])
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
    """按请求顺序返回各来源，工会关闭且无协作记录时对应分组为空。"""
    if not kinds or any(kind not in _TYPES for kind in kinds):
        raise ValueError('协作邀请来源无效')
    groups = [{'type': kind, 'player_list': _invite_friends(user, online) if kind == 1 else []}
              for kind in dict.fromkeys(kinds)]
    return {'result': 0, 'invite_list': groups}
