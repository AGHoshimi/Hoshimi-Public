"""塔罗签到的本地生成, 领取和周期状态.

牌组, 每日牌面与幸运位置只由服务端生成. 公开回复仍使用客户端的
divine_sign_info 结构, 内部日期和月份放在独立存档字段中, 避免把内部状态
发送给客户端.
"""

from datetime import datetime, timedelta, timezone
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


_BEIJING = timezone(timedelta(hours=8))
_DECK = tuple(range(1, 23))
_VALID_POSITIONS = frozenset(range(1, 8))
_RANDOM = secrets.SystemRandom()


def _business_day(now: int):
    """把时间戳换算成北京时间 05:00 划分的业务日."""
    return (datetime.fromtimestamp(now, _BEIJING) - timedelta(hours=5)).date()


def _month_key(now: int) -> str:
    """返回与业务日对应的月份键."""
    return _business_day(now).strftime('%Y-%m')


def _sample(values, count: int) -> list[int]:
    """从候选值中不放回抽样, 保留独立函数以便隔离验证确定性规则."""
    return _RANDOM.sample(list(values), count)


def _activity_open(now: int, activities: list[dict] | None = None) -> bool:
    """核对塔罗活动 3 的实际开放窗口."""
    rows = activities if activities is not None else build_available_activities()
    return any(
        row.get('activity_id') == 3
        and row.get('state', 1) == 1
        and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
        for row in rows
    )


def _valid_counter(value) -> bool:
    return type(value) is int and 0 <= value <= 0xffffffff


def _valid_page(page) -> bool:
    """验证公开快照, 不因为旧快照缺少可选字段而丢弃已有领取记录."""
    if not isinstance(page, dict) or type(page.get('activity_id')) is not int or page['activity_id'] != 3:
        return False
    for key in ('acc_sign_cnt', 'monthly_sign_cnt', 'cycle_sign_cnt', 'last_sign_sec'):
        if key in page and not _valid_counter(page[key]):
            return False
    for key in ('is_show_card', 'auto_flag'):
        if key in page and type(page[key]) is not bool:
            return False
    for key in ('lucky_index_list', 'card_id_list', 'index_list'):
        values = page.get(key, [])
        if not isinstance(values, list) or any(not _valid_counter(value) for value in values):
            return False
    lucky = page.get('lucky_index_list', [])
    if lucky and (len(lucky) != 2 or len(set(lucky)) != 2 or not set(lucky) <= _VALID_POSITIONS):
        return False
    cards = page.get('card_id_list', [])
    if cards and (len(cards) != 5 or len(set(cards)) != 5 or not set(cards) <= set(_DECK)):
        return False
    if any(value not in range(1, 6) for value in page.get('index_list', [])):
        return False
    return True


def _new_page() -> dict:
    """建立客户端可识别的空白塔罗快照."""
    return {
        'activity_id': 3,
        'acc_sign_cnt': 0,
        'monthly_sign_cnt': 0,
        'cycle_sign_cnt': 0,
        'lucky_index_list': sorted(_sample(_VALID_POSITIONS, 2)),
        'card_id_list': [],
        'last_sign_sec': 0,
        'index_list': [],
        'is_show_card': False,
        'auto_flag': False,
    }


def _ensure_schedule(state: dict, page: dict, now: int) -> tuple[dict, bool]:
    """补齐旧快照的周期元数据, 返回元数据和是否发生迁移."""
    schedule = state.get('divine_schedule')
    changed = False
    if not isinstance(schedule, dict):
        last = page.get('last_sign_sec', 0)
        schedule = {
            'month': _month_key(last or now),
            'cycle': page.get('cycle_sign_cnt', 0),
            'day': None,
            'signed_day': _business_day(last).isoformat() if last else None,
        }
        state['divine_schedule'] = schedule
        changed = True
    elif 'signed_day' not in schedule:
        last = page.get('last_sign_sec', 0)
        schedule['signed_day'] = _business_day(last).isoformat() if last else None
        changed = True
    return schedule, changed


def _roll_period(page: dict, schedule: dict, now: int) -> bool:
    """在月初清空月度计数并建立新的周期元数据."""
    changed = False
    month = _month_key(now)
    if schedule.get('month') != month:
        schedule['month'] = month
        page['monthly_sign_cnt'] = 0
        changed = True
    cycle = schedule.get('cycle')
    if not _valid_counter(cycle) or cycle >= 7:
        schedule['cycle'] = 0
        page['cycle_sign_cnt'] = 0
        changed = True
    if page.get('cycle_sign_cnt', 0) != schedule['cycle']:
        page['cycle_sign_cnt'] = schedule['cycle']
        changed = True
    return changed


def _roll_day(page: dict, schedule: dict, now: int) -> bool:
    """新业务日丢弃未领取牌面并重新发五张不同牌."""
    changed = False
    day = _business_day(now).isoformat()
    if schedule.get('day') != day:
        schedule['day'] = day
        page['card_id_list'] = _sample(_DECK, 5)
        page['is_show_card'] = False
        changed = True
    if not page.get('card_id_list'):
        page['card_id_list'] = _sample(_DECK, 5)
        changed = True
    if len(page.get('lucky_index_list', [])) != 2:
        page['lucky_index_list'] = sorted(_sample(_VALID_POSITIONS, 2))
        changed = True
    return changed


def ensure_tarot(user: dict, now: int | None = None) -> dict | None:
    """建立或推进有效账号的塔罗快照, 活动关闭或旧快照损坏时返回 None."""
    current = int(time.time()) if now is None else now
    if not _activity_open(current):
        return None
    state = user.setdefault('sign', {})
    if 'divine_sign_info' not in state:
        state['divine_sign_info'] = _new_page()
    page = state.get('divine_sign_info')
    if not _valid_page(page):
        return None
    schedule, _ = _ensure_schedule(state, page, current)
    _roll_period(page, schedule, current)
    _roll_day(page, schedule, current)
    return page


def current_tarot_page(state: dict, now: int | None = None) -> dict | None:
    """只恢复当前有效快照, 供登录推送与旧入口复用."""
    current = int(time.time()) if now is None else now
    page = state.get('divine_sign_info') if isinstance(state, dict) else None
    if not _valid_page(page) or not _activity_open(current):
        return None
    return page


def _signed_today(page: dict, schedule: dict, now: int) -> bool:
    """按业务日判断是否已完成当日领取."""
    return schedule.get('signed_day') == _business_day(now).isoformat()


def _reward_for(page: dict, position: int, now: int):
    """按周期位置读取 SignCfg 奖励, 幸运位置把每项数量翻倍."""
    config = next(
        (row for row in read_client_data(
            "(function() local c=require('SignCfg'); local r={}; for i=1,7 do r[i]=c[i] end; return r end)()"
        ) if row.get('id') == position),
        None,
    )
    if not config or not isinstance(config.get('reward'), list) or len(config['reward']) != 2:
        raise ValueError('塔罗签到奖励配置缺失')
    item_id, amount = config['reward']
    if type(item_id) is not int or type(amount) is not int or amount <= 0:
        raise ValueError('塔罗签到奖励配置无效')
    multiplier = 2 if position in page.get('lucky_index_list', []) else 1
    return {'id': item_id, 'num': amount * multiplier}


def _claim(user: dict, page: dict, schedule: dict, index: int, now: int) -> tuple[dict, list]:
    """结算一次选择并推进周期, 不负责判断活动是否已经开放."""
    if _signed_today(page, schedule, now):
        return {'result': 0, 'reward_list': [], 'timestamp': page.get('last_sign_sec', 0)}, []
    if index not in range(1, len(page.get('card_id_list', [])) + 1):
        raise ValueError('塔罗签到的牌面位置无效')
    counters = ('acc_sign_cnt', 'monthly_sign_cnt', 'cycle_sign_cnt')
    if any(page.get(key, 0) == 0xffffffff for key in counters):
        raise ValueError('塔罗签到次数溢出')
    position = page.get('cycle_sign_cnt', 0) + 1
    reward = _reward_for(page, position, now)
    rewards = give_items(user, [reward])
    page['acc_sign_cnt'] += 1
    page['monthly_sign_cnt'] += 1
    page['cycle_sign_cnt'] += 1
    schedule['cycle'] = page['cycle_sign_cnt']
    page.setdefault('index_list', []).append(index)
    page['last_sign_sec'] = now
    page['is_show_card'] = True
    schedule['signed_day'] = schedule.get('day')
    if page['cycle_sign_cnt'] == 7:
        page['cycle_sign_cnt'] = 0
        schedule['cycle'] = 0
        page['lucky_index_list'] = sorted(_sample(_VALID_POSITIONS, 2))
    return {'result': 0, 'reward_list': rewards, 'timestamp': now}, inventory_pushes(user)


def initialize_tarot(user: dict, now: int | None = None) -> bool:
    """认证登录时初始化牌面, 自动账号在当日尚未领取时完成一次领取."""
    current = int(time.time()) if now is None else now
    page = ensure_tarot(user, current)
    if not page or not page.get('auto_flag'):
        return False
    schedule = user['sign']['divine_schedule']
    if _signed_today(page, schedule, current):
        return False
    position = int(_sample(range(1, len(page['card_id_list']) + 1), 1)[0])
    _claim(user, page, schedule, position, current)
    return True


def tarot_request(user: dict, command: int, request: dict, now: int | None = None) -> tuple[dict, list]:
    """处理领取, 展示确认和自动签到偏好."""
    current = int(time.time()) if now is None else now
    page = ensure_tarot(user, current)
    if not page:
        raise ValueError('塔罗签到活动未开放或快照损坏')
    schedule = user['sign']['divine_schedule']
    if command == 83210:
        request_activity = request.get('activity_id')
        if type(request_activity) is not int or request_activity != 3:
            raise ValueError('塔罗活动编号无效')
        values, pushes = _claim(user, page, schedule, request.get('index'), current)
        if values['reward_list']:
            pushes = [(83215, {'divine_sign_info': page}), *pushes]
        return values, pushes
    if command == 83212:
        request_activity = request.get('activity_id')
        if type(request_activity) is not int or request_activity != 3:
            raise ValueError('塔罗活动编号无效')
        if not page.get('is_show_card'):
            return {'result': 0}, []
        page['is_show_card'] = False
        return {'result': 0}, [(83215, {'divine_sign_info': page})]
    if command == 83216:
        request_activity = request.get('activity_id')
        if type(request_activity) is not int or request_activity != 3 or type(request.get('auto_flag')) is not bool:
            raise ValueError('塔罗签到设置无效')
        page['auto_flag'] = request['auto_flag']
        return {'result': 0}, []
    raise ValueError('塔罗签到指令无效')
