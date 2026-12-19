"""决斗王集卡心愿、社交列表和交换结算。"""

from copy import deepcopy

from .battle_rewards import grant_rewards
from .friends import friend_book, friend_lists
from .local_social import local_users, public_profile
from .server_clock import business_day
from .user_storage import get_user_manager

CARD_ACTIVITY = 4041601
_DAILY = ('self_times', 'friend_times', 'stranger_times', 'reward')


def wish_data(state: dict, now: int) -> dict:
    """90055 使用绝对次数，旧版没有预扣编号的心愿不能作为可成交记录恢复。"""
    wish = state.get('wish', {})
    if not wish.get('trade_id'):
        wish = {}
    data = {k: wish.get(k, 0) for k in ('target_id', 'status', 'bless_id', 'last_wish_time')}
    data['cost_ids'] = wish.get('cost_ids', [])
    if wish.get('status') == 1:
        data.update({k: wish[k] for k in ('trade_user', 'be_select_id', 'to_bless_id')})
    today = state.get('day') == business_day(now)
    data.update({key: state.get(key, 0) if today else 0 for key in _DAILY})
    return data


def _profile(user: dict) -> dict:
    """名片只带公开字段和玩家的集卡分数。"""
    score = user.get('resident', {}).get('autochess_cards', {}).get('rank_score', 0)
    return dict(public_profile(user), user_id=user['uid'], rank_score=score)


def _pending(state: dict, cfg: dict) -> bool:
    """只允许交易完整、同稀有度且已经扣留供卡的心愿。"""
    wish = state.get('wish', {})
    target = wish.get('target_id')
    costs = wish.get('cost_ids', [])
    rarity = cfg['rarity']
    return (wish.get('trade_id', 0) > 0 and wish.get('status') == 0 and target in rarity and
            wish.get('bless_id') in cfg['blessings'] and 1 <= len(costs) <= 3 and
            len(set(costs)) == len(costs) and target not in costs and
            all(rarity.get(i) == rarity[target] and state['cards'].get(str(i), 0) > 0 for i in costs))


def _visible(user: dict, peer: dict, book: dict, own: dict) -> bool:
    """分享、定向查询、成交共用相同的双向黑名单规则。"""
    return (peer and peer['uid'] != user['uid'] and peer['uid'] not in own['blacklist'] and
            user['uid'] not in friend_lists(book, peer)['blacklist'])


def wish_query(user: dict, command: int, request: dict, cfg: dict) -> dict:
    """定向和好友查询只取所需账号，频道按时间截取最新消息。"""
    book = friend_book()
    own = friend_lists(book, user)
    kind = request.get('type')
    if command == 90058 and kind not in (0, 1):
        raise ValueError('心愿列表类型无效')
    if command == 90074 or kind == 0:
        ids = dict.fromkeys(request.get('user_ids', [])) if command == 90074 else sorted(own['friends'])
        peers = (get_user_manager().read_social_user(i) for i in ids if i != user['uid'])
    else:
        peers = local_users(user)
    rows = []
    since = request.get('timestamp', 0)
    for peer in peers:
        if not _visible(user, peer, book, own) or kind == 1 and peer['uid'] in own['friends']:
            continue
        state = peer.get('resident', {}).get('autochess_cards', {})
        if not _pending(state, cfg):
            continue
        wish = state['wish']
        share = state.get('share_time', 0)
        if command == 90072 and (not share or share < since):
            continue
        row = {k: wish[k] for k in ('trade_id', 'target_id', 'cost_ids', 'status', 'bless_id')}
        row['user_info'] = _profile(peer)
        rows.append({'time': share, 'user_wish': row} if command == 90072 else row)
    if command == 90072:
        rows.sort(key=lambda r: r['time'])
        return {'user_wish_list': rows[-cfg['refresh' if since else 'first']:]}
    return {'wish_list': rows}


def _edit(state: dict, request: dict, cfg: dict, now: int) -> None:
    """先退还旧心愿的预扣，再检查并预扣新供卡。旧版未扣卡记录不返还。"""
    old = state['wish']
    if state['self_times'] >= cfg['self'] or old.get('status') == 1:
        raise ValueError('今日心愿已达上限或尚未确认')
    target, costs = request['target_id'], request.get('cost_ids', [])
    if (request['type'] not in (0, 1) or target not in cfg['rarity'] or
            request['bless_id'] not in cfg['blessings'] or not 1 <= len(costs) <= 3 or
            len(set(costs)) != len(costs) or target in costs):
        raise ValueError('心愿参数无效')
    cards = state['cards']
    if old.get('trade_id'):
        if not _pending(state, cfg):
            raise ValueError('原心愿无效')
        for card in old['cost_ids']:
            cards[str(card)] += 1
    for card in costs:
        if cfg['rarity'].get(card) != cfg['rarity'][target] or cards.get(str(card), 0) <= 1:
            raise ValueError('供卡必须同稀有度且有余量')
        cards[str(card)] -= 1
    trade = get_user_manager().reserve_card_trade_id()
    state.update(share_time=0,
                 wish={'trade_id': trade, 'target_id': target, 'cost_ids': costs, 'status': 0,
                       'bless_id': request['bless_id'], 'last_wish_time': now})


def _exchange(user: dict, state: dict, request: dict, cfg: dict) -> tuple:
    """成交时重新核验当前心愿，双方同步入账，未选中的供卡归还发布者。"""
    owner = get_user_manager().read_social_user(request['user_id'])
    book = friend_book()
    own = friend_lists(book, user)
    if not _visible(user, owner, book, own):
        raise ValueError('无法向该玩家换卡')
    other = owner.get('resident', {}).get('autochess_cards', {})
    kind = 'friend' if owner['uid'] in own['friends'] else 'stranger'
    if not _pending(other, cfg) or state[kind + '_times'] >= cfg[kind]:
        raise ValueError('心愿已失效或交换次数不足')
    wish = other['wish']
    selected, bless = request['select_id'], request['to_bless_id']
    target = str(wish['target_id'])
    cards = state['cards']
    if selected not in wish['cost_ids'] or bless not in cfg['blessings'] or cards.get(target, 0) <= 1:
        raise ValueError('交换选择无效或持有数量不足')
    before = deepcopy(other)
    cards[target] -= 1
    cards[str(selected)] = cards.get(str(selected), 0) + 1
    state[kind + '_times'] += 1
    state['last_trade'] = {'user_id': owner['uid'], 'trade_id': wish['trade_id']}
    other['cards'][target] = other['cards'].get(target, 0) + 1
    for card in wish['cost_ids']:
        if card != selected:
            other['cards'][str(card)] += 1
    wish.update(status=1, be_select_id=selected, to_bless_id=bless, trade_user=_profile(user))
    other['share_time'] = 0
    return owner, before


def wish_request(user: dict, state: dict, command: int, request: dict, cfg: dict, now: int, response: dict):
    """设置和帮助他人共用每日奖励。确认只消除提示，不能重复发卡。"""
    day = business_day(now)
    if state.get('day') != day:
        state.update(dict.fromkeys(_DAILY, 0), day=day)
    owner = None
    if command == 90056:
        _edit(state, request, cfg, now)
    elif command == 90060:
        owner = _exchange(user, state, request, cfg)
    elif command == 90062:
        wish = state['wish']
        if request['activity_id'] != CARD_ACTIVITY or wish.get('status') != 1 or not wish.get('trade_id'):
            raise ValueError('没有可确认的心愿')
        if business_day(wish['last_wish_time']) == day:
            state['self_times'] += 1
        state['wish'] = {}
    elif command == 90070:
        if not _pending(state, cfg) or now - state.get('last_share', 0) < cfg['cooldown']:
            raise ValueError('没有有效心愿或分享过于频繁')
        state['share_time'] = state['last_share'] = now
        return None
    else:
        raise ValueError('未知心愿请求')
    rewards = []
    if command != 90062 and not state['reward']:
        rewards = [{'id': cfg['pack'], 'num': cfg['reward']}]
        grant_rewards(user, rewards)
        state['reward'] = 1
    response['reward_list'] = rewards
    return owner
