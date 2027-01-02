"""热音舞步的试用队伍、每日票券上限和通关任务."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .server_clock import business_day


@lru_cache(maxsize=1)
def swimsuit_battle_catalog() -> dict:
    """从角色子活动读取两个难度和锁定模板, 任务保留角色与难度双条件."""
    return read_client_data('''(function() local r={entries={},tasks={}}
        local info=require('SwimsuitBattleInfoCfg');local heroes=require('SwimsuitBattleHeroCfg');local stages=require('BattleSwimsuitCfg')
        for _,id in ipairs(heroes.all) do local h=heroes[id];local main=info[h.activity_id]
            for _,stage in ipairs(h.stage_id) do r.entries[#r.entries+1]={parent=h.activity_id,child=id,stage=stage,
                hero=h.hero_id,trial=h.standard_hero_id,subtype=stages[stage].sub_type,ticket=main.voting_ticket_id,limit=main.voting_ticket_limit} end
        end
        local tasks=require('AssignmentCfg');for _,id in ipairs(tasks.all) do local t=tasks[id]
            if t and info[t.activity_id] and (t.condition==51311 or t.condition==51312) then local p=t.additional_parameter
                r.tasks[#r.tasks+1]={id=id,activity=t.activity_id,hero=t.condition==51311 and p[1] or 0,
                    subtype=t.condition==51311 and p[2] or p[1],need=t.need} end
        end;return r end)()''')


def _ticket_state(user: dict, limit: int) -> dict:
    """查询不改档, 新业务日恢复额度, 时间回拨不能再次获得额度."""
    current = business_day(int(time.time()))
    saved = user.get('swimsuit_battle', {})
    if (not isinstance(saved, dict) or type(saved.get('day', current)) is not int
            or saved.get('day', current) < 0 or type(saved.get('ticket_num', 0)) is not int
            or not 0 <= saved.get('ticket_num', 0) <= limit):
        raise ValueError('热音舞步票券记录无效')
    return {**saved, 'day': max(current, saved.get('day', current)),
            'ticket_num': 0 if current > saved.get('day', current) else saved.get('ticket_num', 0)}


def reserve_swimsuit_tickets(user: dict, limit: int, requested: int) -> int:
    """从共享每日额度预留票券, 返回实际可发放数量并更新账本."""
    if type(requested) is not int or requested < 0:
        raise ValueError('泳装投票券数量无效')
    state = _ticket_state(user, limit)
    amount = min(requested, limit - state['ticket_num'])
    state['ticket_num'] += amount
    user['swimsuit_battle'] = state
    return amount


def prepare_swimsuit_battle(user: dict, common: dict) -> dict:
    """仅允许开放角色子活动中锁定的首位试用角色, 不依赖账号角色拥有."""
    row = next((r for r in swimsuit_battle_catalog()['entries'] if r['child'] == common.get('activity_id')
                and r['stage'] == common.get('dest')), None)
    if row is None or common.get('type') != 71:
        raise ValueError('热音舞步活动或关卡不匹配')
    now = int(time.time())
    opened = {r['activity_id'] for r in build_available_activities() if r.get('state', 1) == 1
              and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}
    if row['parent'] not in opened or row['child'] not in opened:
        raise ValueError('热音舞步活动未开放')
    if (common.get('battle_times') or 1) != 1:
        raise ValueError('热音舞步不支持多倍')
    heroes = common.get('hero_list')
    if (not isinstance(heroes, list) or not 1 <= len(heroes) <= 3
            or any(not isinstance(h, dict) for h in heroes)
            or heroes[0].get('hero_type') != 2 or heroes[0].get('hero_id') != row['trial']
            or any(h.get('hero_id', 0) != 0 for h in heroes[1:])):
        raise ValueError('热音舞步队伍不符合试用规则')
    _ticket_state(user, row['limit'])
    return row


def validate_swimsuit_battle(user: dict, battle: dict) -> dict:
    """重放前也检查活动及地图, 拒绝误用旧打地鼠类型的战斗快照."""
    row = prepare_swimsuit_battle(user, battle['common'])
    if battle['config'].get('id') != row['stage']:
        raise ValueError('热音舞步战斗快照不匹配')
    return row


def limit_swimsuit_rewards(user: dict, battle: dict, rewards: list[dict]) -> list[dict]:
    """先按每日剩余额度裁剪实际票券掉落, 再与奖励一起持久化."""
    row = validate_swimsuit_battle(user, battle)
    result = []
    for reward in rewards:
        amount = reward['num']
        if reward['id'] == row['ticket']:
            amount = reserve_swimsuit_tickets(user, row['limit'], amount)
        if amount > 0:
            result.append({**reward, 'num': amount})
    return result


def complete_swimsuit_tasks(user: dict, battle: dict) -> None:
    """胜利只推进匹配难度与角色的任务, 周任务由共用周期刷新重置."""
    row = validate_swimsuit_battle(user, battle)
    tasks = user.setdefault('tasks', {})
    for task in swimsuit_battle_catalog()['tasks']:
        if (task['activity'] != row['parent'] or task['subtype'] != row['subtype']
                or task['hero'] not in (0, row['hero'])):
            continue
        saved = tasks.setdefault(str(task['id']), {'progress': 0, 'complete_flag': 0})
        if not saved.get('complete_flag'):
            saved['progress'] = min(saved.get('progress', 0) + 1, task['need'])


def swimsuit_battle_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """用 65511 恢复当日已获票数, 不生成投票赛程或全服排名."""
    now = int(time.time())
    opened = {r['activity_id'] for r in activities if r.get('state', 1) == 1
              and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}
    for row in swimsuit_battle_catalog()['entries']:
        if row['parent'] in opened:
            return [(65511, {'day_vote_ticket_num': _ticket_state(user, row['limit'])['ticket_num']})]
    return []
