"""本机公会信息、助战、福利和聊天."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import drop_config, inventory_pushes, roll_drops, spend_items
from .gameplay_protocol import read_client_data
from .guild_income import _guild_income
from .guild_members import (_leave_guild, _member_post, _visible, application_page, club_id, guild_directory,
                            guild_members, member_info, new_club_id)
from .friends import friend_book
from .guild_mail import _deliver_guild_welfare
from .item_catalog import give_items
from .local_social import public_profile
from .server_clock import business_day


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取公会规则, 助战角色目录和槽位限制, 补给掉落库及周限."""
    return read_client_data("""(function()
        local cfg=require('GameSetting')
        local system=require('SystemCfg')[require('ViewConst').SYSTEM_ID.GUILD]
        local activity=require('ActivityConst')
        local box=require('ItemCfg')[cfg.club_welfare.value[1]]
        return {icons=require('ClubHeadIconCfg').all,heroes=require('HeroCfg').all,
            kick_delay=cfg.club_newbee_kick_time.value[1],kick_limit=cfg.club_kick_times_max.value[1],
            assist_limit=cfg.club_boss_assist_max_num.value[1],
            unlock=system.open_condition[1][2],minimum=cfg.club_default_level_limit.value[1],
            maximum=cfg.user_level_max.value[1],create=cfg.club_founded_cost.value[1],
            rename=cfg.club_rename_cost.value[1],name=cfg.club_name_max.value[1],
            notice=cfg.club_announcement_max.value[1],share=cfg.club_share_max.value[1],
            recruiters=cfg.club_share_member_list.value,
            cooldown=cfg.club_share_colddown.value[1],lifetime=cfg.club_share_msg_life_time.value[1],
            limit=cfg.club_share_msg_max_number.value[1],recruit=cfg.club_recruit_unlock_level.value[1],
            cost=cfg.club_welfare_cost.value[1],days=cfg.club_welfare_lasting_days.value[1],
            drop=box and box.sub_type==507 and box.use==2 and box.param[1] or 0,
            special=cfg.club_special_welfare.value[1],price=cfg.club_special_welfare_cost.value[1],
            weekly=cfg.club_special_reward_buy_limit_weekly.value[1],
            battles={activity.GUILD_ACTIVITY_START,activity.GUILD_ACTIVITY_SP_2_4_START,activity.GUILD_ACTIVITY_SP_2_8_START}}
    end)()""")


def _text(value: str, field: str) -> bool:
    """按中文客户端 StringTools 的名称字符集和单宽双宽规则核对文字."""
    limit = _catalog()[field]
    if not isinstance(value, str) or len(value) > limit or not value and field != 'notice':
        return False
    width = 0
    for char in value:
        code = ord(char)
        if char.isascii() and char.isalnum():
            width += 1
        elif (0x4E00 <= code <= 0x9FA5 or 0x3041 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF
              or 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11CF or 0x3130 <= code <= 0x318F):
            width += 2
        elif field == 'notice' and (32 <= code <= 126 or 0xA0 <= code <= 0xFF):
            width += 1
        elif field == 'notice' and (0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFFEF or 0x2000 <= code <= 0x206F):
            width += 2
        else:
            return False
    return width <= limit


def _settings(review: int, level: int) -> bool:
    """校验申请页三个选项以及配置允许的入会等级."""
    return (type(review) is int and 1 <= review <= 3 and type(level) is int
            and _catalog()['minimum'] <= level <= _catalog()['maximum'])


def _guild(user: dict) -> dict | None:
    """成员仅保存会长编号与建会批次, 会长保留原有存档结构."""
    guild = user.get('local_guild')
    if not isinstance(guild, dict):
        return None
    messages = guild.get('recruitment', [])
    if not isinstance(messages, list) or len(messages) > _catalog()['limit']:
        return None
    previous = 0
    for message in messages:
        if (not isinstance(message, dict) or type(message.get('time')) is not int
                or not previous < message['time'] <= 0xFFFFFFFF or not _text(message.get('text'), 'share')):
            return None
        previous = message['time']
    owner, icon = guild.get('owner_id'), guild.get('icon')
    if type(owner) is int and owner > 0 and owner != user.get('uid'):
        from .user_storage import get_user_manager
        if (guild.get('post') not in (2, 3, 4) or type(guild.get('joined')) is not int or guild['joined'] <= 0
                or type(guild.get('generation')) is not int):
            return None
        leader = get_user_manager().read_social_user(owner)
        state = leader.get('local_guild') if leader else None
        if (isinstance(state, dict) and state.get('owner_id') == owner
                and state.get('generation', 0) == guild['generation']
                and club_id(guild) == club_id(state) and _guild(leader)):
            return guild
        return None
    free = guild.get('rename_free', 0)
    if (type(owner) is not int or owner <= 0 or owner != user.get('uid')
            or type(club_id(guild)) is not int or not 0 < club_id(guild) < 2**63
            or type(guild.get('generation', 0)) is not int or guild.get('generation', 0) < 0
            or type(icon) is not int or icon not in _catalog()['icons']
            or not _settings(guild.get('review'), guild.get('min_level'))
            or not _text(guild.get('name'), 'name') or not _text(guild.get('notice'), 'notice')
            or type(free) is not int or not 0 <= free <= 0xFFFFFFFF):
        return None
    return guild


def _info(user: dict, guild: dict, count: int | None = None) -> dict:
    """读取会长的公开设置和账号当前职务, 在入会落盘前也能展示正确人数."""
    leader = user
    if count is None:
        members = guild_members(user)
        count, leader = len(members), members[0]
    post = _member_post(guild, int(time.time()))
    candidate = int(guild.get('candidate', False))
    change = user.get('_guild_income')
    guild = change.after if change else leader['local_guild']
    income = _guild_income(guild, business_day(int(time.time())))
    del income['vitality'], income['total_vitality']
    setting = dict(examine_recruit_join_request_switch=guild['review'], join_request_limit=guild['min_level'])
    return dict(id=club_id(guild), name=guild['name'], icon=guild['icon'], notice=guild['notice'],
                leader=member_info(leader), member_count=count, club_setting=setting, impeach_timestamp=guild.get('impeach_timestamp', 0),
                post=post, is_candidate=candidate, **income)


def _valid_assists(user: dict, ids: list) -> bool:
    """仅允许不重复, 已解锁且配置存在的本人角色, 空表表示撤下全部助战."""
    from .hero_oath import owned_hero
    rules = _catalog()
    return (isinstance(ids, list) and len(ids) <= rules['assist_limit']
            and all(type(key) is int and key in rules['heroes'] and owned_hero(user, key) for key in ids)
            and len(set(ids)) == len(ids))


def _assist_list(user: dict) -> list:
    """按成员保存的助战顺序读取实际角色和誓约, 排除自己及已失效名单."""
    from .client_attributes import assist_powers
    from .hero_oath import oath_state, owned_hero
    rows = []
    for member in guild_members(user):
        state = member['local_guild']
        ids = state.get('assist_hero_id_list', [])
        if not ids or member['uid'] == user['uid'] or not _valid_assists(member, ids):
            continue
        powers = assist_powers(member, ids)
        for hero_id in ids:
            hero = owned_hero(member, hero_id)
            oath = oath_state(member, hero_id)
            rows.append(dict(member_id=member['uid'], member_post=_member_post(state, int(time.time())),
                             assist_hero_id=hero_id, assist_hero_skin=hero.get('skin_id') or hero_id,
                             fight_capacity=powers.get(hero_id, hero.get('fight_capacity', 0)),
                             hero_rare=hero['star'],
                             hero_level=hero['level'], nick=member.get('nick', ''),
                             hero_oath_display=dict(hero_id=hero_id, oath=oath['oath'], nick=oath['nick'])))
    return rows


def _guild_page(user: dict, guild: dict) -> tuple:
    """登录与任务刷新使用相同的助战快照, 旧档缺少或损坏的名单不下发角色."""
    ids = guild.get('assist_hero_id_list', [])
    return 31001, dict(club=_info(user, guild), assist_hero_id_list=ids if _valid_assists(user, ids) else [],
                       last_share_timestamp=_last_share(guild))


def _guild_task_pages(previous: dict, user: dict) -> list:
    """公会活跃度入账后下发绝对值, 不重复累加周结晶或重放未读消息."""
    guild = user.get('local_guild')
    if not isinstance(guild, dict) or ('_guild_income' not in user and guild == previous.get('local_guild')):
        return []
    return [_guild_page(user, guild), (31209, local_guild_query(user, 31208, {}))]


def _last_share(guild: dict) -> int:
    """取最后一次招募时间, 用于登录恢复与冷却校验."""
    return guild['recruitment'][-1]['time'] if guild.get('recruitment') else 0


@lru_cache(maxsize=1)
def _chat_rules() -> dict:
    """按需读取公会聊天文字长度, 贴纸目录及客户端缓存上限."""
    rules = read_client_data("""(function()
        return {length=require('GameSetting').chat_length_max.value[1],stickers=require('ChatStickerCfg').all,
            limit=require('ChatConst').MAX_CHAT_RECORD_COUNT}
    end)()""")
    rules['stickers'] = {str(key) for key in rules['stickers'] if key > 0}
    return rules


def _valid_chat(kind: int, content: str) -> bool:
    """仅接受非空文本和客户端贴纸目录中的十进制编号."""
    return (type(kind) is int and isinstance(content, str) and 0 < len(content) <= _chat_rules()['length']
            and bool(content.strip()) and '\x00' not in content
            and (kind == 1 or kind == 2 and content in _chat_rules()['stickers']))


def _pending(user: dict, guild: dict) -> list | None:
    """检查个人收件箱的内容及严格递增的编号, 兼容旧版本人消息."""
    entries = guild.get('pending_chat', [])
    last = user.get('last_guild_message', 0)
    if (type(last) is not int or not 0 <= last < 2**53 or not isinstance(entries, list)
            or entries and len(entries) > _chat_rules()['limit']):
        return None
    previous = 0
    for row in entries:
        if (not isinstance(row, dict) or type(row.get('msg_id')) is not int or not previous < row['msg_id'] <= last
                or type(row.get('timestamp')) is not int or not 0 < row['timestamp'] <= 0xFFFFFFFF
                or not _valid_chat(row.get('type'), row.get('content'))):
            return None
        previous = row['msg_id']
    return entries


def _chat_page(user: dict, entries: list) -> tuple:
    """从消息快照投影发送者名片, 旧记录缺少发送者时使用本人资料."""
    profile = public_profile(user)
    bubble = user.get('profile', {}).get('chat_bubble', 9001)
    return 27023, {'msg': [dict(id=row.get('sender', user['uid']), user_profile_base=row.get('base', profile),
                               chat_bubble=row.get('bubble', bubble), msg_id=row['msg_id'], timestamp=row['timestamp'],
                               type=row['type'], content=row['content']) for row in entries]}


def acknowledge_guild_chat(user: dict, request: dict) -> dict | None:
    """只确认本会当前账号收到的消息, 其他成员独立维护已读记录."""
    guild = _guild(user)
    if not guild or request.get('channel') != 3:
        return None
    ids = set(request.get('msg_id_list', []))
    entries = _pending(user, guild)
    if not entries:
        return None
    pending = [row for row in entries if row['msg_id'] not in ids]
    if len(pending) == len(entries):
        return None
    return dict(user, local_guild=dict(guild, pending_chat=pending))


def _welfare_balance(guild: dict, week: int) -> dict:
    """周限和结晶独立于个人背包, 缺周次的旧记录沿用已购数量."""
    limit = _catalog()['weekly']
    saved = guild.get('club_welfare_week', week)
    count = guild.get('club_welfare_purchase_count', 0)
    balance = guild.get('club_welfare_crystal', 0)
    if (type(saved) is not int or not 0 <= saved <= week or type(count) is not int or not 0 <= count <= limit
            or type(balance) is not int or not 0 <= balance <= 0x7fffffff):
        raise ValueError('公会结晶或周限记录无效')
    return dict(num=balance, special_reward_remain_time=limit - count if saved == week else limit)


def _welfare_state(guild: dict, day: int) -> int | None:
    """以开启业务日划分补给批次, 过期视为关闭, 损坏记录禁止覆盖."""
    if 'club_welfare_opened' not in guild and 'club_welfare_claimed' not in guild:
        return 0
    opened = guild.get('club_welfare_opened')
    claimed = guild.get('club_welfare_claimed')
    if type(opened) is not int or not 0 <= opened <= day or type(claimed) is not bool:
        return None
    if day - opened >= _catalog()['days']:
        return 0
    return 2 if claimed else 1


def _welfare_request(user: dict, guild: dict, command: int, request: dict) -> tuple:
    """在同一账号副本内扣除结晶, 记录领取或投递邮件, 回调后同步余额."""
    rules = _catalog()
    now = int(time.time())
    day = business_day(now)
    week = (day - 4) // 7
    if command == 31204:
        if _member_post(guild, now) == 4:
            return dict(result=6028), [], []
        status = _welfare_state(guild, day)
        if status == 2:
            return dict(result=6027), [], []
        if status == 0:
            return dict(result=6026), [], []
        if status != 1 or rules['drop'] <= 0:
            raise ValueError('常规补给不可领取')
        rewards = roll_drops(drop_config(rules['drop']), 1)
        if not rewards:
            raise ValueError('常规补给掉落无效')
        items = give_items(user, rewards)
        guild['club_welfare_claimed'] = True
        return dict(result=0, give_items=items), [], inventory_pushes(user)
    page = _welfare_balance(guild, week)
    after = []
    if command == 31200:
        cost = rules['cost']
        status = _welfare_state(guild, day)
        if status in (1, 2):
            return dict(result=6025), [], []
        if cost > page['num']:
            return dict(result=6024), [], []
        if (status != 0 or rules['days'] <= 0 or rules['drop'] <= 0
                or not 0 < cost <= page['num'] or not drop_config(rules['drop'])):
            raise ValueError('无法开启常规补给')
        guild.update(club_welfare_opened=day, club_welfare_claimed=False)
    else:
        count = request['num']
        if type(count) is int and count > page['special_reward_remain_time']:
            return dict(result=6042), [], []
        if type(count) is not int or count <= 0:
            raise ValueError('深层补给数量无效')
        cost = count * rules['price']
        if cost > page['num']:
            return dict(result=6024), [], []
        if cost <= 0 or rules['special'] <= 0:
            raise ValueError('无法购买深层补给')
        after = _deliver_guild_welfare(user, rules['special'], count, now)
        page['special_reward_remain_time'] -= count
        guild.update(club_welfare_week=week, club_welfare_purchase_count=rules['weekly'] - page['special_reward_remain_time'])
    page['num'] -= cost
    guild['club_welfare_crystal'] = page['num']
    return dict(result=0), [], [(31209, page), *after]


def local_guild_pushes(user: dict) -> list:
    """恢复公会及助战, 免费改名次数和已有福利批次, 再补发未确认消息."""
    guild = _guild(user)
    if not guild:
        exited = user.get('guild_exit_at', 0)
        return [(31977, dict(time_stamp=exited))] if exited and exited + 86400 > int(time.time()) else []
    pages = [_guild_page(user, guild), (31975, dict(chance=guild.get('rename_free', 0)))]
    if guild.get('post', 1) <= 2:
        pages.append(application_page(user))
    if 'club_welfare_opened' in guild:
        pages.append((31207, dict(state=_welfare_state(guild, business_day(int(time.time()))) or 0)))
    entries = _pending(user, guild)
    if entries:
        pages.append(_chat_page(user, entries))
    return pages


def local_guild_query(user: dict, command: int, request: dict) -> dict:
    """读取公会目录、成员榜及福利余额."""
    guild = _guild(user)
    if command in (27402, 31006, 31028):
        return guild_directory(user, command, request)
    if command == 31002 and 'local_guild' not in user:
        return dict(result=0, is_join=0)
    if command == 33302:
        from .local_rank import local_rank_request
        from .resident_hodur_rank import RESIDENT_RANK_ACTIVITIES, hodur_rank_request
        if not guild:
            return dict(result=6001)
        handler = hodur_rank_request if request['activity_id'] in RESIDENT_RANK_ACTIVITIES else local_rank_request
        return handler(user, command, request)
    if command == 31208:
        try:
            if guild:
                if change := user.get('_guild_income'):
                    guild = change.after
                elif guild['owner_id'] != user['uid']:
                    guild = guild_members(user)[0]['local_guild']
                return _welfare_balance(guild, (business_day(int(time.time())) - 4) // 7)
        except ValueError:
            pass
        return dict(num=0, special_reward_remain_time=0)
    if not guild:
        raise ValueError('未加入本地公会或存档无效')
    if command == 33300:
        from .guild_rank import _guild_rank
        from .local_rank import local_rank_request
        return _guild_rank(user, request) if request['rank_id'] == 7 else local_rank_request(user, command, request)
    if command == 33002:
        if request['club_id'] != club_id(guild):
            raise ValueError('公会编号不符')
        return dict(result=0, assist_info_list=_assist_list(user))
    if command == 31002:
        info = _info(user, guild)
        return dict(result=0, is_join=1, club_base_info=info, last_share_timestamp=_last_share(guild))
    if command == 31004:
        return dict(result=0, members=[member_info(row) for row in guild_members(user)])
    raise ValueError('本地公会查询目标无效')


def guild_peer_changes(previous: dict, user: dict, command: int, request: dict) -> tuple:
    """基于操作前的成员范围预检投递. 仅在全部账号和推送可提交时由分发层写盘."""
    updates, notices = [], []
    if command not in (27020, 31012, 31018, 31022, 31024, 31026, 31200, 31202):
        return updates, notices
    members = guild_members(previous)
    guild = user.get('local_guild')
    book = friend_book() if command == 27020 else {}
    if command in (31018, 31022, 31024, 31026):
        info = _info(user, guild)
    for other in members:
        uid = other['uid']
        if uid == user['uid']:
            continue
        state = other['local_guild']
        if command == 27020:
            if not _visible(book, user, other):
                continue
            pending = _pending(other, state)
            if pending is None:
                raise ValueError('成员公会消息队列无效')
            message = guild['pending_chat'][-1]
            other['last_guild_message'] = message['msg_id']
            state['pending_chat'] = [*pending, message][-_chat_rules()['limit']:]
            updates.append(other)
            notices.append((uid, *_chat_page(other, [message])))
        elif command == 31012:
            notices.append((uid, 31989, dict(id=user['uid'])))
        elif command == 31200:
            state.update(club_welfare_opened=guild['club_welfare_opened'], club_welfare_claimed=False)
            updates.append(other)
            notices.append((uid, 31207, dict(state=1)))
        elif command == 31202:
            sent = user['mails'][-1]['date']
            if _member_post(state, sent) == 4:
                continue
            mail = _deliver_guild_welfare(other, _catalog()['special'], request['num'], sent)
            updates.append(other)
            notices.extend((uid, code, data) for code, data in mail)
        else:
            ids = state.get('assist_hero_id_list', [])
            page = dict(club=dict(info, post=_member_post(state, int(time.time())), is_candidate=int(state.get('candidate', False))), last_share_timestamp=_last_share(state),
                        assist_hero_id_list=ids if _valid_assists(other, ids) else [])
            notices.append((uid, 31001, page))
    return updates, notices


def _expedition_block(now: int, *, kick: bool) -> int:
    """普通及两期 SP 远征的战斗期分别使用客户端的移除和退会提示."""
    active = {row['activity_id'] for row in build_available_activities() if row['state'] == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    for aid, code in zip(_catalog()['battles'], (300116, 300217, 446005)):
        if aid in active:
            return code if kick else code + 1
    return 0


def local_guild_request(user: dict, command: int, request: dict) -> tuple:
    """在账号副本内处理助战和公会变更, 入退会刷新可见任务, 保留本周已领记录."""
    rules = _catalog()
    guild = _guild(user)
    cost = 0
    before = []
    if command == 31008:
        if ('local_guild' in user or user['level'] < rules['unlock'] or request['icon'] not in rules['icons']
                or not _text(request['name'], 'name') or not _text(request['notice'], 'notice')):
            raise ValueError('不能创建本地公会')
        if user.get('guild_exit_at', 0) + 86400 > int(time.time()):
            return dict(result=6041), [], []
        key = new_club_id(user, request['name'])
        if not key:
            return dict(result=6006), [], []
        user.pop('guild_requests', None)
        user['local_guild'] = dict(owner_id=user['uid'], club_id=key, generation=time.time_ns() // 1000,
                                   name=request['name'], notice=request['notice'],
                                   icon=request['icon'], review=3, min_level=rules['minimum'])
        cost = rules['create']
        before = local_guild_pushes(user)
    elif not guild:
        if command == 27400:
            return dict(result=6048), [], []
        raise ValueError('未加入本地公会或存档无效')
    elif guild['owner_id'] != user['uid'] and command not in (31012, 33010, 27020, 27400, 31204):
        return dict(result=6012 if command == 31022 else 6007), [], []
    elif command in (31200, 31202, 31204):
        return _welfare_request(user, guild, command, request)
    elif command == 33010:
        ids = request['hero_id_list']
        if request['club_id'] != club_id(guild) or not _valid_assists(user, ids):
            raise ValueError('公会助战名单无效')
        guild['assist_hero_id_list'] = list(ids)
    elif command == 31012:
        now = int(time.time())
        if request['id'] == club_id(guild) and guild['owner_id'] == user['uid'] and len(guild_members(user)) > 1:
            return dict(result=6023), [], []
        if request['id'] != club_id(guild):
            return dict(result=6029), [], []
        if blocked := _expedition_block(now, kick=False):
            return dict(result=blocked), [], []
        _leave_guild(user, now)
        before.append((31977, dict(time_stamp=now)))
    elif command == 31018:
        setting = request['setting']
        review, level = setting['examine_recruit_join_request_switch'], setting['join_request_limit']
        if not _settings(review, level):
            raise ValueError('入会设置无效')
        guild.update(review=review, min_level=level)
    elif command == 31022:
        free = guild.get('rename_free', 0)
        if (request['type'] != (1 if free else 2) or request['name'] == guild['name']
                or not _text(request['name'], 'name')):
            raise ValueError('公会改名方式或名称无效')
        if not new_club_id(user, request['name']):
            return dict(result=6035), [], []
        if free:
            guild['rename_free'] = free - 1
        else:
            cost = rules['rename']
        guild['name'] = request['name']
    elif command == 31024 and _text(request['notice'], 'notice'):
        guild['notice'] = request['notice']
    elif command == 31026 and request['icon'] in rules['icons']:
        guild['icon'] = request['icon']
    elif command == 27020:
        entries = _pending(user, guild)
        if (entries is None or len(entries) >= _chat_rules()['limit']
                or not _valid_chat(request['type'], request['content'])):
            raise ValueError('公会消息无效或待确认队列已满')
        now = int(time.time())
        members = guild_members(user)
        last = max(row.get('last_guild_message', 0) for row in members)
        message_id = max(now * 1000, last + 1)
        if message_id >= 2**53:
            raise ValueError('公会消息编号超出精确范围')
        message = dict(msg_id=message_id, timestamp=now, type=request['type'], content=request['content'],
                       sender=user['uid'], base=public_profile(user), bubble=user.get('profile', {}).get('chat_bubble', 9001))
        user['last_guild_message'] = message_id
        guild['pending_chat'] = [*entries, message]
        return dict(result=0), [], [_chat_page(user, [message])]
    elif command == 27400:
        now = int(time.time())
        if guild.get('post', 1) not in rules['recruiters']:
            return dict(result=6048), [], []
        if now < _last_share(guild) + rules['cooldown']:
            return dict(result=6047), [], []
        if user['level'] < rules['recruit'] or not _text(request['recommend'], 'share'):
            raise ValueError('招募内容无效或尚在冷却')
        messages = [row for row in guild.get('recruitment', []) if row['time'] > now - rules['lifetime']]
        messages.append(dict(time=now, text=request['recommend']))
        guild['recruitment'] = messages[-rules['limit']:]
        before = [(27405, dict(last_share_timestamp=now))]
    else:
        raise ValueError('本地公会操作无效')
    if cost:
        spend_items(user, [dict(id=1, num=cost)])
    if command in (31008, 31012):
        from .gameplay_data import task_data
        before.append((28001, task_data(user)))
    return dict(result=0), before, inventory_pushes(user) if cost else []
