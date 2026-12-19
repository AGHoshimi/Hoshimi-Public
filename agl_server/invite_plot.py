"""笹波皇城邀约的剧情、每日次数与限时探测券。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, inventory_pushes
from .gameplay_protocol import read_client_data
from .server_clock import business_day

_ACTIVITY = 202421


@lru_cache(maxsize=1)
def _catalog() -> tuple[int, dict, dict]:
    """按角色和阶段汇总剧情与票券配置，发奖与最后阅读哪段剧情无关。"""
    data = read_client_data("""(function()
        local cfg=require('ActivityInviteCfg')
        local result={limit=require('GameSetting').activity_invite_daily_opportunities.value[1],plots={}}
        for _,id in ipairs(cfg.get_id_list_by_activity_id[202421] or {}) do
            local plot=cfg[id]
            local row={id=id,hero=plot.hero_id,stage=plot.stage}
            for _,pair in ipairs(plot.reward_list) do
                local item=require('ItemCfg')[pair[1]]
                assert(item.sub_type==1702 and item.param[1]==58 and pair[2]==1 and not row.ticket)
                row.ticket=true
            end
            result.plots[#result.plots+1]=row
        end
        return result
    end)()""")
    plots, stages = {}, {}
    for row in data['plots']:
        key = row['hero'], row['stage']
        plots[row['id']] = key
        stage = stages.setdefault(key, {'ids': set(), 'ticket': False})
        stage['ids'].add(row['id'])
        stage['ticket'] |= row.get('ticket', False)
    return data['limit'], plots, stages


def _open(activities: list[dict]) -> bool:
    """同时核对邀约活动编号、模板、状态与开放窗口。"""
    now = int(time.time())
    return any(row['activity_id'] == _ACTIVITY and row.get('template') == 242
               and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def refresh_invite_day(user: dict, day: int) -> None:
    """业务日切换时清理尚未消费的邀约券，保留其他来源的余额与已读剧情。"""
    state = user.get('invite_plot')
    if not isinstance(state, dict) or type(state.get('day')) is not int or state['day'] >= day:
        return
    tickets = state.get('tickets')
    used = state.get('used')
    if type(used) is not int or type(tickets) is not int or not 0 <= tickets <= used <= _catalog()[0]:
        return
    if tickets:
        balances = user.get('currencies', {})
        if type(balances.get('58')) is not int or balances['58'] < tickets:
            return
        balances['58'] -= tickets
    state.update(day=day, used=0, tickets=0)


def spend_invite_tickets(user: dict, amount: int) -> None:
    """消费 58 号券时优先核销本日限时份额。"""
    state = user.get('invite_plot')
    if isinstance(state, dict) and type(state.get('tickets')) is int and state['tickets'] > 0:
        state['tickets'] = max(0, state['tickets'] - amount)


def _state(user: dict) -> dict:
    """恢复本期阅读顺序，拒绝重复、未知剧情与非法次数。"""
    limit, plots, _ = _catalog()
    day = business_day(int(time.time()))
    state = user.get('invite_plot', {'day': day, 'used': 0, 'tickets': 0, 'plots': []})
    if (not isinstance(state, dict) or state.get('day') != day
            or type(state.get('used')) is not int or type(state.get('tickets')) is not int
            or not 0 <= state['tickets'] <= state['used'] <= limit):
        raise ValueError('邀约次数无效')
    read = state.get('plots')
    if (not isinstance(read, list) or any(type(plot) is not int or plot not in plots for plot in read)
            or len(read) != len(set(read))):
        raise ValueError('邀约剧情存档无效')
    return state


def invite_plot_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """开放时恢复可用次数和已读剧情，异常活动存档不阻断登录。"""
    if not _open(activities):
        return []
    try:
        state = _state(user)
    except ValueError:
        return []
    return [(76201, {'activity_id': _ACTIVITY, 'invite_times': _catalog()[0] - state['used'],
                     'invite_list': state['plots']})]


def invite_plot_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """序章免费，后续按阶段解锁，读完同一阶段全部剧情才发一次券。"""
    if command != 76202 or request['activity_id'] != _ACTIVITY or not _open(build_available_activities()):
        raise ValueError('邀约活动未开放')
    state = _state(user)
    limit, plots, stages = _catalog()
    plot = request['plot_id']
    read = set(state['plots'])
    if plot not in plots or plot in read or state['used'] >= limit:
        raise ValueError('邀约剧情无效、已读或次数不足')
    hero, stage = plots[plot]
    if stage and not stages[hero, stage - 1]['ids'] <= read:
        raise ValueError('前置邀约剧情未完成')
    state['plots'].append(plot)
    user['invite_plot'] = state
    if stage:
        state['used'] += 1
    group = stages[hero, stage]
    pushes = []
    if group['ticket'] and group['ids'] <= read | {plot}:
        grant_rewards(user, [{'id': 58, 'num': 1}])
        state['tickets'] += 1
        pushes = inventory_pushes(user)
    return {'result': 0}, pushes
