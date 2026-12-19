"""聊天、玩家和展示房间的本机举报记录。"""

import time

from . import user_storage
from .backhome_data import backhome_state
from .backhome_visits import exhibit_room


REPORT_COMMANDS = {57002, 57004, 57008}
_REASONS = {57002: range(2001, 2006), 57004: range(1001, 1003), 57008: range(3001, 3006)}


def _message_sender(manager: user_storage.UserManager, uid: int, msg_id: int) -> int:
    """按全局消息号定位世界频道或发给举报人的私聊，不接受已撤回的消息。"""
    if msg_id <= 0:
        raise ValueError('举报消息编号无效')
    for path, key, target in ((user_storage.CHAT_FILE, 'room_id', 1),
                              (user_storage.FRIEND_CHAT_FILE, 'receive_uid', uid)):
        for row in manager._load_chat(path):
            if row.get('msg_id') == msg_id and row.get(key) == target:
                return row['uid']
    raise ValueError('举报消息不存在或不可见')


def submit_report(uid: int, command: int, request: dict) -> None:
    """核对举报原因和可见目标，只在本机原子追加记录，不访问截图链接。"""
    if uid <= 0 or request['report_type'] not in _REASONS[command]:
        raise ValueError('举报人或举报原因无效')
    manager = user_storage.get_user_manager()
    with manager._lock:
        target_id = (_message_sender(manager, uid, request['msg_uid']) if command == 57002
                     else request['reported_user_id'])
        if type(target_id) is not int or target_id <= 0 or target_id == uid:
            raise ValueError('举报对象无效')
        if command != 57002:
            target = manager.read_social_user(target_id)
            if not target:
                raise ValueError('举报账号不存在')
            if command == 57008:
                room = exhibit_room(target)
                if (request['architecture_id'] != room['id'] or
                        request['layout_uid'] != backhome_state(target).get('layout_uid', 1)):
                    raise ValueError('目标展示房间已经变更')
        path = user_storage.CHAT_DIR / 'social_reports.json'
        records = manager._load_chat(path)
        records.append({**request, 'command': command, 'reporter_uid': uid, 'reported_user_id': target_id,
                        'timestamp': int(time.time())})
        manager._save_json(path, records)
