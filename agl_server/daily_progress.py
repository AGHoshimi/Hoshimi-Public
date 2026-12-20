"""每日兑换、体力领取和新手奖励的持久化。"""

from functools import lru_cache
import time

from .battle_rewards import grant_rewards, spend_items
from .gameplay_protocol import read_client_data
from .currency_data import build_currency_balances
from .server_clock import business_day, refresh_hour
from .task_progress import update_task_progress

DAILY_COMMANDS = {15012, 15016, 15020, 12046, 59002, 59004, 59006, 59012, 59014}
NEWBIE_TAG_COMMANDS = {
    59016: ('first_monthly_card_reward', 'is_new_tag_role_reward'),
    59018: ('first_monthly_card_reward', 'is_new_tag_sign_reward'),
    59020: ('first_recharge_reward', 'is_new_recharge_6'),
    59022: ('first_recharge_reward', 'is_new_recharge_18'),
    59024: ('first_battlepass_reward', 'is_new_battlepass_reward'),
}


def server_day(timestamp: int) -> int:
    """按客户端的北京时间每日刷新时刻划分领取日期。"""
    return business_day(timestamp)


@lru_cache(maxsize=1)
def daily_catalog() -> dict:
    """读取兑换、每日采购、体力和新手奖励的配置。"""
    return read_client_data('''(function()
        local g=require('GameSetting');local r={}
        r.exchange=require('GameCurrencyBuySetting')
        local shop=require('ShopListCfg')[2]
        r.shop_refresh_limit=shop and shop.initiative_refresh==1 and shop.refresh_num_limit or 0
        r.fatigue=g.daily_free_physical_strength.value
        r.levels=g.levelup_reward.value
        r.coin_limit=g.coin_max_buy_time.value[1]
        r.fatigue_limit=g.fatigue_max_buy_time.value[1]
        r.noob=require('NoobVersionCfg')[3]
        r.sign={}
        for _,id in ipairs(r.noob.noob_sign) do r.sign[#r.sign+1]=require('SignCfg')[id] end
        return r
    end)()''')


def daily_state(user: dict, now: int | None = None) -> dict:
    """只在跨日时重置每日次数，保留累计签到与成长领奖记录。"""
    now = int(time.time()) if now is None else now
    state = user.setdefault('daily_actions', {})
    if state.get('day') != server_day(now):
        state.update({'day': server_day(now), 'coin_buys': 0, 'fatigue_buys': 0, 'fatigue_claimed': []})
    return state


def clear_newbie_tag(user: dict, command: int) -> bool:
    """只确认对应提示，按需复制存档子项，保留领取记录和其余标记。"""
    _, field = NEWBIE_TAG_COMMANDS[command]
    state = user.get('newbie', {})
    tags = state.get('new_tags', {})
    if not isinstance(tags, dict) or tags.get(field) is not True:
        return False
    tags = tags.copy()
    del tags[field]
    user['newbie'] = {**state, 'new_tags': tags}
    return True


@lru_cache(maxsize=1)
def _recharge_rules() -> dict:
    """按客户端显示顺序读取首充两档, 月卡两档和通行证奖励, 跳转参数不参与发奖."""
    return read_client_data('''(function()
        local g=require('GameSetting')
        local daily={}
        for day,row in ipairs(g.newbie_first_charge_reward_18.value[3]) do
            assert(day==row[1])
            daily[day]={select(2,unpack(row))}
        end
        local bp=g.first_battle_pass_reward.value
        local monthly=g.newbie_first_monthly_card_cumulative.value
        return {first={g.newbie_first_charge_reward_6.value[3]},daily=daily,
            role={g.newbie_first_monthly_card_reward.value[1]},days=monthly[1],
            cumulative={monthly[2]},pass={bp[1],bp[2]}}
    end)()''')


def _recharge_record(state: dict, group: str) -> dict | None:
    """只接受明确记录的完整资格组, 登录展示值和新提示均不能生成领取资格."""
    saved = state.get('recharge')
    row = saved.get(group) if isinstance(saved, dict) else None
    if not isinstance(row, dict):
        return None
    if group == 'first_recharge_reward':
        status, days, last = (row.get(key) for key in
                              ('first_gear_recharge_reward', 'now_sign_times', 'last_sign_timestamp'))
        active = row.get('second_gear_recharge_flag')
        if (type(status) is int and status in (0, 1, 2) and type(active) is bool
                and type(days) is int and 0 <= days <= len(_recharge_rules()['daily'])
                and type(last) is int and 0 <= last <= 0xffffffff
                and bool(days) == bool(last) and (active or not days)):
            return row
    elif group == 'first_monthly_card_reward':
        days = row.get('sign_times')
        if (all(type(row.get(key)) is bool for key in ('flag', 'role_reward_flag', 'sign_reward_flag'))
                and type(days) is int and 0 <= days <= 0xffffffff
                and (row['flag'] or not (days or row['role_reward_flag'] or row['sign_reward_flag']))
                and (not row['sign_reward_flag'] or days >= _recharge_rules()['days'])):
            return row
    elif group == 'first_battlepass_reward':
        status = row.get(group)
        if type(status) is int and status in (0, 1, 2):
            return row
    return None


def _recharge_data(state: dict) -> dict:
    """恢复有效资格及提示, 无资格时不显示可签到的第二档, 不把展示缺省值写回存档."""
    tags = state.get('new_tags', {})
    recharge = {
        'first_recharge_reward': {
            'first_gear_recharge_reward': 2, 'second_gear_recharge_flag': False,
            'now_sign_times': 0, 'last_sign_timestamp': 0},
        'first_monthly_card_reward': {
            'flag': True, 'role_reward_flag': True, 'sign_times': 30, 'sign_reward_flag': True},
        'first_battlepass_reward': {'first_battlepass_reward': 2},
    }
    for group, fields in recharge.items():
        row = _recharge_record(state, group)
        if row is not None:
            for key in fields:
                fields[key] = row[key]
    for group, field in NEWBIE_TAG_COMMANDS.values():
        recharge[group][field] = isinstance(tags, dict) and tags.get(field) is True
    return recharge


def record_newbie_monthly_sign(user: dict) -> dict | None:
    """月卡每日领取成功后才累计已激活的首购进度, 达标后停止计数."""
    state = user.get('newbie')
    if not isinstance(state, dict):
        return None
    row = _recharge_record(state, 'first_monthly_card_reward')
    if not row or not row['flag'] or row['sign_times'] >= _recharge_rules()['days']:
        return None
    row['sign_times'] += 1
    return {'newbie_recharge_reward': _recharge_data(state)}


def _claim_recharge(state: dict, request: dict, now: int) -> list:
    """按 59006 两个必填字段选择奖励, 首充第二档按业务日限领一次."""
    kind, tier = request['type'], request['reward_type']
    rules = _recharge_rules()
    if kind == 1:
        row = _recharge_record(state, 'first_recharge_reward')
        if row and tier == 0 and row['first_gear_recharge_reward'] == 1:
            row['first_gear_recharge_reward'] = 2
            return rules['first']
        if (row and tier == 1 and row['second_gear_recharge_flag']
                and row['now_sign_times'] < len(rules['daily'])
                and server_day(row['last_sign_timestamp']) < server_day(now)):
            rewards = rules['daily'][row['now_sign_times']]
            row['now_sign_times'] += 1
            row['last_sign_timestamp'] = now
            return rewards
    elif kind == 2:
        row = _recharge_record(state, 'first_monthly_card_reward')
        if row and row['flag']:
            if tier == 0 and not row['role_reward_flag']:
                row['role_reward_flag'] = True
                return rules['role']
            if tier == 1 and not row['sign_reward_flag'] and row['sign_times'] >= rules['days']:
                row['sign_reward_flag'] = True
                return rules['cumulative']
    elif kind == 3 and tier == 0:
        row = _recharge_record(state, 'first_battlepass_reward')
        if row and row['first_battlepass_reward'] == 1:
            row['first_battlepass_reward'] = 2
            return rules['pass']
    raise ValueError('新手充值奖励未达成或已领取')


def newbie_data(user: dict) -> dict:
    """恢复签到、等级、任务和充值领奖状态, 提示状态独立于领取资格."""
    state = user.get('newbie', {})
    return {'completed_time': state.get('completed_time', 0), 'max_phase': state.get('max_phase', 1),
        'version_id': 3, 'trigger_time': state.get('trigger_time', user.get('created_at', int(time.time()))),
        'newbie_sign': state.get('sign', {'now_sign_times': 0, 'last_sign_timestamp': 0}),
        'newbie_level_reward': {'received_level_list': state.get('levels', [])},
        'newbie_recharge_reward': _recharge_data(state),
        'got_pt_id_list': state.get('pt_rewards', [])}


def daily_pushes(user: dict) -> list[tuple]:
    """登录和领取后恢复每日购买次数及体力领取标记。"""
    state = daily_state(user)
    return [(15007, {'left_time_coin': state['coin_buys'], 'left_time_fatigue': state['fatigue_buys']}),
        (12045, {'daily_fatigue_dessert_list': [
            {'type': hour, 'is_got': hour in state['fatigue_claimed']} for hour, _, _ in daily_catalog()['fatigue']]}),
        (59011, newbie_data(user))]


def daily_request(user: dict, command: int, request: dict) -> dict:
    """在账号副本保存扣款、兑换及新手领取状态, 拒绝重复领奖."""
    now = int(time.time())
    cfg = daily_catalog()
    state = daily_state(user, now)
    rewards = []
    if command == 59006:
        from .item_catalog import give_items
        saved = user.get('newbie')
        if not isinstance(saved, dict):
            raise ValueError('缺少新手充值资格')
        pairs = _claim_recharge(saved, request, now)
        return {'result': 0, 'reward_list': give_items(user, [{'id': i, 'num': n} for i, n in pairs])}
    if command in (15012, 15016):
        coin = command == 15012
        if (coin and request['id'] != 2) or (not coin and request['num'] != 1):
            raise ValueError('兑换类型或数量无效')
        field = 'coin_buys' if coin else 'fatigue_buys'
        count = state[field]
        if count >= cfg['coin_limit' if coin else 'fatigue_limit']:
            raise ValueError('今日兑换次数已用完')
        row = cfg['exchange'][count]
        suffix = 'money' if coin else 'fatigue'
        amount = row[f'diamond_to_{suffix}']
        if not coin and user.get('stamina', 240)+amount > 999:
            raise ValueError('体力超过可持有上限')
        spend_items(user, [{'id': 1, 'num': row[f'cost_diamond_to_{suffix}']}])
        rewards = [{'id': 2 if coin else 4, 'num': amount}]
        state[field] += 1
    elif command == 15020:
        num = request['num']
        if num <= 0:
            raise ValueError('兑换数量无效')
        balances = build_currency_balances(user)
        remaining, costs = num, []
        # 国服客户端合并免费、PC/安卓和 iOS 移转之花余额，兑换比例为 1:1。
        for item in (32, 31, 30):
            used = min(remaining, balances[item])
            if used:
                costs.append({'id': item, 'num': used})
                remaining -= used
        if remaining:
            raise ValueError('移转之花不足')
        spend_items(user, costs)
        rewards = [{'id': 1, 'num': num}]
    elif command == 12046:
        hour = request['type']
        row = next((r for r in cfg['fatigue'] if r[0] == hour), None)
        local_seconds = (now+8*3600)%86400
        if local_seconds < refresh_hour()*3600:
            local_seconds += 86400
        # 客户端重连后若漏收 12045，会把已领取的时段继续显示为可领取。
        # 仍拒绝重复发奖，由 server.py 的 12046 失败分支补发领取状态纠正界面。
        if not row or hour in state['fatigue_claimed'] or local_seconds < hour*3600:
            raise ValueError('体力领取时间未到或已领取')
        if user.get('stamina', 240)+row[2] > 999:
            raise ValueError('体力超过可持有上限')
        rewards = [{'id': row[1], 'num': row[2]}]
        state['fatigue_claimed'].append(hour)
    else:
        saved = user.setdefault('newbie', {})
        saved.setdefault('trigger_time', user.get('created_at', now))
        if command in (59002, 59012):
            sign = saved.setdefault('sign', {'now_sign_times': 0, 'last_sign_timestamp': 0})
            if server_day(sign['last_sign_timestamp']) == server_day(now) or sign['now_sign_times'] >= len(cfg['sign']):
                raise ValueError('新手签到已完成或今日已签到')
            reward = cfg['sign'][sign['now_sign_times']]['reward']
            rewards = [{'id': reward[0], 'num': reward[1]}]
            sign['now_sign_times'] += 1
            sign['last_sign_timestamp'] = now
        elif command == 59004:
            level = request['level']
            row = next((r for r in cfg['levels'] if r[0] == level), None)
            claimed = saved.setdefault('levels', [])
            if not row or user.get('level', 80) < level or level in claimed:
                raise ValueError('等级奖励未达成或已领取')
            rewards = [{'id': row[1][0], 'num': row[1][1]}]
            claimed.append(level)
        else:
            index = request['id']
            rows = cfg['noob']['noob_task_progress_reward']
            row = rows[index-1] if 1 <= index <= len(rows) else None
            claimed = saved.setdefault('pt_rewards', [])
            from .gameplay_data import client_catalog
            done = sum(bool(user.get('tasks', {}).get(str(c['id']), {}).get('complete_flag'))
                       for c in client_catalog()['tasks'] if c['type'] == cfg['noob']['noob_task_type'])
            if not row or done < row[0] or index in claimed:
                raise ValueError('新手累计任务奖励未达成或已领取')
            rewards = [{'id': row[1][0], 'num': row[1][1]}]
            claimed.append(index)
    grant_rewards(user, rewards)
    if command == 15016:
        update_task_progress(user, 3)
    elif command == 12046:
        update_task_progress(user, 10)
    return {'result': 0, **({'reward_list': rewards} if command != 12046 else {})}
