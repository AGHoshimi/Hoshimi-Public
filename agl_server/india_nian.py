"""醒岁除夕的本机讨伐轮次、个人封印、卦印和任务进度."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .activity_battle import activity_battle_period, activity_battle_report, activity_battle_team
from .battle_rewards import inventory_currencies, spend_items
from .currency_data import build_currency_balances
from .resident_catalog import resident_rows
from .server_clock import business_day

_ACTIVITY = 222721
_TICKET = 54043
_MAIN_GROUP = 100


@lru_cache(maxsize=1)
def _levels() -> dict:
    """入口编号与实际关卡分开, 同一地图的多轮讨伐不能共用入口."""
    return {row['id']: row for row in resident_rows('IndiaNianCfg') if row['activity_id'] == _ACTIVITY}


@lru_cache(maxsize=1)
def india_nian_catalog() -> tuple[dict, dict]:
    """按轮次区分当期首领与个人挑战关卡, 记录各首领血量上限."""
    rounds, clears = {}, {}
    for row in _levels().values():
        if row['stage_type'] == 0:
            rounds.setdefault(row['round'], {})[row['id']] = row['boss_hp']
        elif row['stage_type'] == 1:
            clears[row['id']] = row['round']
    return rounds, clears


def _period(activities: list[dict], now: int) -> int | None:
    """用有效排期的开始时间隔离各次年兽讨伐."""
    return next((activity_battle_period(row) for row in activities
                 if row['activity_id'] == _ACTIVITY and row['template'] == 272 and row.get('state') == 1
                 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)), None)


def _saved_page(user: dict) -> dict | None:
    """核对完整血量与封印归属, 读取历史任务时不要求原活动仍开放."""
    root = user.get('india_nian')
    state = root.get(str(_ACTIVITY)) if isinstance(root, dict) else None
    if not isinstance(state, dict):
        return None
    rounds, clears = india_nian_catalog()
    number, bosses = state.get('round'), state.get('boss_list')
    if type(number) is not int or number not in rounds or not isinstance(bosses, list):
        return None
    expected = rounds[number]
    if len(bosses) != len(expected):
        return None
    seen, entries = set(), []
    for row in bosses:
        if not isinstance(row, dict):
            return None
        key, hp = row.get('id'), row.get('hp')
        if (type(key) is not int or key not in expected or key in seen
                or type(hp) is not int or not 0 <= hp <= expected[key]):
            return None
        seen.add(key)
        entries.append(dict(id=key, hp=hp))
    history = state.get('clear_id_list', [])
    if (not isinstance(history, list) or any(type(i) is not int or i not in clears or clears[i] > number
                                             for i in history) or len(set(history)) != len(history)):
        return None
    living = {_levels()[entry['id']]['group_id'] for entry in entries if entry['hp']}
    if any(_levels()[key]['group_id'] in living for key in history):
        return None
    return dict(activity_id=_ACTIVITY, round=number, boss_list=entries, clear_id_list=list(history))


def _saved_period(state: dict, period: int) -> int | None:
    """无期次标记的旧档按最后补票日判定, 缺少日期时保留个人记录."""
    if 'period' in state:
        return state['period'] if type(state['period']) is int and state['period'] >= 0 else None
    day = state.get('ticket_day')
    if period and type(day) is int and 0 <= day < business_day(period):
        return 0
    return period


def _damage(state: dict) -> dict | None:
    """旧档的扣血只来自本人, 新档单独记录本轮本人有效伤害."""
    limits = india_nian_catalog()[0][state['round']]
    remaining = {str(row['id']): limits[row['id']] - row['hp'] for row in state['boss_list']}
    damage = state.get('personal_damage', remaining)
    if not isinstance(damage, dict):
        return None
    if any(key not in remaining or type(value) is not int or not 0 <= value <= remaining[key]
           for key, value in damage.items()):
        return None
    return damage.copy()


def _snapshot(user: dict, period: int | None) -> dict | None:
    """按最高已到达轮次汇总同服贡献, 已同步过的公共血量只作上限, 不再累计为个人伤害."""
    from .resident_hodur_rank import rank_accounts
    if period is None:
        return None
    page = _saved_page(user)
    if not page:
        return None
    own = user['india_nian'][str(_ACTIVITY)]
    if _saved_period(own, period) != period or _damage(own) is None:
        return None
    total = {}
    lowest = {}
    for account in rank_accounts(user, False):
        saved = _saved_page(account)
        if not saved or saved['round'] < page['round']:
            continue
        state = account['india_nian'][str(_ACTIVITY)]
        if _saved_period(state, period) != period:
            continue
        damage = _damage(state)
        if damage is None:
            continue
        if saved['round'] > page['round']:
            page.update(round=saved['round'], boss_list=_round(saved['round']))
            total.clear()
            lowest.clear()
        for row in saved['boss_list']:
            key = row['id']
            lowest[key] = min(lowest.get(key, row['hp']), row['hp'])
            total[key] = total.get(key, 0) + damage.get(str(key), 0)
    limits = india_nian_catalog()[0][page['round']]
    for row in page['boss_list']:
        key = row['id']
        row['hp'] = min(lowest[key], max(0, limits[key] - total[key]))
    _next_round(page)
    return page


def _save_page(state: dict, page: dict, period: int, target: int = 0, hit: int = 0) -> None:
    """换轮丢弃上轮贡献, 同轮只记目标实际减少的血量."""
    damage = _damage(state) if state['round'] == page['round'] else {}
    if damage is None:
        raise ValueError('年兽个人贡献无效')
    if hit and _levels()[target]['round'] == page['round']:
        key = str(target)
        damage[key] = damage.get(key, 0) + hit
    state.update(round=page['round'], boss_list=page['boss_list'], period=period, personal_damage=damage)


def _round(number: int) -> list[dict]:
    """按固定编号顺序生成整轮本机目标, 不携带上一轮溢出伤害."""
    rounds, _ = india_nian_catalog()
    return [dict(id=key, hp=hp) for key, hp in sorted(rounds[number].items())]


def _next_round(page: dict) -> None:
    """同轮全部压制后才换轮, 末轮保留零血量供本体封印反复挑战."""
    following = page['round'] + 1
    if following in india_nian_catalog()[0] and not any(row['hp'] for row in page['boss_list']):
        page.update(round=following, boss_list=_round(following))


def refresh_india_nian(user: dict, activities: list[dict], daily: bool = False) -> list[tuple]:
    """首次进入从满血首轮开始, 按业务日自动补五枚至十五枚, 不截断任务超额所得."""
    now = int(time.time())
    period = _period(activities, now)
    if period is None:
        return []
    root = user.setdefault('india_nian', {})
    if not isinstance(root, dict):
        return []
    key = str(_ACTIVITY)
    old = root.get(key)
    old_period = _saved_period(old, period) if isinstance(old, dict) else None
    if key not in root or (old_period is not None and old_period != period):
        root[key] = dict(round=1, boss_list=_round(1), clear_id_list=[], period=period)
        if isinstance(old, dict) and 'ticket_day' in old:
            root[key]['ticket_day'] = old['ticket_day']
    page = _snapshot(user, period)
    if not page:
        return []
    state = root[key]
    day = business_day(now)
    previous = state.get('ticket_day', day - 1)
    if type(previous) is not int or not 0 <= previous <= day:
        return []
    changed = state['round'] != page['round'] or state['boss_list'] != page['boss_list']
    _save_page(state, page, period)
    pushes = []
    if previous < day:
        balance = build_currency_balances(user)[_TICKET]
        if 0 <= balance < 15:
            user.setdefault('currencies', {})[str(_TICKET)] = min(15, balance + (day - previous) * 5)
            if daily:
                pushes.append((15009, inventory_currencies(build_currency_balances(user), user)))
        state['ticket_day'] = day
    if daily and (changed or previous < day):
        pushes.append((76301, page))
    return pushes


def india_nian_seals(user: dict) -> set[int]:
    """预览任务只认已通过的个人封印, 不从讨伐进度推断首通."""
    page = _saved_page(user)
    return {_levels()[key]['group_id'] for key in page['clear_id_list']} if page else set()


def update_india_nian_tasks(user: dict, activities: list[dict]) -> bool:
    """以本体五轮总血量计算削弱百分比, 分身讨伐不能替代本体或个人封印."""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task
    page = _snapshot(user, _period(activities, int(time.time())))
    if not page:
        return False
    levels = _levels()
    main = [row for row in levels.values() if row['group_id'] == _MAIN_GROUP and row['stage_type'] == 0]
    total = sum(row['boss_hp'] for row in main)
    left = sum(row['boss_hp'] for row in main if row['round'] > page['round'])
    left += sum(row['hp'] for row in page['boss_list'] if levels[row['id']]['group_id'] == _MAIN_GROUP)
    sealed = {levels[key]['group_id'] for key in page['clear_id_list']}
    now = int(time.time())
    for task in client_catalog()['tasks']:
        if task['activity_id'] != _ACTIVITY or task['type'] != 3002:
            continue
        entry = user.get('tasks', {}).get(str(task['id']), {})
        if 0 < entry.get('expired_timestamp', 0) <= now:
            continue
        params = task['additional_parameter']
        if task['condition'] == 19001 and params == [_MAIN_GROUP] and total > 0:
            value = (total - left) * 100 // total
        elif task['condition'] == 19002 and len(params) == 1:
            value = int(params[0] in sealed)
        else:
            continue
        if value > 0:
            advance_activity_task(user.setdefault('tasks', {}), task['id'], min(value, task['need']))
    return True


def _target(user: dict, common: dict, period: int, settling: bool = False) -> tuple[dict, dict, list[int]]:
    """讨伐限本轮存活首领, 封印限已压制目标, 仅本体封印可重玩."""
    page = _snapshot(user, period)
    level = _levels().get(common['dest'])
    if (not page or not level or common.get('activity_id') != _ACTIVITY or level['round'] > page['round']
            or level.get('extra_cost') != [_TICKET, 1]):
        raise ValueError('年兽活动或目标无效')
    living = any(row['hp'] and _levels()[row['id']]['group_id'] == level['group_id'] for row in page['boss_list'])
    if level['stage_type'] == 0:
        if not settling and (level['round'] != page['round'] or not living):
            raise ValueError('年兽讨伐目标已变化')
    elif (level['stage_type'] != 1 or living
          or level['group_id'] != _MAIN_GROUP and level['id'] in page['clear_id_list']):
        raise ValueError('年兽封印未开放或已完成')
    team = activity_battle_team(common, [])
    if any(row.get('owner_id', 0) not in (0, user['uid']) for row in common['hero_list'] if row['hero_id']):
        raise ValueError('年兽需要本人角色')
    return page, level, [member.hero for member in team]


def prepare_india_nian_battle(user: dict, common: dict) -> tuple[int, int]:
    """每次进入均在开战副本扣一枚卦印, 普通关卡费用不再重复结算."""
    period = _period(build_available_activities(), int(time.time()))
    if period is None:
        raise ValueError('年兽活动未开放')
    _, level, _ = _target(user, common, period)
    spend_items(user, [dict(id=_TICKET, num=1)])
    return level['stage_id'], period


def settle_india_nian_battle(user: dict, battle: dict, won: bool, info: dict) -> list[tuple]:
    """胜利按本人战报伤害压制当前目标或登记封印, 先同步轮次或完整封印列表."""
    period = _period(build_available_activities(), int(time.time()))
    if (period is None or period != battle.get('india_nian_period', period)
            or period and battle.get('started', 0) < period):
        raise ValueError('年兽活动期次已变化')
    page, level, team = _target(user, battle['common'], period, settling=True)
    if battle['config']['id'] != level['stage_id']:
        raise ValueError('年兽关卡不匹配')
    if not won:
        return []
    state = user['india_nian'][str(_ACTIVITY)]
    if level['stage_type'] == 1:
        _save_page(state, page, period)
        history = page['clear_id_list']
        if level['id'] not in history:
            history.append(level['id'])
            state['clear_id_list'] = history
        return [(76305, dict(activity_id=_ACTIVITY, clear_id_list=history))]
    _, damage = activity_battle_report(info, team)
    if damage <= 0:
        raise ValueError('年兽讨伐缺少有效伤害')
    hit = 0
    for row in page['boss_list']:
        if row['id'] == level['id']:
            hit = min(row['hp'], damage)
            row['hp'] -= hit
    _next_round(page)
    _save_page(state, page, period, level['id'], hit)
    return [(76303, dict(result=0, activity_id=_ACTIVITY, round=page['round'], boss_list=page['boss_list']))]


def india_nian_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录下发 76301, 包含查询响应所没有的个人挑战记录."""
    page = _snapshot(user, _period(activities, int(time.time())))
    return [(76301, page)] if page else []


def india_nian_query(user: dict, request: dict) -> dict:
    """查询只返回轮次和首领血量, 未开放、未登录或记录损坏时明确拒绝."""
    activity = request.get('activity_id', 0)
    page = None
    if activity == _ACTIVITY and user:
        page = _snapshot(user, _period(build_available_activities(), int(time.time())))
    if not page:
        return dict(result=1, activity_id=activity, round=0, boss_list=[])
    return dict(result=0, activity_id=activity, round=page['round'], boss_list=page['boss_list'])
