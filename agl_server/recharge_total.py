"""累计和限时充值领奖, 只读取存档资格, 不创建订单或充值进度."""

from functools import lru_cache

from .battle_rewards import inventory_pushes
from .big_month_card import big_month_card_pushes, big_month_card_request
from .gameplay_protocol import read_client_data
from .item_catalog import give_items, item_catalog
from .loadout_storage import servant_data
from .profile_likes import profile_snapshot


@lru_cache(maxsize=2)
def _catalog(limited: bool) -> dict[int, dict]:
    """累计档保留完整展示奖励和跨版补领差额, 限时档使用独立配置."""
    name = 'VersionRechargeCfg' if limited else 'TotalRechargeCfg'
    rows = read_client_data("""(function()
        local result={}
        local cfg=require('%s')
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            local group=cfg.get_id_list_by_num and cfg.get_id_list_by_num[row.num]
            result[#result+1]={id=id,num=row.num,version=row.version,reward=row.reward,
                full=row.reward_show or row.reward,latest=group and group[#group] or id}
        end
        return result
    end)()""" % name)
    return {row['id']: row for row in rows}


def _state(user: dict, limited: bool) -> tuple[int, int, list[int]]:
    """校验独立的充值快照, 无法确认领取历史时禁止发奖."""
    if limited:
        amount = user.get('time_limit_recharge_num', 0)
        version = user.get('now_time_limit_version', 0)
        ids = user.get('receive_time_limit_recharge_list', [])
    else:
        amount = user.get('total_recharge_num', user.get('recharge_total_num', 0))
        version = user.get('total_recharge_version', 1)
        ids = user.get('receive_total_recharge_list', [])
    if any(type(n) is not int or not 0 <= n <= 0xffffffff for n in (amount, version)):
        raise ValueError('充值数或版本无效')
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        raise ValueError('充值历史无效')
    if not amount and not ids and version == (0 if limited else 1):
        return amount, version, []
    catalog = _catalog(limited)
    if not any(row['version'] == version for row in catalog.values()):
        raise ValueError('充值版本未知')
    seen, received = set(), []
    for key in ids:
        row = catalog.get(key)
        if (not row or row['num'] > amount or row['num'] in seen or row['version'] > version
                or limited and row['version'] != version):
            raise ValueError('充值历史与版本或门槛不符')
        seen.add(row['num'])
        latest = row['latest']
        received.append(latest if not limited and catalog[latest]['version'] == version else key)
    return amount, version, received


def total_recharge_push(user: dict) -> dict:
    """登录分别恢复两套进度, 单侧损坏只隐藏该侧资格, 不覆盖原档."""
    try:
        total, version, received = _state(user, False)
    except ValueError:
        total, version, received = 0, 1, []
    try:
        timed, period, claimed = _state(user, True)
    except ValueError:
        timed, period, claimed = 0, 0, []
    return {'total_recharge_num': total, 'total_recharge_version': version,
            'receive_total_recharge_list': received, 'time_limit_recharge_num': timed,
            'now_time_limit_version': period, 'receive_time_limit_recharge_list': claimed}


def is_version_recharge(request: dict) -> bool:
    """含限时档位的请求不得流入旧版百宝囊补领."""
    return any(key in _catalog(True) for key in request['id_list'])


def total_recharge_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """整批校验同一版本的门槛, 旧版弹窗仅补发全部已领档的新增部分."""
    limited = command == 34118
    if limited and not is_version_recharge(request):
        response = big_month_card_request(user, command, request)
        return response, inventory_pushes(user) + big_month_card_pushes(user)
    amount, version, received = _state(user, limited)
    ids = request['id_list']
    if not amount or not ids or len(set(ids)) != len(ids):
        raise ValueError('充值资格不足或编号重复')
    catalog = _catalog(limited)
    pending = [] if limited else [catalog[key]['latest'] for key in received
                                  if catalog[key]['latest'] != key]
    upgrade = bool(pending) and set(pending) == set(ids)
    seen = {catalog[key]['num'] for key in received}
    rewards = []
    for key in ids:
        row = catalog.get(key)
        if not row or row['num'] > amount:
            raise ValueError('充值奖励未达成')
        if not upgrade:
            if row['num'] in seen or (limited or pending) and row['version'] != version:
                raise ValueError('充值档位已领取或版本错误')
            if not limited and (row['version'] < version or row['version'] != catalog[ids[0]]['version']):
                raise ValueError('累计充值档位版本冲突')
            seen.add(row['num'])
        pairs = row['reward'] if upgrade else row['full']
        rewards.extend({'id': item, 'num': count} for item, count in pairs)
    gains = give_items(user, rewards)
    field = 'receive_time_limit_recharge_list' if limited else 'receive_total_recharge_list'
    history = [catalog[key]['latest'] for key in received] if upgrade else received + ids
    user[field] = history
    if not limited:
        user['total_recharge_version'] = catalog[ids[0]]['version']
    pushes = inventory_pushes(user)
    kinds = {item_catalog()[item['id']]['type'] for item in gains}
    if 9 in kinds:
        pushes.append((46011, servant_data(user)))
    if kinds.intersection((11, 12, 23, 26)):
        pushes.append((32009, profile_snapshot(user)))
    return {'result': 0, field: history, 'reward_list': gains}, pushes
