"""携友同行的本机召回、应召签到和分享频道。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .friends import friend_book, friend_lists
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .local_social import local_user, local_users, public_profile
from .server_clock import business_day
from .user_storage import get_user_manager

_MAIN, _INVITE, _RETURN, _SIGN, _TASK = 152051, 152031, 152021, 150011, 150041
_TEMPLATES = {_MAIN: 205, _INVITE: 203, _RETURN: 202, _SIGN: 208, _TASK: 4}


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从客户端读取门槛、频道限制、人数档和按天排列的签到奖励。"""
    return read_client_data("""(function()
        local cfg=require('GameSetting')
        local function value(key) return cfg[key].value[1] end
        local rules={level=value('recall_level'),return_level=value('recalled_level'),
            interval=value('recall_interval'),limit=value('recall_code_limit'),
            cooldown=value('recall_share_colddown'),maximum=value('recall_share_msg_max_number'),
            reward=cfg.recalled_reward.value,tiers={},days={}}
        for _,row in ipairs(cfg.recall_reward.value) do
            local rewards={}
            for index=2,#row do table.insert(rewards,row[index]) end
            table.insert(rules.tiers,{id=row[1],rewards=rewards})
        end
        local signs=require('SignCfg')
        for _,id in ipairs(require('ActivityCumulativeSignCfg')[150011].config_list) do
            table.insert(rules.days,signs[id].reward)
        end
        return rules
    end)()""")


def _schedule(activities: list, now: int) -> dict:
    """只接受当前开放且属于携友同行主活动的子页。"""
    rows = {row['activity_id']: row for row in activities
            if row['activity_id'] in _TEMPLATES and row['template'] == _TEMPLATES[row['activity_id']]
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if _MAIN not in rows:
        return {}
    children = rows[_MAIN]['sub_activity_id_list']
    return {key: row for key, row in rows.items() if key == _MAIN or key in children}


def recall_tasks_open(user: dict) -> bool:
    """任务列表、进度和领取共用等级及主子窗口。"""
    return _TASK in _schedule(build_available_activities(), int(time.time())) and user.get('level', 1) >= _rules()['level']


def _state(user: dict) -> dict:
    """校验领奖记录和绑定关系，旧版通用签到已发出的前几天只迁移一次。"""
    state = user.get('activity_recall', {})
    if not isinstance(state, dict) or type(state.get('eligible', False)) is not bool:
        raise ValueError('召回存档无效')
    state = state.copy()
    rules = _rules()
    if 'claimed_days' not in state:
        legacy = user.get('sign', {}).get('seven', {}).get(str(_SIGN), {})
        if not isinstance(legacy, dict) or type(legacy.get('count', 0)) is not int or legacy.get('count', 0) < 0:
            raise ValueError('应召旧签到存档无效')
        count = min(legacy.get('count', 0), len(rules['days']))
        state['claimed_days'] = list(range(1, count + 1))
        if count:
            state.update(sign_count=count, last_sign_time=legacy.get('time', 0))
    for key in ('inviter_id', 'bound_at', 'sign_count', 'last_sign_time'):
        if type(state.get(key, 0)) is not int or state.get(key, 0) < 0:
            raise ValueError('召回进度无效')
    count = state.get('sign_count', 0)
    inviter = state.get('inviter_id', 0)
    if (count > len(rules['days']) or bool(inviter) != bool(state.get('bound_at'))
            or inviter == user['uid'] or inviter >= 2**63):
        raise ValueError('召回绑定或签到天数无效')
    for key in ('claimed_days', 'claimed_tiers', 'messages'):
        values = state.setdefault(key, [])
        if (not isinstance(values, list) or any(type(value) is not int or value <= 0 for value in values)
                or len(set(values)) != len(values)):
            raise ValueError('召回记录无效')
    if (any(day > count for day in state['claimed_days']) or state['messages'] != sorted(state['messages'])
            or any(tier not in {row['id'] for row in rules['tiers']} for tier in state['claimed_tiers'])):
        raise ValueError('召回记录越界')
    return state


def _code(user: dict) -> str:
    """单区本地码只含公开编号，等级不足时不发码。"""
    return f"R{user['uid']}" if user.get('level', 1) >= _rules()['level'] else ''


def _info(user: dict) -> dict:
    """召回名片仅返回协议要求的公开资料。"""
    return {'user_id': user['uid'], 'base_info': public_profile(user), 'server_name': '本地'}


def _bound(user: dict, inviter: dict) -> list:
    """从应召者已提交的单账号存档统计人数，绑定和到账共用一次写入。"""
    peers = []
    for peer in local_users(user, target=inviter):
        row = peer.get('activity_recall')
        if (isinstance(row, dict) and peer['uid'] != inviter['uid'] and row.get('inviter_id') == inviter['uid']
                and type(row.get('bound_at')) is int and row['bound_at'] > 0):
            peers.append(peer)
    return sorted(peers, key=lambda peer: (peer['activity_recall']['bound_at'], peer['uid']))


def recall_pushes(user: dict, activities: list, *, daily: bool = False, refresh: bool = True) -> list:
    """以固定排期开始前的离线记录判定应召，登录和日更每个业务日只解锁一天。"""
    now = int(time.time())
    opened = _schedule(activities, now)
    if not opened:
        return []
    try:
        state = _state(user)
    except ValueError:
        return []
    pushes = []
    if not daily and _INVITE in opened:
        code = _code(user)
        pushes.append((64087, dict(activity_id=_INVITE, recall_code=code,
                                   code_use_num=len(_bound(user, user)) if code else 0,
                                   got_recall_reward_id_list=state['claimed_tiers'])))
    if _RETURN not in opened or user.get('level', 1) < _rules()['return_level']:
        return pushes
    if not state.get('eligible'):
        start = opened[_MAIN].get('start_time', 0)
        gap = user.get('login_gap')
        if (not refresh or not isinstance(gap, dict) or type(gap.get('previous')) is not int
                or type(gap.get('returned')) is not int or not 0 < gap['previous'] <= start - 86400 * _rules()['interval']
                or not start <= gap['returned'] <= now):
            return pushes
        state['eligible'] = True
    if refresh:
        user['activity_recall'] = state
    if not daily:
        inviter = state.get('inviter_id', 0)
        page = dict(activity_id=_RETURN, is_submit=bool(inviter))
        if inviter:
            peer = get_user_manager().read_social_user(inviter)
            page['recall_user_info'] = _info(peer or {'uid': inviter})
        pushes.append((64095, page))
    if _SIGN in opened:
        count, stamp = state.get('sign_count', 0), state.get('last_sign_time', 0)
        if refresh and count < len(_rules()['days']) and business_day(stamp) < business_day(now):
            state.update(sign_count=count + 1, last_sign_time=now)
        elif daily:
            return pushes
        pushes.append((64115, dict(activity_id=_SIGN, sign_count=state.get('sign_count', 0),
                                   last_sign_time=state.get('last_sign_time', 0),
                                   got_reward_sign_day_list=state['claimed_days'])))
    return pushes


def _messages(user: dict, after: int, now: int) -> list:
    """双向过滤黑名单，按时间和编号返回游标之后最新的一页分享。"""
    book = friend_book()
    blocked = friend_lists(book, user)['blacklist']
    entries = []
    for peer in local_users(user):
        row = peer.get('activity_recall')
        if (not isinstance(row, dict) or not isinstance(row.get('messages'), list) or peer['uid'] in blocked
                or user['uid'] in friend_lists(book, peer)['blacklist'] or not _code(peer)):
            continue
        for stamp in row['messages']:
            if type(stamp) is int and after < stamp <= now:
                entries.append((stamp, peer['uid'], peer))
    entries.sort(key=lambda entry: entry[:2])
    return [dict(sender_id=uid, user_base=public_profile(peer), content=_code(peer), timestamp=stamp, ip_location='本地')
            for stamp, uid, peer in entries[-_rules()['maximum']:]]


def recall_query(user: dict, command: int, request: dict) -> tuple:
    """打开页面先推全量状态，名单和频道查询均不写入存档。"""
    now = int(time.time())
    activities = build_available_activities()
    opened = _schedule(activities, now)
    if _INVITE not in opened:
        raise ValueError('召回未开放')
    if command == 64116 and request.get('main_activity_id') == _MAIN:
        pages = recall_pushes(user, activities, refresh=False)
        if pages:
            return {'result': 0}, pages
    elif _code(user):
        if command == 64090 and request.get('activity_id') == _INVITE:
            return dict(result=0, info_list=[_info(peer) for peer in _bound(user, user)]), []
        if command == 27602:
            return dict(result=0, msg_list=_messages(user, request.get('timestamp', 0), now)), []
    raise ValueError('召回查询无效')


def recall_request(user: dict, command: int, request: dict) -> tuple:
    """在请求副本上校验邀请码、分享冷却及奖励资格，成功后由统一入口提交。"""
    now = int(time.time())
    opened = _schedule(build_available_activities(), now)
    activity = {64096: _RETURN, 64098: _SIGN}.get(command, _INVITE)
    if activity not in opened or command != 27600 and request.get('activity_id') != activity:
        raise ValueError('召回活动未开放')
    state = _state(user)
    user['activity_recall'] = state
    rules = _rules()
    result = {'result': 0}
    if activity == _INVITE and not _code(user):
        raise ValueError('召回等级不足')
    if activity != _INVITE and (_RETURN not in opened or not state.get('eligible') or user.get('level', 1) < rules['return_level']):
        raise ValueError('无应召资格')
    if command in (64092, 27600):
        if command == 27600:
            messages = state['messages']
            if request.get('recommend') != _code(user) or messages and now - messages[-1] < rules['cooldown']:
                raise ValueError('召回码无效或分享过快')
            state['messages'] = (messages + [now])[-rules['maximum']:]
        from .task_progress import update_task_progress
        if _TASK in opened and update_task_progress(user, 150001):
            from .gameplay_data import task_data
            return result, [(28001, task_data(user))]
        return result, []
    if command == 64096:
        code = request.get('recall_code', '')
        if (_INVITE not in opened or state.get('inviter_id') or not 2 <= len(code) <= 20
                or not code.startswith('R') or not code.isascii() or not code[1:].isdecimal()):
            raise ValueError('召回码无效或重复应召')
        peer = local_user(user, int(code[1:]))
        if peer['uid'] == user['uid'] or _code(peer) != code or len(_bound(user, peer)) >= rules['limit']:
            raise ValueError('无法绑定该召回码')
        state.update(inviter_id=peer['uid'], bound_at=now)
        result['recall_user_info'] = _info(peer)
        items = rules['reward']
    elif command == 64088:
        tier = request.get('id', 0)
        items = next((row['rewards'] for row in rules['tiers'] if row['id'] == tier), None)
        if not items or tier in state['claimed_tiers'] or tier > len(_bound(user, user)):
            raise ValueError('召回人数奖励不可领取')
        state['claimed_tiers'].append(tier)
    elif command == 64098:
        day = request.get('sign_day', 0)
        if not 1 <= day <= state.get('sign_count', 0) or day in state['claimed_days']:
            raise ValueError('应召签到奖励不可领取')
        state['claimed_days'].append(day)
        items = [rules['days'][day - 1]]
    else:
        raise ValueError('无效召回请求')
    result['reward_list'] = give_items(user, [dict(id=item, num=num) for item, num in items])
    return result, inventory_pushes(user)
