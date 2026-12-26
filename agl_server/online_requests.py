"""本地联机入口状态与已保存的协作结算."""

import time

from . import blood_card, user_storage
from .activity_data import build_available_activities

ONLINE_SERVICE_COMMANDS = {34010, 54110, 57006, 68072, 68074, 77100, 77102, 77104, 77106, 77108, 77110,
                           77112, 77210, 77212, 78010, 78012, 78016}


def _battle_request(user: dict, command: int, request: dict) -> dict:
    """只读取本人参与的结算, 按战斗和目标去重本地举报."""
    result = user.get('cooperation_result')
    if (not isinstance(result, dict) or not request['battle_id'] or result.get('battle_id') != request['battle_id']
            or not isinstance(result.get('player_list'), list)):
        return dict(result=6106)
    members = {row['player_id'] for row in result['player_list'] if isinstance(row, dict)
               and type(row.get('player_id')) is int and row['player_id'] > 0}
    uid = user['uid']
    if uid not in members or len(members) != len(result['player_list']):
        return dict(result=6106)
    if command == 54110:
        return dict(result=0, battle_result=result)
    target = request['user_id']
    if target == uid:
        return dict(result=6114)
    if target not in members:
        return dict(result=6116)
    manager = user_storage.get_user_manager()
    with manager._lock:
        path = user_storage.CHAT_DIR / 'social_reports.json'
        records = manager._load_chat(path)
        identity = dict(command=command, reporter_uid=uid, reported_user_id=target, battle_id=request['battle_id'])
        if not any(all(row.get(key) == value for key, value in identity.items()) for row in records):
            records.append(dict(identity, timestamp=int(time.time())))
            manager._save_json(path, records)
    return dict(result=0)


def online_service_request(session, command: int, request: dict, index: int) -> dict | None:
    """处理单向同步, 本地结算和实际匹配状态. 未开放的服务不生成订单或匹配房."""
    if command in (77108, 77110, 77112, 78012) or command == 77106 and index == 0:
        return None
    if command == 34010:
        return dict(result=10 if request['id'] and request['number'] else 5)
    if command == 78010:
        return dict(result=6123, timestamp=int(time.time()))
    if command in (54110, 57006):
        return _battle_request(session.user_data, command, request)
    if command == 68072:
        if request['activity_id'] != blood_card._ACTIVITY or not blood_card._open(build_available_activities()):
            return dict(result=12000)
        rules = blood_card._catalog()
        _, current = blood_card._restore(session.user_data, rules, blood_card._owned(session.user_data, rules))
        if current != request['group_index'] or current > blood_card._VISIBLE:
            return dict(result=5)
        if session.blood_duel:
            return dict(result=2)
    if command in (68074, 77102, 77212):
        return dict(result=6103)
    if command in (77104, 77106):
        return dict(result=6102)
    if command == 78016:
        return dict(result=6106)
    return dict(result=6123)
