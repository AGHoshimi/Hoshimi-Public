"""本机好友关系。一次原子替换同时提交双方的好友、申请和黑名单。"""

import json
import time

from . import user_storage

FRIEND_COMMANDS = {19002, 19004, 19006, 19008, 19010, 19014, 19030}
_LISTS = ('friends', 'requests', 'blacklist')


def friend_book() -> dict:
    """关系表使用整数 UID 和微秒时间戳，损坏的文件不能当作空关系覆盖。"""
    try:
        raw = (user_storage.CHAT_DIR / 'friends.json').read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    book = json.loads(raw)
    if not isinstance(book, dict):
        raise ValueError('好友存档格式无效')
    for uid, lists in book.items():
        if not _valid_uid(uid) or not isinstance(lists, dict) or set(lists) != set(_LISTS):
            raise ValueError('好友存档账号无效')
        for key, rows in lists.items():
            if not isinstance(rows, dict) or any(not _valid_uid(k) or type(t) is not int or not 0 <= t < 2**63
                                                 for k, t in rows.items()):
                raise ValueError('好友存档列表无效')
            lists[key] = {int(k): t for k, t in rows.items()}
    return {int(k): v for k, v in book.items()}


def _valid_uid(key: str) -> bool:
    """只接受可以原样写回的正整数账号键。"""
    return key.isascii() and key.isdecimal() and key[0] != '0' and int(key) < 2**63


def friend_lists(book: dict, user: dict) -> dict:
    """首次参与关系变更时接续旧 UID 数组，保留旧档中未知的建立时间为零。"""
    uid = user['uid']
    if uid not in book:
        book[uid] = {key: {v: 0 for v in user.get(key, []) if type(v) is int and 0 < v < 2**63 and v != uid}
                     for key in ('friends', 'blacklist')}
        book[uid]['requests'] = {}
    return book[uid]


def friend_ids(user: dict) -> set[int]:
    """家园各好友筛选共用双向黑名单，旧档缺少关系记录时才读对方账号。"""
    book = friend_book()
    own = friend_lists(book, user)
    visible = set()
    for uid in own['friends'].keys() - own['blacklist'].keys():
        if uid not in book:
            target = user_storage.get_user_manager().read_social_user(uid)
            if not target:
                continue
            friend_lists(book, target)
        if user['uid'] not in book[uid]['blacklist']:
            visible.add(uid)
    return visible


def _entry(target: dict, key: str, stamp: int) -> dict:
    """按好友、申请、黑名单三种协议分别投影允许的字段。"""
    from .local_social import _friend_card
    row = _friend_card(target)
    row['timestamp'] = stamp // 1_000_000
    if key != 'friends':
        del row['online_state']
    if key == 'blacklist':
        del row['level']
    return row


def friend_snapshot(user: dict) -> tuple[dict, dict, dict]:
    """登录简表与刷新详情共用同一批名片，过滤已删除的账号。"""
    book = friend_book()
    lists = friend_lists(book, user)
    brief = {'brief_friend_list': [], 'black_list': [], 'request_list': []}
    full = {'friend_list': [], 'black_list': [], 'request_list': brief['request_list']}
    visible = {}
    for key in _LISTS:
        for uid, stamp in sorted(lists[key].items()):
            target = user_storage.get_user_manager().read_social_user(uid)
            if not target or key != 'blacklist' and (uid in lists['blacklist'] or
                    user['uid'] in friend_lists(book, target)['blacklist']):
                continue
            row = _entry(target, key, stamp)
            if key == 'friends':
                visible[uid] = stamp
                brief['brief_friend_list'].append({'user_id': uid, 'timestamp': row['timestamp']})
                full['friend_list'].append(row)
            elif key == 'blacklist':
                brief['black_list'].append(uid)
                full['black_list'].append(row)
            else:
                full['request_list'].append(row)
    return brief, full, visible


def login_friends(user: dict) -> tuple[dict, dict, list]:
    """登录时隔离独立社交文件的读取故障，关系不可用时不投递私聊。"""
    manager = user_storage.get_user_manager()
    with manager._lock:
        try:
            brief, full, visible = friend_snapshot(user)
        except (ValueError, OSError):
            print('[登录] 好友关系读取失败，跳过好友与私聊推送内容')
            return {}, {}, []
        try:
            return brief, full, pending_chats(user['uid'], visible)
        except (ValueError, OSError):
            print('[登录] 私聊记录读取失败，跳过未读消息')
            return brief, full, []


def friend_chat(user: dict, req: dict) -> tuple[int, dict | None]:
    """在同一把锁内验证好友和双向黑名单，再写入本次关系的私聊。"""
    uid = req['receive_uid']
    manager = user_storage.get_user_manager()
    with manager._lock:
        book = friend_book()
        own = friend_lists(book, user)
        if uid in own['blacklist']:
            return 2402, None
        target = manager.read_social_user(uid)
        if not target or uid == user['uid']:
            return 2400, None
        if user['uid'] in friend_lists(book, target)['blacklist']:
            return 2404, None
        if uid not in own['friends']:
            return 2400, None
        return 0, manager.add_friend_chat_message(
            user['uid'], uid, user.get('nick', 'Player'), user.get('portrait', user.get('icon', 2110841)),
            user.get('icon_frame', 2001), req.get('type', 1), req.get('content', ''), own['friends'][uid])


def pending_chats(uid: int, visible: dict) -> list:
    """仅补发当前好友发给本人的未确认消息，跳过没有投递状态的历史记录。"""
    if not visible:
        return []
    manager = user_storage.get_user_manager()
    with manager._lock:
        history = manager._load_chat(user_storage.FRIEND_CHAT_FILE)
        return [m for m in history if m.get('receive_uid') == uid and 'pending_since' in m
                and visible.get(m.get('uid')) == m['pending_since']]


def acknowledge_chats(uid: int, req: dict) -> None:
    """19036 为单向消息，仅收件人能确认自己的好友频道消息。"""
    ids = set(req.get('msg_id_list', []))
    if req.get('channel') != 2 or not ids:
        return
    manager = user_storage.get_user_manager()
    with manager._lock:
        history = manager._load_chat(user_storage.FRIEND_CHAT_FILE)
        changed = False
        for msg in history:
            if msg.get('receive_uid') == uid and msg.get('msg_id') in ids and 'pending_since' in msg:
                del msg['pending_since']
                changed = True
        if changed:
            manager._save_json(user_storage.FRIEND_CHAT_FILE, history)


def _change(book: dict, user: dict, cmd: int, uid: int, req: dict, stamp: int, notices: list) -> dict:
    """在本次请求私有的关系表上处理单个目标，通知留到提交成功后发送。"""
    me = user['uid']
    own = friend_lists(book, user)
    if uid <= 0 or uid == me:
        return {'result': 2400}
    if cmd == 19004:
        if uid not in own['requests']:
            return {'result': 2409}
        if req['deal'] != 1:
            del own['requests'][uid]
            return {'result': 0}
    target = user_storage.get_user_manager().read_social_user(uid)
    if not target:
        return {'result': 2400}
    other = friend_lists(book, target)
    linked = uid in own['friends'] or me in other['friends']
    if cmd in (19006, 19008):
        if cmd == 19006 and not linked:
            return {'result': 2400}
        result = {'result': 0}
        if cmd == 19008:
            if uid in own['blacklist']:
                return {'result': 2402}
            if len(own['blacklist']) >= 20:
                return {'result': 2410}
            own['blacklist'][uid] = stamp
            result['black'] = _entry(target, 'blacklist', stamp)
        for key in ('friends', 'requests'):
            own[key].pop(uid, None)
            other[key].pop(me, None)
        if linked:
            notices.append((uid, 19023 if cmd == 19006 else 19027, {'friend_id': me}))
        return result
    if cmd == 19010:
        if uid not in own['blacklist']:
            return {'result': 2403}
        del own['blacklist'][uid]
        if not req.get('is_request'):
            return {'result': 0}
    if uid in own['blacklist']:
        return {'result': 2402}
    if me in other['blacklist']:
        return {'result': 2408}
    if linked:
        return {'result': 2401}
    if len(own['friends']) >= 100:
        return {'result': 2405}
    if len(other['friends']) >= 100:
        return {'result': 2407}
    if cmd == 19004:
        del own['requests'][uid]
        other['requests'].pop(me, None)
        own['friends'][uid] = other['friends'][me] = stamp
        notices.append((uid, 19021, {'friend': _entry(user, 'friends', stamp)}))
        return {'result': 0, 'friend': _entry(target, 'friends', stamp)}
    if me in other['requests']:
        return {'result': 2406}
    other['requests'][me] = stamp
    notices.append((uid, 19019, {'request': _entry(user, 'requests', stamp)}))
    return {'result': 0}


def friend_request(user: dict, cmd: int, req: dict, encode) -> tuple[bytes, list]:
    """预编码整批响应和通知，再一次写盘。失败时丢弃整个事务。"""
    manager = user_storage.get_user_manager()
    with manager._lock:
        book = friend_book()
        notices = []
        stamp = time.time_ns() // 1000
        if cmd in (19004, 19014) and req.get('deal') not in (0, 1, 2) or req.get('is_request', 0) not in (0, 1):
            return encode(cmd + 1, {'result': 1}), []
        if cmd == 19014:
            pending = sorted(friend_lists(book, user)['requests'])
            accepted = []
            for uid in pending:
                row = _change(book, user, 19004, uid, req, stamp, notices)
                if row['result']:
                    return encode(19015, row), []
                if 'friend' in row:
                    accepted.append(row['friend'])
            result = {'result': 0, 'friend_list': accepted}
            if not pending:
                return encode(19015, result), []
        else:
            key = {19002: 'request_user_id', 19004: 'request_user_id', 19006: 'friend_id',
                   19008: 'black_user_id', 19010: 'black_user_id'}[cmd]
            result = _change(book, user, cmd, req.get(key, 0), req, stamp, notices)
        body = encode(cmd + 1, result)
        if result['result']:
            return body, []
        pushes = [(uid, code, encode(code, row)) for uid, code, row in notices]
        manager._save_json(user_storage.CHAT_DIR / 'friends.json', book)
        return body, pushes
