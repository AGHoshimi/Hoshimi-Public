"""本机公会的成员关系和公开目录. 会长交接沿用创建批次和公会编号."""

import time

from .friends import friend_book, friend_lists
from .guild_income import _guild_income
from .local_social import local_users, public_profile
from .server_clock import business_day
from .user_storage import get_user_manager


def club_id(state: dict) -> int:
    """公会编号在会长交接后保持不变, 旧档沿用创建者 UID."""
    return state.get('club_id', state['owner_id'])


def _find_club(user: dict, key: int) -> dict | None:
    """只按公开编号查找公会, 成员账号不能充当会长."""
    for row in local_users(user):
        state = row.get('local_guild')
        if isinstance(state, dict) and state.get('owner_id') == row['uid'] and club_id(state) == key:
            return row
    return None


def new_club_id(user: dict, name: str) -> int:
    """避免同名公会及原创建者交接后重新建会时的编号冲突."""
    used = set()
    for row in local_users(user):
        state = row.get('local_guild')
        if isinstance(state, dict) and state.get('owner_id') == row['uid']:
            if state.get('name') == name and row['uid'] != user['uid']:
                return 0
            used.add(club_id(state))
    key = user['uid']
    return key if key not in used else max(used) + 1


def _visible(book: dict, user: dict, other: dict) -> bool:
    """公会发现和申请同时遵守双方的黑名单."""
    return (other['uid'] not in friend_lists(book, user)['blacklist']
            and user['uid'] not in friend_lists(book, other)['blacklist'])


def _linked(state: dict, owner: int, generation: int) -> bool:
    """只接受同一建会批次的有效成员引用."""
    return (isinstance(state, dict) and state.get('owner_id') == owner
            and state.get('generation') == generation and state.get('post') in (2, 3, 4)
            and type(state.get('joined')) is int and state['joined'] > 0)


def _member_post(state: dict, now: int) -> int:
    """本机以新晋保护期为转正期限, 查询离线成员时也按当前时间展示."""
    from .local_guild import _catalog
    post = state.get('post', 1)
    joined = state.get('joined')
    if post == 4 and type(joined) is int and joined > 0 and now - joined >= _catalog()['kick_delay']:
        return 3
    return post


def _leave_guild(user: dict, now: int) -> None:
    """按公会编号和建会批次保留已领补给, 避免退会后重新领取同一批次."""
    state = user['local_guild']
    if state.get('club_welfare_claimed') is True:
        key = f"{club_id(state)}:{state.get('generation', 0)}"
        claims = user.setdefault('guild_welfare_claims', {})
        if not isinstance(claims, dict) or type(state.get('club_welfare_opened')) is not int:
            raise ValueError('公会补给记录无效')
        claims[key] = state['club_welfare_opened']
    user['guild_exit_at'] = now
    del user['local_guild']


def guild_members(user: dict) -> list[dict]:
    """按公会编号和创建批次筛选实际成员, 会长在前, 其余按 UID 排序."""
    from .local_guild import _guild
    guild = _guild(user)
    if not guild:
        return []
    owner = guild['owner_id']
    leader = user if owner == user['uid'] else get_user_manager().read_social_user(owner)
    members = [leader]
    for other in local_users(user, target=leader):
        state = other.get('local_guild')
        if (other['uid'] != owner and _linked(state, owner, guild.get('generation', 0))
                and club_id(state) == club_id(guild)):
            members.append(other)
    return members


def _offline_since(user: dict) -> int:
    """在线连接用零表示, 旧档缺少下线记录时取最近登录时间."""
    from .server import CLIENT_SESSIONS
    if any(peer.user_id == user['uid'] and not peer.closed and not peer.writer.is_closing()
           for peer in CLIENT_SESSIONS.values()):
        return 0
    stamps = (user.get('last_login_at'), user['local_guild'].get('offline_at'))
    return max((n for n in stamps if type(n) is int and 0 < n < 2**32), default=0)


def member_info(user: dict) -> dict:
    """只投影公开名片、当前职务和本人活跃度."""
    guild = user['local_guild']
    income = _guild_income(guild, business_day(int(time.time())))
    return dict(id=user['uid'], user_profile_base=public_profile(user), duty=_member_post(guild, int(time.time())),
                online_info=_offline_since(user), level=user['level'], vitality=income['vitality'], total_vitality=income['total_vitality'])


def _applied(user: dict, guild: dict) -> bool:
    """旧公会解散后, 同一个会长重新建会不能继承申请."""
    requests = user.get('guild_requests', {})
    return ('local_guild' not in user and isinstance(requests, dict)
            and requests.get(str(club_id(guild))) == guild.get('generation', 0))


def _manager_pages(members: list[dict], data: dict) -> list:
    """申请变更同步至会长和仍有审批权限的副会长."""
    return [(row['uid'], 31999, data) for row in members if row['local_guild'].get('post', 1) <= 2]


def application_page(leader: dict) -> tuple:
    """向管理者发送当前批次申请, 过滤已入会或双方屏蔽的账号."""
    guild = leader['local_guild']
    owner = leader if guild['owner_id'] == leader['uid'] else get_user_manager().read_social_user(guild['owner_id'])
    book = friend_book()
    rows = [dict(id=row['uid'], base_info=public_profile(row), level=row['level'], online_info=0)
            for row in local_users(leader) if _applied(row, guild) and _visible(book, owner, row) and _visible(book, leader, row)]
    return 31979, dict(join_list=rows)


def guild_directory(user: dict, command: int, request: dict) -> dict:
    """查询本机可见公会, 按时间增量合并招募公告, 不返回账号私有字段."""
    from .local_guild import _catalog, _guild, _info
    book = friend_book()
    rows = []
    rules = _catalog()
    now = int(time.time())
    since = max(request.get('timestamp', 0), now - rules['lifetime'])
    candidates = local_users(user)
    counts = {}
    for row in candidates:
        state = row.get('local_guild')
        if isinstance(state, dict):
            owner, batch = state.get('owner_id'), state.get('generation', 0)
            if type(owner) is int and type(batch) is int and owner != row['uid'] and _linked(state, owner, batch):
                key = club_id(state)
                if type(key) is int:
                    counts[owner, batch, key] = counts.get((owner, batch, key), 0) + 1
    if command == 27402:
        for sender in candidates:
            state = sender.get('local_guild')
            if not isinstance(state, dict) or not state.get('recruitment') or not _visible(book, user, sender):
                continue
            guild = _guild(sender)
            if not guild:
                continue
            owner = guild['owner_id']
            count = 1 + counts.get((owner, guild.get('generation', 0), club_id(guild)), 0)
            leader = sender if owner == sender['uid'] else get_user_manager().read_social_user(owner)
            if not _visible(book, user, leader):
                continue
            info = _info(leader, leader['local_guild'], count)
            for row in guild['recruitment']:
                if since < row['time'] <= now:
                    rows.append(dict(sender_uid=sender['uid'], user_profile_base=public_profile(sender),
                                     club_base_info=info, recommend=row['text'], send_timestamp=row['time']))
        rows.sort(key=lambda row: (row['send_timestamp'], row['sender_uid']))
        return dict(result=0, msg_list=rows[-rules['limit']:])
    for owner in candidates:
        state = owner.get('local_guild')
        if not isinstance(state, dict) or state.get('owner_id') != owner['uid'] or not _visible(book, user, owner):
            continue
        guild = _guild(owner)
        if not guild:
            continue
        if command == 31006 and (guild['review'] == 3 or user['level'] < guild['min_level']
                                 or user.get('local_guild', {}).get('owner_id') == owner['uid']):
            continue
        if command == 31028 and club_id(guild) != request['id']:
            continue
        count = 1 + counts.get((owner['uid'], guild.get('generation', 0), club_id(guild)), 0)
        info = _info(owner, guild, count)
        if command == 31028:
            return dict(result=0, club_base_info=info)
        if info['member_count'] < info['member_count_limit']:
            rows.append(dict(club_info=info, is_requested=int(_applied(user, guild))))
    if command == 31028:
        return dict(result=6021)
    return dict(result=0, recommend_club_list=rows)


def _admission_error(user: dict, owner: dict) -> int:
    """提交申请和批准时均按当前入会设置及容量重新校验."""
    from .local_guild import _catalog, _info
    guild = owner['local_guild']
    if user.get('guild_exit_at', 0) + 86400 > int(time.time()):
        return 6041
    if guild['review'] == 3 or not _visible(friend_book(), user, owner):
        return 6030
    if user['level'] < max(_catalog()['unlock'], guild['min_level']):
        return 6033
    info = _info(owner, guild)
    return 6034 if info['member_count'] >= info['member_count_limit'] else 0


def _clear_election(members: list[dict]) -> list:
    """取消或结束投票时同时清除成员候选标记和倒计时."""
    pages = []
    for member in members:
        state = member['local_guild']
        state.pop('candidate', None)
        if state.pop('impeach_timestamp', 0):
            pages.append((member['uid'], 31981, dict(nothing=0)))
    return pages


def _election(user: dict, cmd: int) -> tuple:
    """发起弹劾, 会长驳回或申请继任. 客户端按发起时间加 48 小时显示截止时间."""
    members = guild_members(user)
    if not members:
        return 6001, None, []
    leader = members[0]
    active = leader['local_guild'].get('impeach_timestamp', 0)
    if cmd == 31030:
        if user['uid'] != leader['uid']:
            return 6012, None, []
        if not active:
            return 2, None, []
        return 0, members, _clear_election(members)
    if user['uid'] == leader['uid']:
        return 6023, None, []
    if cmd == 31034:
        state = user['local_guild']
        if not active or state.get('candidate'):
            return 2, None, []
        state['candidate'] = True
        return 0, user, []
    now = int(time.time())
    last = _offline_since(leader)
    if active or not last or now - last <= 10 * 86400:
        return 2, None, []
    for member in members:
        member['local_guild']['impeach_timestamp'] = now
    return 0, members, [(m['uid'], 31983, dict(time_stamp=now)) for m in members]


def settle_election(user: dict) -> list:
    """到期优先选出主动申请的在会成员, 同等条件依次按职务、入会时间及 UID 选择."""
    state = user.get('local_guild')
    started = state.get('impeach_timestamp') if isinstance(state, dict) else None
    if type(started) is not int or started <= 0 or int(time.time()) < started + 172800:
        return []
    members = guild_members(user)
    if not members or members[0]['local_guild'].get('impeach_timestamp') != started:
        return []
    if len(members) == 1:
        pages = _clear_election(members)
    else:
        now = int(time.time())

        def priority(member):
            guild = member['local_guild']
            return not guild.get('candidate'), _member_post(guild, now), guild['joined'], member['uid']

        successor = min(members[1:], key=priority)
        _, _, pages = transfer_captain(members, successor['uid'])
    from .gameplay_protocol import encode_message
    frames = [(uid, cmd, encode_message(cmd, data)) for uid, cmd, data in pages]
    get_user_manager().save_guild_accounts(members)
    return frames


def transfer_captain(members: list[dict], uid: int) -> tuple:
    """只转移公会公共设置和账本, 个人活跃、战果、邮件、助战及领奖标记归原成员."""
    from .guild_income import _income_ledger
    leader = members[0]
    successor = next(row for row in members if row['uid'] == uid)
    old = leader['local_guild']
    new = successor['local_guild']
    key = club_id(old)
    now = int(time.time())
    if 'boss' in old:
        from .guild_boss import _apply_boss_settings, _boss_state
        cycle = max(old['boss']['cycle'], new.get('boss', {}).get('cycle', 0))
        shared = _boss_state(old, cycle, now)
        personal = _boss_state(new, cycle, now)
        _apply_boss_settings(personal, shared)
        new['boss'] = personal
    for state in (old, new):
        ledger, _ = _income_ledger(state, business_day(now))
        state.update(ledger)
    for field in ('name', 'notice', 'review', 'min_level', 'icon', 'rename_free',
                  'kick_day', 'kick_count', 'club_exp', 'weekly_gain_exp', 'weekly_gain_coin',
                  'club_welfare_week', 'club_welfare_purchase_count', 'club_welfare_crystal'):
        if field in old:
            new[field] = old.pop(field)
        else:
            new.pop(field, None)
    old.update(post=3, joined=now, club_exp=0, weekly_gain_exp=0, weekly_gain_coin=0)
    new.pop('joined', None)
    new.pop('post', None)
    pages = _clear_election(members)
    for member in members:
        state = member['local_guild']
        state.update(owner_id=uid, club_id=key, generation=old.get('generation', 0))
        pages.append((member['uid'], 31997, dict(id=uid, nick=successor.get('nick', ''))))
    pages.append((uid, *application_page(successor)))
    pages.append((leader['uid'], 31979, dict(join_list=[])))
    return 0, members, pages


def membership_change(user: dict, cmd: int, request: dict) -> tuple:
    """提交入会申请、审批或调整成员职务, 写盘与推送交由分发层处理."""
    from .local_guild import _catalog, _expedition_block, _guild, _welfare_state, local_guild_pushes
    from .gameplay_data import task_data
    if cmd in (31020, 31030, 31034):
        return _election(user, cmd)
    uid = request.get('id', 0)
    guild = _guild(user)
    if not uid:
        return 6029 if cmd == 31010 else 5, None, []
    if cmd == 31010:
        if 'local_guild' in user:
            return 6000, None, []
        leader = _find_club(user, uid)
        guild = _guild(leader) if leader else None
        if not guild:
            return 6021, None, []
        if error := _admission_error(user, leader):
            return error, None, []
        if guild['review'] == 2:
            if _applied(user, guild):
                return 6017, None, []
            if not isinstance(user.get('guild_requests', {}), dict):
                return 1, None, []
            user.setdefault('guild_requests', {})[str(uid)] = guild.get('generation', 0)
            entry = dict(id=user['uid'], base_info=public_profile(user), level=user['level'], online_info=0)
            book = friend_book()
            managers = [row for row in guild_members(leader) if _visible(book, user, row)]
            return 6040, user, _manager_pages(managers, dict(id=user['uid'], type=1, member=entry))
        target = user
    else:
        if not guild:
            return 6001, None, []
        deputy = guild.get('post') == 2
        if guild['owner_id'] != user['uid'] and (cmd == 31016 or not deputy):
            return (6012 if cmd == 31016 else 6007), None, []
        members = guild_members(user)
        leader = members[0]
        guild = leader['local_guild']
        target = get_user_manager().read_social_user(uid)
        if cmd == 31032:
            if request['type'] not in (1, 2):
                return 5, None, []
            if not target or not _applied(target, guild) or not _visible(friend_book(), user, target):
                return 6032, None, []
            if request['type'] == 2:
                del target['guild_requests'][str(club_id(guild))]
                return 0, target, _manager_pages(members, dict(id=uid, type=2))
            if error := _admission_error(target, leader):
                return error, None, []
        else:
            if uid == leader['uid']:
                return 6023, None, []
            if not target or not any(row['uid'] == uid for row in members):
                return 6008, None, []
            state = target['local_guild']
            if cmd == 31014:
                if deputy and state['post'] <= 2:
                    return 6007, None, []
                if int(time.time()) - state['joined'] < _catalog()['kick_delay']:
                    return 6050, None, []
                now = int(time.time())
                if blocked := _expedition_block(now, kick=True):
                    return blocked, None, []
                day = business_day(now)
                count = guild.get('kick_count', 0) if guild.get('kick_day') == day else 0
                if count >= _catalog()['kick_limit']:
                    return 6049, None, []
                guild.update(kick_day=day, kick_count=count + 1)
                _leave_guild(target, now)
                pages = [(uid, 31977, dict(time_stamp=now)), (uid, 28001, task_data(target))]
                code = 31989
            else:
                current = _member_post(state, int(time.time()))
                if current == 4:
                    return 5, None, []
                post = request['post']
                if post == 1:
                    return transfer_captain(members, uid)
                if post not in (2, 3) or current == post:
                    return 5, None, []
                state['post'] = post
                page = application_page(target) if post == 2 else (31979, dict(join_list=[]))
                pages = [(uid, *page)]
                code = 31995 if post == 2 else 31993
            changed = [leader, target] if cmd == 31014 else target
            return 0, changed, [(row['uid'], code, dict(id=uid)) for row in members] + pages
    members = guild_members(leader)
    now = int(time.time())
    target.pop('guild_requests', None)
    target['local_guild'] = dict(owner_id=leader['uid'], club_id=club_id(guild), generation=guild.get('generation', 0),
                                 post=4, joined=now)
    if _welfare_state(guild, business_day(now)) in (1, 2):
        key = f"{club_id(guild)}:{guild.get('generation', 0)}"
        claims = target.get('guild_welfare_claims', {})
        if not isinstance(claims, dict):
            raise ValueError('公会补给记录无效')
        opened = guild['club_welfare_opened']
        target['local_guild'].update(club_welfare_opened=opened, club_welfare_claimed=claims.get(key) == opened)
    if guild.get('impeach_timestamp'):
        target['local_guild']['impeach_timestamp'] = guild['impeach_timestamp']
    pages = [(target['uid'], code, data) for code, data in local_guild_pushes(target)]
    pages.append((target['uid'], 28001, task_data(target)))
    if cmd == 31032:
        pages.extend(_manager_pages(members, dict(id=uid, type=2)))
    pages.extend((row['uid'], 31985, dict(member=member_info(target))) for row in members)
    return 0, target, pages
