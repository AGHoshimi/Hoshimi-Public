"""普通签到与累计签到的业务日初始化、领奖和持久化数据。"""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .item_catalog import give_items
from .gameplay_protocol import read_client_data
from .tarot_sign import current_tarot_page, tarot_request

TAROT_SIGN_COMMANDS = {83210, 83212, 83216}
SIGN_COMMANDS = {11010, 17028, 17030} | TAROT_SIGN_COMMANDS


def business_date():
    """按北京时间每日 05:00 划分业务日。"""
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=5)).date()


@lru_cache(maxsize=1)
def sign_catalog():
    """读取月份、累计奖励与活动模板，区分普通签到和专用领奖入口。"""
    return read_client_data('''(function()
        local r={daily={},accumulate={},seven={},templates={}}
        for _,name in ipairs({'SignCfg','AccumulateLoginCfg','ActivityCumulativeSignCfg'}) do
            local c=require(name);local key=({SignCfg='daily',AccumulateLoginCfg='accumulate',ActivityCumulativeSignCfg='seven'})[name]
            for _,id in ipairs(c.all) do r[key][#r[key]+1]=c[id] end
        end
        local activities=require('ActivityCfg')
        for _,row in ipairs(r.seven) do r.templates[tostring(row.id)]=activities[row.id].activity_template end
        return r
    end)()''')


def initialize_sign(user):
    """同一业务日仅增加一次累计登录次数，跨月清除每日签到列表。"""
    today = business_date()
    state = user.setdefault('sign', {})
    month = today.strftime('%Y-%m')
    if state.get('month') != month:
        state.update(month=month, days=[])
    if state.get('login_date') != today.isoformat():
        state['login_days'] = state.get('login_days', 0) + 1
        state['login_date'] = today.isoformat()
    state.setdefault('award_ids', [])
    state.setdefault('open_sign', False)
    return state


def _ordinary_sign(activity_id: int) -> bool:
    """携友同行只走专用签到，保留其他同模板活动的普通入口。"""
    return activity_id != 150011 and sign_catalog()['templates'].get(str(activity_id)) in (1, 208, 275)


def _divine_sign(state: dict) -> dict | None:
    """恢复已生成且仍有效的塔罗签到公开快照."""
    return current_tarot_page(state, int(time.time()))


def sign_pushes(user):
    """下发普通签到次数, 仅已有有效塔罗数据时追加独立快照."""
    state = initialize_sign(user)
    today = business_date()
    version = state.get('version', 1)
    if type(version) is not int or not 0 <= version <= 0xffffffff:
        version = 1
    result = [(11013, {'year': today.year, 'month': today.month, 'day': today.day, 'sign_list': state['days']}),
              (17027, {'version': version, 'open_sign': state['open_sign'], 'login_days': state['login_days'], 'award_ids': state['award_ids']})]
    opened = {a['activity_id'] for a in build_available_activities() if a['state'] == 1}
    for cfg in sign_catalog()['seven']:
        if cfg['id'] in opened and _ordinary_sign(cfg['id']):
            saved = state.get('seven', {}).get(str(cfg['id']), {})
            result.append((11015, {'activity_id': cfg['id'], 'sign_count': saved.get('count', 0), 'last_sign_time': saved.get('time', 0)}))
    page = _divine_sign(state)
    if page:
        result.append((83215, {'divine_sign_info': page}))
    return result


def sign_operation(user, command, request):
    """处理签到并返回响应与按序推送, 塔罗指令复用完整状态机."""
    if command in TAROT_SIGN_COMMANDS:
        return tarot_request(user, command, request)
    state = initialize_sign(user)
    today = business_date()
    if command == 17028:
        state['open_sign'] = True
        return {'result': 0}, []
    if command == 17030:
        ids = request['id_list']
        configs = {c['id']: c for c in sign_catalog()['accumulate']}
        version = state.get('version', 1)
        valid_version = type(version) is int and 0 <= version <= 0xffffffff
        if not ids or len(ids) != len(set(ids)):
            raise ValueError('累计签到奖励列表无效')
        rewards = []
        for item in ids:
            cfg = configs.get(item)
            if (not valid_version or not cfg or cfg['version'] != version
                    or cfg['num'] > state['login_days'] or item in state['award_ids']):
                raise ValueError('累计签到天数不足或奖励已领取')
            rewards.extend({'id': i, 'num': n} for i, n in cfg['reward'])
        rewards = give_items(user, rewards)
        state['award_ids'].extend(ids)
        return {'result': 0, 'item': rewards}, []
    aid = request['activity_id']
    if aid == 3:
        if today.day in state['days']:
            raise ValueError('今日已签到')
        cfg = next((c for c in sign_catalog()['daily'] if c['month'] == today.month and c['day'] == len(state['days']) + 1), None)
        if not cfg:
            raise ValueError('签到奖励配置缺失')
        rewards = give_items(user, [{'id': cfg['reward'][0], 'num': cfg['reward'][1]}])
        state['days'].append(today.day)
    else:
        cfg = next((c for c in sign_catalog()['seven'] if c['id'] == aid), None)
        if (not cfg or not _ordinary_sign(aid)
                or user.get('level', 1) < cfg['limit_level']
                or not cfg['config_list'] or aid not in {a['activity_id'] for a in build_available_activities() if a['state'] == 1}):
            raise ValueError('签到活动未开放')
        saved = state.setdefault('seven', {}).setdefault(str(aid), {'count': 0})
        if saved.get('date') == today.isoformat() or (saved['count'] >= len(cfg['config_list']) and not cfg['repeated']):
            raise ValueError('今日已签到或活动已签满')
        entry = cfg['config_list'][saved['count'] % len(cfg['config_list'])]
        reward = read_client_data(f"require('SignCfg')[{int(entry)}].reward")
        rewards = give_items(user, [{'id': reward[0], 'num': reward[1]}])
        import time
        saved.update(count=saved['count'] + 1, date=today.isoformat(), time=int(time.time()))
    return {'result': 0, 'item_list': rewards}, []


def sign_request(user, command, request):
    """保留只读取业务响应的旧调用形态, 生产分发使用 sign_operation."""
    return sign_operation(user, command, request)[0]
