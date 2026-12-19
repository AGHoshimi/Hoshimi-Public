"""个人提醒设置、限时装饰到期通知与未领取提示。"""

from .account_defaults import initial_config

# 确认指令对应推送、库存、当前选择和默认配置项。标签允许多选。
OVERDUE_COMMANDS = {
    32040: (32007, 'icon_frame_list', 'icon_frame', 'frame'),
    32060: (32063, 'icon_list', 'icon', 'portrait'),
    32064: (32067, 'chat_bubble_list', 'chat_bubble', 'bubble'),
    32112: (32107, 'poster_background_list', 'poster_background_id', 'scenes'),
    32206: (32203, 'information_background_list', 'information_background_id', 'card'),
    32208: (32205, 'tag_info_list', 'used_tag_list', None),
}


def _deadline(value) -> int:
    """将旧档空期限和十进制时间转成协议可表示的秒数。"""
    if value is None or value == '':
        return 0
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**32:
        raise ValueError('装饰期限无效')
    return value


def _expire(user: dict, field: str, selected: str, default: str | None, now: int) -> list:
    """在登录副本上分离过期记录，续期、重复拥有和永久解锁均优先于旧期限。"""
    profile = user.get('profile', {})
    pending = user.get('overdue_decorations', {}).get(field, [])
    rows = profile.get(field, [])
    trials = user.get('scene_trials', {}) if default == 'scenes' else {}
    if not pending and not trials and not rows:
        return []

    expired = {r['id']: _deadline(r['time_valid']) for r in pending}
    active = set(user.get('unlocked_decorations', {}).get(field, []))
    if default == 'frame':
        active.update(user.get('unlocked_frames', []))
    kept = []
    for row in rows:
        item, end = row['id'], _deadline(row.get('lasted_time'))
        row['lasted_time'] = end
        if 0 < end <= now:
            expired[item] = max(expired.get(item, 0), end)
        else:
            active.add(item)
            kept.append(row)
    if len(kept) != len(rows):
        profile[field] = kept
    for key, raw in list(trials.items()):
        end = _deadline(raw)
        trials[key] = end
        item = int(key)
        if 0 < end <= now:
            expired[item] = max(expired.get(item, 0), end)
            del trials[key]
        elif end > now:
            active.add(item)
    for item in active:
        expired.pop(item, None)
    if not expired:
        return []

    if default is None:
        if selected in profile:
            profile[selected] = [i for i in profile[selected] if i not in expired]
    else:
        root = {'icon': 'portrait', 'icon_frame': 'icon_frame'}.get(selected)
        current = user.get(root, profile.get(selected))
        if current in expired:
            fallback = initial_config()[default]
            if default == 'scenes':
                fallback = fallback[0]
            profile[selected] = fallback
            if root:
                user[root] = fallback
            if field in profile and fallback not in active:
                profile[field].append({'id': fallback, 'lasted_time': 0})
    return [{'id': i, 'num': 1, 'time_valid': expired[i]} for i in sorted(expired)]


def profile_notices(user: dict, now: int) -> list:
    """登录时在名片初始化后推送尚未确认的通知，和当前选择一起保存。"""
    pushes = []
    if 'reminder_settings' in user:
        pushes.append((21001, {'setting': user['reminder_settings']}))
    if user.get('unclaimed_rewards'):
        pushes.append((12023, {'reward': user['unclaimed_rewards']}))
    if user.get('expired_materials'):
        pushes.append((17007, {'invalid_item_list': user['expired_materials']}))
    pending = {}
    for push, field, selected, default in OVERDUE_COMMANDS.values():
        rows = _expire(user, field, selected, default, now)
        if rows:
            pending[field] = rows
            pushes.append((push, {'tags_list' if field == 'tag_info_list' else field: rows}))
    if pending:
        user['overdue_decorations'] = pending
    else:
        user.pop('overdue_decorations', None)
    return pushes


def update_profile_notice(user: dict, cmd: int, request: dict) -> bool:
    """只替换本次修改的字段，确认通知不再删除库存或发放奖励。"""
    if cmd == 21012:
        settings = request.get('setting', {})
        for key in ('sign_in_propel_switch', 'month_card_propel_switch'):
            if settings.get(key) not in (0, 1):
                raise ValueError('提醒设置无效')
        if user.get('reminder_settings') == settings:
            return False
        user['reminder_settings'] = settings
    elif cmd == 17018:
        return user.pop('expired_materials', None) is not None
    elif cmd == 12024:
        previous = user.get('unclaimed_rewards', [])
        remaining = [row for row in previous if row['id'] != request['id']]
        if len(previous) == len(remaining):
            raise ValueError('未领取提示不存在')
        user['unclaimed_rewards'] = remaining
    else:
        field = OVERDUE_COMMANDS[cmd][1]
        pending = user.get('overdue_decorations', {}).copy()
        if not pending.pop(field, None):
            return False
        if pending:
            user['overdue_decorations'] = pending
        else:
            del user['overdue_decorations']
    return True
