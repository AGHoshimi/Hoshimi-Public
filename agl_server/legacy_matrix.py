"""旧版多维变量的终端, 信标及已有积分奖励. 不复用新版多维变量进度."""

from functools import lru_cache
import time

from .battle_rewards import grant_rewards, inventory_pushes
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """加载终端经验阈值, 各级费用, 积分和信标条件."""
    rows = read_client_data("""(function()
    local result={levels={},gifts={},ranks={},beacons={}}
    local levels=require('MatrixTerminalLevelCfg')
    for _,id in ipairs(levels.all) do
        local r=levels[id]
        table.insert(result.levels,{id=id,exp=r.exp,points=r.point})
    end
    local gifts=require('MatrixTerminalGiftCfg')
    for _,id in ipairs(gifts.all) do
        local r=gifts[id]
        table.insert(result.gifts,{id=id,level=r.limit_level,parent=r.pre_id,cost=r.cost})
    end
    local ranks=require('MatrixPointRankCfg')
    for _,id in ipairs(ranks.all) do
        table.insert(result.ranks,{id=id,points=ranks[id].point})
    end
    local beacons=require('MatrixBeaconCfg')
    for _,id in ipairs(beacons.all) do
        local key=beacons[id].new_condition
        local r=key~=0 and require('ConditionCfg')[key]
        table.insert(result.beacons,{id=id,kind=r and r.type or 0,need=r and r.params[1] or 0})
    end
    return result
end)()""")
    return {key: {row['id']: row for row in group} for key, group in rows.items()}


def _rewards(state: dict, now: int) -> list:
    """仅恢复有效期内的服务端奖励清单, 任何异常均停用整批, 不推测奖励."""
    start, stop = state.get('start_time'), state.get('stop_time')
    if type(start) is not int or type(stop) is not int or not 0 <= start <= now < stop:
        return []
    rows = state.get('point_reward_list', [])
    if not isinstance(rows, list):
        return []
    seen = set()
    for r in rows:
        if not isinstance(r, dict) or any(type(r.get(k)) is not int for k in ('rank', 'is_got_reward', 'need_level')):
            return []
        if (r['rank'] in seen or r['rank'] not in _catalog()['ranks'] or r['is_got_reward'] not in (0, 1)
                or not 0 <= r['need_level'] <= len(_catalog()['levels'])
                or not isinstance(r.get('item_list'), list) or not r['item_list']):
            return []
        for item in r['item_list']:
            if not isinstance(item, dict) or any(type(item.get(k)) is not int or not 0 < item[k] < 1 << 32
                                                 for k in ('item_id', 'item_num')):
                return []
        seen.add(r['rank'])
    return rows


def _page(state: dict, rewards: list) -> tuple:
    """按 p48 专用物品字段投影旧版未开局页面, 只发送协议字段."""
    rows = [dict(rank=r['rank'], need_level=r['need_level'], is_got_reward=r['is_got_reward'],
                 item_list=[dict(item_id=i['item_id'], item_num=i['item_num']) for i in r['item_list']])
            for r in rewards]
    return 48003, {'user_matrix': dict(game_state=1, point_reward_list=rows,
        terminal={'gift_list': state.get('gift_list', [])},
        unlocked_beacon_id_list=state.get('unlocked_beacon_id_list', []))}


def legacy_matrix_pushes(user: dict) -> list:
    """只为已保存旧版进度且未开局的账号恢复终端和信标."""
    state = user.get('matrix_legacy')
    if not isinstance(state, dict) or state.get('game_state', 1) != 1:
        return []
    return [_page(state, _rewards(state, int(time.time())))]


def _gifts(rows: list, terminal: dict) -> list:
    """整套替换天赋, 先核对所有等级, 再按整套选择校验前置和总费用."""
    chosen = {r['id']: r['level'] for r in rows}
    if len(chosen) != len(rows):
        raise ValueError('多维终端天赋重复')
    cost = 0
    for key, level in chosen.items():
        rule = _catalog()['gifts'].get(key)
        if (not rule or not 1 <= level <= len(rule['cost']) or rule['level'] > terminal['id']
                or rule['parent'] and rule['parent'] not in chosen):
            raise ValueError('多维终端天赋等级或前置条件无效')
        cost += sum(rule['cost'][:level])
    if cost > terminal['points']:
        raise ValueError('多维终端点数不足')
    return [dict(id=key, level=chosen[key]) for key in sorted(chosen)]


def legacy_matrix_request(user: dict, command: int, req: dict) -> tuple:
    """检查旧版终端等级, 信标条件和积分奖励, 与库存及领奖标记一起提交."""
    state = user.setdefault('matrix_legacy', {})
    if not isinstance(state, dict) or state.get('game_state', 1) != 1:
        raise ValueError('当前旧版多维变量进度不支持修改')
    cfg = _catalog()
    balances = build_currency_balances(user)
    terminal = max((row for row in cfg['levels'].values() if row['exp'] <= max(0, balances[34])),
                   key=lambda r: r['exp'])
    rows = _rewards(state, int(time.time()))
    after = []
    if command == 48022:
        state['gift_list'] = _gifts(req['gift_list'], terminal)
    elif command == 48018:
        key = req['beacon_id']
        rule = cfg['beacons'].get(key)
        unlocked = state.setdefault('unlocked_beacon_id_list', [])
        progress = {0: 0, 2003: state.get('success_times', 0), 2004: state.get('hard_success_times', 0),
                    2005: terminal['id']}
        value = progress.get(rule['kind']) if rule else None
        if type(value) is not int or value < rule['need'] or key in unlocked:
            raise ValueError('多维信标条件不足或已解锁')
        unlocked.append(key)
    elif command in (48014, 48016):
        ids = [req['rank']] if command == 48014 else req['rank_list']
        by_rank = {r['rank']: r for r in rows}
        if (not ids or len(set(ids)) != len(ids) or any(
                i not in by_rank or by_rank[i]['is_got_reward'] or by_rank[i]['need_level'] > terminal['id']
                or cfg['ranks'][i]['points'] > balances[29] for i in ids)):
            raise ValueError('旧版多维变量积分奖励无效或已领取')
        gains = [dict(id=item['item_id'], num=item['item_num']) for i in ids for item in by_rank[i]['item_list']]
        grant_rewards(user, gains)
        for i in ids:
            by_rank[i]['is_got_reward'] = 1
        after = inventory_pushes(user)
    else:
        raise ValueError('未知旧版多维变量请求')
    return {'result': 0}, [_page(state, rows)], after
