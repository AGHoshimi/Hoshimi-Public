"""决斗王集卡的卡池、开包、合成及请求事务。"""

from copy import deepcopy
from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_currencies, spend_items
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .resident_card_wish import CARD_ACTIVITY, wish_data, wish_query, wish_request

CARD_COMMANDS = {90056, 90058, 90060, 90062, 90064, 90066, 90068, 90070, 90072, 90074, 90076}


@lru_cache(maxsize=1)
def card_catalog() -> dict:
    """仅首次操作时提取可收集卡牌、抽取权重和交换条件。"""
    cfg = read_client_data('''(function()
        local cards=require('AutoChessCardCfg')
        local settings=require('GameSetting')
        local function value(k) return settings['auto_chess_2_'..k].value end
        local function number(k) return value(k)[1] end
        local pool={{},{},{}}
        for _,id in ipairs(cards.all) do
            local row=cards[id]
            if row.is_card_pool==1 then table.insert(pool[row.type],id) end
        end
        return {pool=pool, pack=number('card_pack_id'), size=number('pack_contain_num'),
            rates=value('pack_drop_rate'), pity=number('pack_pity_num'), history=number('pack_history_num'),
            exp={number('bronze_exp_provide'),number('silver_exp_provide'),number('gold_exp_provide')},
            need={0,number('silver_exp_need'),number('gold_exp_need')}, blessings=value('wish_texts'),
            reward=number('exchange_reward_pack_num'), self=number('exchange_self_times'),
            friend=number('exchange_friend_times'), stranger=number('exchange_stranger_times'),
            cooldown=number('chat_send_cd'), first=number('chat_join_load_num'), refresh=number('chat_refresh_num')}
    end)()''')
    cfg['rarity'] = {card: tier for tier, ids in enumerate(cfg['pool'], 1) for card in ids}
    return cfg


def card_state(user: dict) -> dict:
    """保留旧档的卡牌和历史，未预扣的旧心愿由玩家重新编辑。"""
    state = user.setdefault('resident', {}).setdefault('autochess_cards', {})
    for key, default in (('cards', {}), ('history', []), ('wish', {}), ('share_time', 0),
                         ('rank_score', 0), ('energy', 0), ('sunglasses', 0)):
        state.setdefault(key, default)
    return state


def _card_rows(cards: dict, previous: dict) -> list:
    """客户端按卡号覆盖绝对数量，只发有变化的条目。"""
    return [{'id': int(k), 'num': cards[k]} for k in sorted(cards, key=int) if cards[k] != previous.get(k)]


def card_push(user: dict) -> list:
    """登录先初始化卡册，已有心愿或当天计数时紧接着恢复心愿页。"""
    state = card_state(user)
    pushes = [(90051, {'card_list': _card_rows(state['cards'], {}), 'rank_score': state['rank_score'],
                       'energy': state['energy'], 'sunglasses': state['sunglasses']})]
    data = wish_data(state, int(time.time()))
    if data['target_id'] or any(data[k] for k in ('self_times', 'friend_times', 'stranger_times', 'reward')):
        pushes.append((90055, data))
    return pushes


def _open_packs(user: dict, state: dict, cfg: dict, times: int, now: int) -> list:
    """按包扣费和累计保底，最后一张补足本包最低稀有度。"""
    if times not in (1, 5):
        raise ValueError('开包次数无效')
    spend_items(user, [{'id': cfg['pack'], 'num': times}])
    cards = state['cards']
    missing = [i for i in cfg['pool'][0] if not cards.get(str(i))]
    pity = state.get('pity', 0)
    draws = []
    for _ in range(times):
        best = 0
        for slot in range(cfg['size']):
            minimum = 1
            if slot == cfg['size'] - 1:
                if best < 3 and pity + 1 >= cfg['pity']:
                    minimum = 3
                elif best < 2:
                    minimum = 2
            tiers, weights = zip(*[(tier, weight) for tier, weight in cfg['rates'] if tier >= minimum])
            tier = random.choices(tiers, weights)[0]
            best = max(best, tier)
            if tier == 1 and missing:
                card = missing.pop(random.randrange(len(missing)))
            else:
                card = random.choice(cfg['pool'][tier - 1])
            draws.append(card)
            cards[str(card)] = cards.get(str(card), 0) + 1
        pity = 0 if best == 3 else pity + 1
    state['pity'] = pity
    state['history'].extend({'id': card, 'num': now} for card in draws)
    state['history'] = state['history'][-cfg['history']:]
    return draws


def _mix_card(cards: dict, request: dict, cfg: dict) -> None:
    """只消耗多余卡，合成尚未获得的 SR 或 UR。"""
    target = request['target_id']
    rarity = cfg['rarity']
    if rarity.get(target) not in (2, 3) or cards.get(str(target)):
        raise ValueError('合成目标无效或已拥有')
    exp = 0
    for row in request.get('cost_cards', []):
        card, num = row['id'], row['num']
        if card not in rarity or not 0 < num < cards.get(str(card), 0):
            raise ValueError('合成材料不足')
        cards[str(card)] -= num
        exp += num * cfg['exp'][rarity[card] - 1]
    if exp < cfg['need'][rarity[target] - 1]:
        raise ValueError('合成经验不足')
    cards[str(target)] = 1


def _changes(state: dict, before: dict, now: int, wish: bool) -> list:
    """把扣留、退还和成交合并为一次库存更新。"""
    changed = _card_rows(state['cards'], before.get('cards', {}))
    pushes = [(90053, {'card_list': changed})] if changed else []
    if wish:
        pushes.append((90055, wish_data(state, now)))
    return pushes


def card_request(user: dict, command: int, request: dict) -> tuple:
    """查询只读。写操作在独立副本上完成，交由 TCP 层编码后一起提交。"""
    if not any(a['activity_id'] == CARD_ACTIVITY and a['state'] == 1 for a in build_available_activities()):
        raise ValueError('集卡活动未开放')
    before = user.get('resident', {}).get('autochess_cards', {})
    response = {'result': 0}
    if command == 90066:
        response['card_his'] = [row if isinstance(row, dict) else {'id': row, 'num': 0}
                                for row in before.get('history', [])]
        return response, [], None, None
    cfg = card_catalog()
    if command in (90058, 90072, 90074):
        response.update(wish_query(user, command, request, cfg))
        return response, [], None, None
    updated = deepcopy(user)
    state = card_state(updated)
    now = int(time.time())
    trade = None
    if command == 90064:
        response['card_ids'] = _open_packs(updated, state, cfg, request['times'], now)
    elif command == 90068:
        _mix_card(state['cards'], request, cfg)
    elif command == 90076:
        if request['type'] not in (1, 2):
            raise ValueError('墨镜开关无效')
        if state['sunglasses'] == request['type']:
            return response, [], None, None
        state['sunglasses'] = request['type']
    else:
        owner = wish_request(updated, state, command, request, cfg, now, response)
        if owner:
            peer, original = owner
            trade = peer, original, _changes(card_state(peer), original, now, True)
    pushes = _changes(state, before, now, command in (90056, 90060, 90062))
    if command == 90064 or response.get('reward_list'):
        pushes.append((15009, inventory_currencies(build_currency_balances(updated), updated)))
    return response, pushes, updated, trade
