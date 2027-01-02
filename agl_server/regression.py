"""新版回归周期与旧版签到, 礼包, 扭蛋和 BP 领奖."""

from functools import lru_cache
import time

from .battle_rewards import spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .new_server import draw_capsule_slots
from .server_clock import business_day, refresh_hour


@lru_cache(maxsize=1)
def legacy_regression_catalog():
    """按版本加载旧版签到, 礼包, BP 档位以及扭蛋费用和奖池上限."""
    return read_client_data('''(function()
        local cfg,signs,bp=require('RegressionCfg'),require('SignCfg'),require('RegressionBPTaskCfg')
        local settings=require('GameSetting')
        local loaded,prizes=pcall(require,'RegressionCapsuleToysCfg')
        local result={duration=settings.return_duration_time.value[1],versions={},
            cost=(settings.regression_gashapon_cost or {}).value,
            fallback=(settings.regression_gashapon_reward or {}).value}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            local version={vs=id,gift=row.gift,signs={},bp={},pool={}}
            if loaded then
                for _,key in ipairs(row.gashapon or {}) do
                    local prize=prizes[key]
                    if prize then version.pool[tostring(key)]={total=prize.total,item=prize.reward} end
                end
            end
            for _,sign in ipairs(row.sign_reward) do
                version.signs[#version.signs+1]={id=sign,reward=signs[sign].reward}
            end
            for _,task in ipairs(row.regression_bp) do version.bp[#version.bp+1]=bp[task] end
            result.versions[#result.versions+1]=version
        end
        return result
    end)()''')


def legacy_regression_state(user, now=None):
    """只恢复明确记录的旧版周期；新版周期不能兑换旧版奖励。"""
    state = user.get('regression_legacy')
    if state is None:
        return None
    if not isinstance(state, dict):
        raise ValueError('旧版回归存档字段无效')
    if not state:
        return None
    now = int(time.time()) if now is None else now
    version_id = state.get('vs', 0)
    login_time = state.get('return_login_time', 0)
    if type(version_id) is not int or type(login_time) is not int or not 0 <= version_id <= 0xffffffff or not 0 <= login_time <= 0xffffffff:
        raise ValueError('旧版回归存档字段无效')
    version = next((row for row in legacy_regression_catalog()['versions'] if row['vs'] == version_id), None)
    if not version or login_time <= 0 or login_time > now:
        return None
    if now >= login_time + legacy_regression_catalog()['duration'] * 86400:
        return None
    for field in ('receive_sign_index', 'last_update_receive_time', 'is_receive_gift', 'acc_num', 'return_last_offline_time'):
        value = state.get(field, 0)
        if type(value) is not int or not 0 <= value <= 0xffffffff:
            raise ValueError('旧版回归存档字段无效')
    if state.get('receive_sign_index', 0) > len(version['signs']) or state.get('is_receive_gift', 0) > 1:
        raise ValueError('旧版回归领取状态无效')
    received = state.get('received_sign_list', [])
    if not isinstance(received, list) or any(type(index) is not int or not 1 <= index <= len(version['signs']) for index in received):
        raise ValueError('旧版回归签到记录无效')
    if len(set(received)) != len(received):
        raise ValueError('旧版回归签到记录重复')
    bp = state.get('bp', {})
    if not isinstance(bp, dict) or type(bp.get('is_recharge', 0)) is not int or bp.get('is_recharge', 0) not in (0, 1):
        raise ValueError('旧版回归 BP 购买记录无效')
    records = bp.get('bp_assignment', [])
    if not isinstance(records, list):
        raise ValueError('旧版回归 BP 领取记录无效')
    known = {row['id'] for row in version['bp']}
    seen = set()
    for record in records:
        if not isinstance(record, dict) or type(record.get('id')) is not int or record['id'] not in known or record['id'] in seen:
            raise ValueError('旧版回归 BP 领取记录无效')
        for field in ('is_receive_reward', 'is_receive_recharge_reward'):
            if type(record.get(field, 0)) is not int or record.get(field, 0) not in (0, 1):
                raise ValueError('旧版回归 BP 领取记录无效')
        seen.add(record['id'])
    pool = state.get('gashapon_reward', [])
    if not isinstance(pool, list):
        raise ValueError('旧版回归扭蛋余量无效')
    seen = set()
    for record in pool:
        if not isinstance(record, dict):
            raise ValueError('旧版回归扭蛋余量无效')
        item_id, remaining = record.get('id', 0), record.get('residual_num', 0)
        if type(item_id) is not int or not 0 < item_id <= 0xffffffff or item_id in seen:
            raise ValueError('旧版回归扭蛋余量无效')
        if type(remaining) is not int or not 0 <= remaining <= 0xffffffff:
            raise ValueError('旧版回归扭蛋余量无效')
        seen.add(item_id)
    return state, version


def refresh_legacy_regression(state, version, now):
    """按旧客户端的累计索引语义，每个实际登录业务日追加一项签到。"""
    previous = state.get('last_update_receive_time', 0)
    if business_day(now) > business_day(previous):
        state['receive_sign_index'] = min(state.get('receive_sign_index', 0) + 1, len(version['signs']))
        state['last_update_receive_time'] = now


def legacy_regression_pushes(user):
    """以 62001 恢复旧版周期、累计签到、礼包、池余量和已核实的 BP 状态。"""
    active = legacy_regression_state(user)
    if not active:
        return []
    state, _ = active
    fields = ('vs', 'return_login_time', 'receive_sign_index', 'last_update_receive_time',
              'is_receive_gift', 'acc_num', 'return_last_offline_time')
    page = {key: state.get(key, 0) for key in fields}
    page['received_sign_list'] = list(state.get('received_sign_list', []))
    page['gashapon_reward'] = [{'id': row['id'], 'residual_num': row.get('residual_num', 0)}
                               for row in state.get('gashapon_reward', [])]
    bp = state.get('bp', {})
    page['bp'] = {'is_recharge': bp.get('is_recharge', 0),
                  'bp_assignment': [{'id': row['id'], 'is_receive_reward': row.get('is_receive_reward', 0),
                                     'is_receive_recharge_reward': row.get('is_receive_recharge_reward', 0)}
                                    for row in bp.get('bp_assignment', [])]}
    return [(62001, page)]


def _draw_legacy_capsules(user: dict, state: dict, version: dict, times: int) -> list:
    """仅抽取旧周期明确保存的余量. 逐次返回奖项编号, 实际物品与消耗在同一副本内结算."""
    rows = state.get('gashapon_reward')
    if type(times) is not int or not 1 <= times <= 10 or not rows:
        raise ValueError('旧版回归扭蛋次数或奖池无效')
    cfg = legacy_regression_catalog()
    cost, fallback = cfg.get('cost'), cfg.get('fallback')
    for pair in (cost, fallback):
        if not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int or n <= 0 for n in pair):
            raise ValueError('旧版回归扭蛋费用或兜底无效')
    prizes, remaining = [], []
    for row in rows:
        prize = version['pool'].get(str(row['id']))
        if not prize or 'residual_num' not in row or row['residual_num'] > prize['total']:
            raise ValueError('旧版回归扭蛋奖项或余量无效')
        prizes.append(prize['item'])
        remaining.append(row['residual_num'])
    spend_items(user, [{'id': cost[0], 'num': cost[1] * times}])
    results, rewards = [], []
    for index in draw_capsule_slots(remaining, times):
        key = 0 if index is None else rows[index]['id']
        item, count = fallback if index is None else prizes[index]
        results.append({'id': key, 'num': 1})
        rewards.append({'id': item, 'num': count})
    give_items(user, rewards)
    for row, count in zip(rows, remaining):
        row['residual_num'] = count
    return results


def legacy_regression_request(user, command, request):
    """在旧版有效周期内处理扭蛋或整批校验并领取奖励."""
    active = legacy_regression_state(user)
    if not active:
        return {'result': 3300}, False
    state, version = active
    if command == 62006:
        draws = _draw_legacy_capsules(user, state, version, request.get('times', 0))
        return {'result': 0, 'item_list': draws}, True
    refresh_legacy_regression(state, version, int(time.time()))
    if command == 62002:
        index = request.get('index', 0)
        if type(index) is not int or not 1 <= index <= state.get('receive_sign_index', 0):
            raise ValueError('旧版回归签到尚未解锁')
        if index in state.get('received_sign_list', []):
            raise ValueError('旧版回归签到奖励已领取')
        item, count = version['signs'][index - 1]['reward']
        items = give_items(user, [{'id': item, 'num': count}])
        state.setdefault('received_sign_list', []).append(index)
    elif command == 62004:
        if state.get('is_receive_gift', 0):
            raise ValueError('旧版回归礼包已领取')
        items = give_items(user, [{'id': item, 'num': count} for item, count in version['gift']])
        state['is_receive_gift'] = 1
    elif command == 62008:
        submissions = request.get('bp_submit', [])
        if not isinstance(submissions, list) or not submissions:
            raise ValueError('旧版回归 BP 领奖列表为空')
        bp = state.get('bp', {})
        paid = bp.get('is_recharge', 0)
        records = {row['id']: {'is_receive_reward': 0, 'is_receive_recharge_reward': 0, **row}
                   for row in bp.get('bp_assignment', [])}
        rewards, submitted = [], set()
        for entry in submissions:
            if not isinstance(entry, dict):
                raise ValueError('旧版回归 BP 档位或领取类型无效')
            task_id, receive_type = entry.get('id'), entry.get('receive_type')
            task = next((row for row in version['bp'] if row['id'] == task_id), None)
            if type(task_id) is not int or type(receive_type) is not int or not task or receive_type not in (1, 2):
                raise ValueError('旧版回归 BP 档位或领取类型无效')
            if (task_id, receive_type) in submitted:
                raise ValueError('旧版回归 BP 领奖列表重复')
            submitted.add((task_id, receive_type))
            if state.get('acc_num', 0) < task['need'] or (receive_type == 2 and not paid):
                raise ValueError('旧版回归 BP 未达门槛或未购买')
            record = records.setdefault(task_id, {'id': task_id, 'is_receive_reward': 0, 'is_receive_recharge_reward': 0})
            field = 'is_receive_reward' if receive_type == 1 else 'is_receive_recharge_reward'
            if record.get(field, 0):
                raise ValueError('旧版回归 BP 奖励已领取')
            record[field] = 1
            rewards.extend({'id': item, 'num': count} for item, count in task['reward' if receive_type == 1 else 'recharge_reward'])
        items = give_items(user, rewards)
        state['bp'] = {**bp, 'is_recharge': paid, 'bp_assignment': [records[key] for key in sorted(records)]}
    else:
        raise ValueError('未知旧版回归指令')
    return {'result': 0, 'item_list': items}, True


@lru_cache(maxsize=1)
def regression_catalog():
    """从新版回归配置取触发条件、签到、推荐活动和按等级降序排列的找回档位。"""
    return read_client_data('''(function()
        local cfg=require('ReturnCfg')[3001]
        local versions=require('ReturnRecommendCfg')
        local signs=require('SignCfg')
        local supplies=require('ReturnRetrieveCfg')
        local result={level=require('GameSetting').become_return_level.value[1],
            trigger=cfg.trigger_time,retrieve=cfg.return_retrieve_task,signs={},versions={},supplies={}}
        for _,id in ipairs(cfg.sign_id) do
            table.insert(result.signs,{id=id,reward=signs[id].reward})
        end
        for _,id in ipairs(versions.all) do
            table.insert(result.versions,{id=id,activity=versions[id].recommend_activity})
        end
        for _,id in ipairs(supplies.all) do
            local row=supplies[id]
            table.insert(result.supplies,{level=id,daily=row.dundun_supply,challenge=row.challenge_supply})
        end
        table.sort(result.supplies,function(left,right) return left.level>right.level end)
        return result
    end)()''')


@lru_cache(maxsize=None)
def regression_tasks(version: int) -> list[dict]:
    """只加载回归通用任务和存档版本指定的推荐任务，隔离常驻玩法的历史进度。"""
    return read_client_data('''(function()
        local version=require('ReturnRecommendCfg')[__VERSION__]
        local tasks,selected={},{}
        for _,id in ipairs(version.recommend_task) do selected[id]=true end
        local cfg,second=require('AssignmentCfg'),require('AssignmentCfg2')
        for _,id in ipairs(cfg.all) do
            local row=cfg[id] or second[id]
            if row.type==207 or row.type==209 or row.type==210 or (row.type==211 and selected[id]) then
                tasks[#tasks+1]={id=id,type=row.type,activity_id=row.activity_id,need=row.need,
                    condition=row.condition,additional_parameter=row.additional_parameter,reward=row.reward}
            end
        end
        table.sort(tasks,function(left,right) return left.id<right.id end)
        return tasks
    end)()'''.replace('__VERSION__', str(int(version))))


def initialize_regression(user):
    """只刷新已有回归记录, 不再根据登录间隔或签到日期自动生成资格."""
    now = int(time.time())
    legacy = legacy_regression_state(user, now)
    if legacy:
        refresh_legacy_regression(*legacy, now)
    state = user.get('regression')
    if (not isinstance(state, dict) or type(state.get('end_timestamps')) is not int
            or now >= state['end_timestamps']):
        return
    last_day = state.get('last_day')
    if type(last_day) is not int:
        return
    today = business_day(now)
    if today > last_day:
        state['last_day'] = today
        state['sign_days'] = min(state.get('sign_days', 0) + 1, len(regression_catalog()['signs']))


def active_regression(user, now=None):
    """只承认结构有效且尚未过期的 GM 发放资格, 过期记录留作审计."""
    state = user.get('regression')
    current = int(time.time()) if now is None else now
    if (isinstance(state, dict) and type(state.get('end_timestamps')) is int
            and current < state['end_timestamps']):
        return state


def grant_regression_qualification(user: dict, version_id: int, find_time: int,
                                   operator: str, source: str = 'gm', now: int | None = None) -> dict:
    """GM 写入旧版回归资格和非负找回次数, 并保存可核验的发放审计记录."""
    now = int(time.time()) if now is None else now
    if type(version_id) is not int or version_id not in {
            row['id'] for row in regression_catalog()['versions']}:
        raise ValueError('回归版本无效')
    if type(find_time) is not int or not 0 <= find_time <= 0xffffffff:
        raise ValueError('回归找回次数必须是非负整数')
    if not isinstance(operator, str) or not operator.strip():
        raise ValueError('回归发放操作人无效')
    if not isinstance(source, str) or not source.strip():
        raise ValueError('回归发放来源无效')
    level = user.get('level', 0)
    if type(level) is not int or level < 0:
        level = 0
    audit_rows = user.setdefault('regression_grant_audit', [])
    if not isinstance(audit_rows, list):
        raise ValueError('回归发放审计记录无效')
    day = business_day(now)
    duration = regression_catalog()['trigger'][2]
    state = {
        'end_timestamps': (day + duration) * 86400 - (8 - refresh_hour()) * 3600,
        'return_vs_id': version_id,
        'return_level': level,
        'left_day': duration,
        'last_day': day,
        'sign_days': 1,
        'received_sign_list': [],
        'pic_sign': True,
        'find_time': find_time,
    }
    user['regression'] = state
    record = {
        'time': now,
        'uid': user.get('uid'),
        'version_id': version_id,
        'find_time': find_time,
        'operator': operator.strip(),
        'source': source.strip(),
    }
    audit_rows.append(record)
    return dict(record)


def advance_regression_tasks(user, condition, amount, parameter):
    """累计当期事件, 但找回任务 60401 只由 GM 写入的次数驱动, 不自动完成."""
    state = active_regression(user)
    if not state or amount <= 0:
        return False
    retrieve_id = regression_catalog()['retrieve'][0]
    changed = False
    for task in regression_tasks(state['return_vs_id']):
        if task['id'] == retrieve_id:
            continue
        params = task['additional_parameter']
        if task['condition'] != condition or (params and params[0] not in (0, parameter)):
            continue
        entry = user.setdefault('tasks', {}).setdefault(str(task['id']), {'progress': 0, 'complete_flag': 0})
        if not entry['complete_flag'] and entry['progress'] < task['need']:
            entry['progress'] = min(task['need'], entry['progress'] + amount)
            changed = True
    return changed


def modern_regression_pushes(user):
    """依次下发当期签到和抽取状态, 旧档缺少的次数和标记沿用零值."""
    state = active_regression(user)
    if not state:
        return []
    data = {key: state[key] for key in ('end_timestamps', 'return_vs_id', 'return_level',
                                        'left_day', 'received_sign_list', 'pic_sign')}
    data.update(receive_sign_index=state['sign_days'] - len(state['received_sign_list']),
                mul_times=state.get('mul_times', 0), find_time=state.get('find_time', 0),
                open_draw_sign=state.get('open_draw_sign') is True)
    draw = {'other_sign': state.get('other_sign') is True, 'draw_over_sign': state.get('draw_over_sign') is True}
    return [(62011, data), (62019, draw)]


def retrieve_regression_items(user, state):
    """按回归时的等级向下取档，整批发放日常和挑战物资后消耗一次资格。"""
    now = int(time.time())
    if (not isinstance(state, dict) or type(state.get('end_timestamps')) is not int
            or now >= state['end_timestamps']):
        raise ValueError('回归资格无效或已过期')
    remaining = state.get('find_time', 0)
    if type(remaining) is not int or remaining <= 0:
        raise ValueError('剩余找回次数不足')
    level = state.get('return_level')
    for row in regression_catalog()['supplies']:
        if type(level) is int and level >= row['level']:
            rewards = [{'id': item, 'num': count} for item, count in row['daily'] + row['challenge']]
            items = give_items(user, rewards)
            state['find_time'] = remaining - 1
            return items
    raise ValueError('回归等级没有对应的找回档位')


def regression_request(user, command, request):
    """按协议区分两代回归，返回应答与是否需要保存。"""
    if command in (62002, 62004, 62006, 62008):
        return legacy_regression_request(user, command, request)
    if command not in (62012, 62016, 62020):
        raise ValueError('未知回归指令')
    state = active_regression(user)
    if not state:
        return {'result': 3300}, False
    if command == 62020:
        changed = state['pic_sign']
        state['pic_sign'] = False
        return {'result': 0}, changed
    if command == 62016:
        return {'result': 0, 'item_list': retrieve_regression_items(user, state)}, True
    index = request.get('index', 0)
    signs = regression_catalog()['signs']
    if not 1 <= index <= min(state['sign_days'], len(signs)):
        raise ValueError('回归签到尚未解锁')
    entry = signs[index - 1]
    if entry['id'] in state['received_sign_list']:
        raise ValueError('回归签到奖励已领取')
    item, count = entry['reward']
    items = give_items(user, [{'id': item, 'num': count}])
    state['received_sign_list'].append(entry['id'])
    return {'result': 0, 'item_list': items}, True
