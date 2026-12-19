"""本机账号的公开资料查询，不向社交协议泄露认证字段。"""

from .friends import friend_book, friend_lists
from .user_storage import get_user_manager


def _local_account_ids() -> set[int]:
    """将旧索引里的十进制文本 UID 与整数 UID 统一后去重，避免混合类型排序。"""
    ids = set()
    for raw in get_user_manager().get_meta().get('accounts', {}).values():
        if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
            raw = int(raw)
        if type(raw) is not int or not 0 < raw < 2**63:
            raise ValueError('好友账号 UID 格式无效')
        ids.add(raw)
    return ids


def local_users(user: dict, *, target: dict | None = None) -> list[dict]:
    """按索引读取独立副本，复用请求账号和已读取的房主，保留双向来访。"""
    manager = get_user_manager()
    result = []
    for uid in sorted(_local_account_ids()):
        if uid == user['uid']:
            row = user
        elif target is not None and uid == target['uid']:
            row = target
        else:
            row = manager.read_social_user(uid)
        if row:
            result.append(row)
    return result


def local_user(user: dict, uid: int) -> dict:
    """精确查询本机玩家，查看他人资料时不触发存档修复或周期刷新。"""
    target = user if uid == user['uid'] else get_user_manager().read_social_user(uid)
    if target is None:
        raise ValueError('目标玩家不存在')
    return target


def visible_player(user: dict, uid: int) -> dict:
    """公开资料与点赞均使用只读副本，双方的黑名单都生效。"""
    target = get_user_manager().read_social_user(uid)
    if not target:
        raise ValueError('目标玩家不存在')
    book = friend_book()
    if uid in friend_lists(book, user)['blacklist'] or user['uid'] in friend_lists(book, target)['blacklist']:
        raise ValueError('无法查看该玩家')
    return target


def public_profile(user: dict) -> dict:
    """生成客户端允许展示的昵称、头像和头像框。"""
    return {'nick': user.get('nick', ''), 'icon': user.get('portrait', 2110841),
            'icon_frame': user.get('icon_frame', 2001)}


def public_user(user: dict) -> dict:
    """生成房间与编舞列表使用的公开名片。"""
    return {'user_id': user['uid'], 'profile_base': public_profile(user), 'level': user.get('level', 1),
            'sign': user.get('profile', {}).get('sign', ''),
            'info_background': user.get('profile', {}).get('information_background_id', 7001)}


def user_briefs(user: dict, ids: list[int]) -> dict:
    """按请求顺序返回去重后的公开名片，未知账号不占位。"""
    manager = get_user_manager()
    rows = []
    for uid in dict.fromkeys(ids):
        if uid <= 0:
            continue
        target = user if uid == user['uid'] else manager.read_social_user(uid)
        if target:
            rows.append({'user_id': target['uid'], 'base_info': public_profile(target),
                         'level': target.get('level', 1)})
    return {'result': 0, 'user_brief_list': rows}


def _friend_card(target: dict) -> dict:
    """搜索和推荐共用同一套好友名片字段。"""
    return {'user_id': target['uid'], 'base_info': public_profile(target), 'online_state': 0,
            'sign': target.get('profile', {}).get('sign', ''), 'level': target.get('level', 1),
            'info_background': target.get('profile', {}).get('information_background_id', 7001)}


def search_friend(user: dict, uid: int) -> dict:
    """按 UID 查询可添加的本机玩家，双方的黑名单均生效。"""
    book = friend_book()
    own = friend_lists(book, user)
    if uid <= 0 or uid == user['uid'] or uid in own['friends'] or uid in own['blacklist']:
        raise ValueError('无法添加该玩家')
    target = get_user_manager().read_social_user(uid)
    if not target or user['uid'] in friend_lists(book, target)['blacklist']:
        raise ValueError('无法添加该玩家')
    return {'result': 0, 'user_info': _friend_card(target)}


def recommend_friends(user: dict, request: dict) -> dict:
    """按UID稳定分页推荐真实本机玩家，过滤本人、好友和黑名单。"""
    if request['cmd'] not in (1, 2):
        raise ValueError('好友推荐操作无效')
    book = friend_book()
    own = friend_lists(book, user)
    excluded = {user['uid']} | own['friends'].keys() | own['blacklist'].keys()
    manager = get_user_manager()
    candidates = []
    for uid in sorted(_local_account_ids() - excluded):
        target = manager.read_social_user(uid)
        if target and user['uid'] not in friend_lists(book, target)['blacklist']:
            candidates.append(target)
    start = user.get('friend_recommend_page', 0) if request['cmd'] == 2 else 0
    start = start % len(candidates) if candidates else 0
    selected = (candidates + candidates)[start:start + min(10, len(candidates))] if candidates else []
    if request['cmd'] == 2:
        user['friend_recommend_page'] = (start + 10) % len(candidates) if candidates else 0
    return {'result': 0, 'recommend_list': [_friend_card(u) for u in selected]}
