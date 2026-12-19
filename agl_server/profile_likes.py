"""本机名片点赞。双方共用一个原子提交的记录，账号资料仅提供旧档初值。"""

import json
import time

from . import user_storage
from .friends import _valid_uid
from .gameplay_protocol import encode_message, read_client_data
from .local_social import visible_player
from .profile_data import profile_data
from .server_clock import business_day


def _valid_int(value, minimum: int, limit: int) -> bool:
    """账号和计数必须是协议范围内的整数，不把布尔值当作数字。"""
    return type(value) is int and minimum <= value < limit


def _validate(row: dict) -> None:
    """拒绝缺字段或格式错误的点赞记录，避免下一次提交覆盖坏档。"""
    if not isinstance(row, dict) or row.keys() != {'day', 'today_send_like', 'likes', 'info_list'}:
        raise ValueError('点赞存档字段无效')
    if not _valid_int(row['day'], 0, 2**63) or not _valid_int(row['likes'], 0, 2**32):
        raise ValueError('点赞计数无效')
    sent = row['today_send_like']
    if not isinstance(sent, list) or not all(_valid_int(uid, 1, 2**63) for uid in sent):
        raise ValueError('已点赞名单无效')
    if not isinstance(row['info_list'], list):
        raise ValueError('点赞历史无效')
    for item in row['info_list']:
        if (not isinstance(item, dict) or item.keys() != {'id', 'time'} or
                not _valid_int(item['id'], 1, 2**63) or not _valid_int(item['time'], 0, 2**32)):
            raise ValueError('点赞记录无效')


def _load() -> dict:
    """文件尚未创建时使用空表，其他读写错误交由调用方处理。"""
    try:
        raw = (user_storage.CHAT_DIR / 'profile_likes.json').read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    book = json.loads(raw)
    if not isinstance(book, dict) or not all(_valid_uid(uid) for uid in book):
        raise ValueError('点赞存档账号无效')
    for row in book.values():
        _validate(row)
    return book


def _record(book: dict, user: dict, day: int) -> dict:
    """接续旧名片的累计数与历史，无日期的旧发送名单不占用新业务日额度。"""
    key = str(user['uid'])
    if key not in book:
        profile = user.get('profile', {})
        row = {'day': day, 'today_send_like': [], 'likes': profile.get('likes', 0),
               'info_list': profile.get('info_list', [])}
        _validate(row)
        book[key] = row
    row = book[key]
    if row['day'] != day:
        row.update(day=day, today_send_like=[])
    return row


def profile_snapshot(user: dict) -> dict:
    """仅在对外展示时合并点赞，编辑名片不会将当天的点赞状态写回账号。"""
    profile = profile_data(user)
    profile['today_send_like'] = []
    try:
        row = _load().get(str(user['uid']))
    except (ValueError, OSError):
        print('[名片] 点赞记录读取失败，暂时显示账号原有数据')
        return profile
    if row:
        profile['likes'], profile['info_list'] = row['likes'], row['info_list']
        if row['day'] == business_day(int(time.time())):
            profile['today_send_like'] = row['today_send_like']
    return profile


def like_profile(user: dict, request: dict) -> tuple[bytes, bytes | None]:
    """先编码回包和通知，再一次提交发送名单与收件记录，失败时不发送通知。"""
    uid = request['uid']
    if uid == user['uid'] or not 0 <= request['source'] <= 7:
        raise ValueError('点赞对象或来源无效')
    manager = user_storage.get_user_manager()
    with manager._lock:
        target = visible_player(user, uid)
        now = int(time.time())
        day = business_day(now)
        book = _load()
        sender = _record(book, user, day)
        sent = sender['today_send_like']
        if uid in sent:
            return encode_message(32119, {'result': 71820}), None
        limit = read_client_data("require('GameSetting').profile_like_limitation.value[1]")
        retain = read_client_data("require('GameSetting').profile_like_record.value[1]")
        receiver = _record(book, target, day)
        if len(sent) >= limit or retain < 1 or receiver['likes'] == 2**32 - 1:
            raise ValueError('点赞已达到上限')
        item = {'id': user['uid'], 'time': now}
        sent.append(uid)
        receiver['likes'] += 1
        receiver['info_list'] = [item, *receiver['info_list'][:retain-1]]
        reply = encode_message(32119, {'result': 0})
        notice = encode_message(32201, {'info': [item]})
        manager._save_json(user_storage.CHAT_DIR / 'profile_likes.json', book)
        return reply, notice
