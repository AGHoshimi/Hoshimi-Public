"""醒岁除夕的本机讨伐轮次、个人封印、卦印和任务进度."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .activity_battle import activity_battle_report, activity_battle_team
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


def _open(activities: list[dict], now: int) -> bool:
    """只在年兽专属模板的有效窗口内建立和更新本机轮次."""
    return any(row['activity_id'] == _ACTIVITY and row['template'] == 272 and row.get('state') == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _snapshot(user: dict, activities: list[dict] | None = None) -> dict | None:
    """核对完整血量与封印归属, 读取历史任务时不要求原活动仍开放."""
    root = user.get('india_nian')
    state = root.get(str(_ACTIVITY)) if isinstance(root, dict) else None
    if not isinstance(state, dict):
        return None
    if activities is not None and not _open(activities, int(time.time())):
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
    if not _open(activities, now):
        return []
    root = user.setdefault('india_nian', {})
    if not isinstance(root, dict):
        return []
    key = str(_ACTIVITY)
    if key not in root:
        root[key] = dict(round=1, boss_list=_round(1), clear_id_list=[])
    page = _snapshot(user)
    if not page:
        return []
    state = root[key]
    day = business_day(now)
    previous = state.get('ticket_day', day - 1)
    if type(previous) is not int or not 0 <= previous <= day:
        return []
    _next_round(page)
    changed = state['round'] != page['round']
    if changed:
        state.update(round=page['round'], boss_list=page['boss_list'])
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
    page = _snapshot(user)
    return {_levels()[key]['group_id'] for key in page['clear_id_list']} if page else set()


def update_india_nian_tasks(user: dict, activities: list[dict]) -> bool:
    """以本体五轮总血量计算削弱百分比, 分身讨伐不能替代本体或个人封印."""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task
    page = _snapshot(user, activities)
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


def _target(user: dict, common: dict) -> tuple[dict, dict, list[int]]:
    """讨伐限本轮存活首领, 封印限已压制目标, 仅本体封印可重玩."""
    page = _snapshot(user, build_available_activities())
    level = _levels().get(common['dest'])
    if (not page or not level or common.get('activity_id') != _ACTIVITY or level['round'] > page['round']
            or level.get('extra_cost') != [_TICKET, 1]):
        raise ValueError('年兽活动或目标无效')
    living = any(row['hp'] and _levels()[row['id']]['group_id'] == level['group_id'] for row in page['boss_list'])
    if level['stage_type'] == 0:
        if level['round'] != page['round'] or not living:
            raise ValueError('年兽讨伐目标已变化')
    elif (level['stage_type'] != 1 or living
          or level['group_id'] != _MAIN_GROUP and level['id'] in page['clear_id_list']):
        raise ValueError('年兽封印未开放或已完成')
    team = activity_battle_team(common, [])
    if any(row.get('owner_id', 0) not in (0, user['uid']) for row in common['hero_list'] if row['hero_id']):
        raise ValueError('年兽需要本人角色')
    return page, level, [member.hero for member in team]


def prepare_india_nian_battle(user: dict, common: dict) -> int:
    """每次进入均在开战副本扣一枚卦印, 普通关卡费用不再重复结算."""
    _, level, _ = _target(user, common)
    spend_items(user, [dict(id=_TICKET, num=1)])
    return level['stage_id']


def settle_india_nian_battle(user: dict, battle: dict, won: bool, info: dict) -> list[tuple]:
    """胜利按本人战报伤害压制当前目标或登记封印, 先同步轮次或完整封印列表."""
    page, level, team = _target(user, battle['common'])
    if battle['config']['id'] != level['stage_id']:
        raise ValueError('年兽关卡不匹配')
    if not won:
        return []
    state = user['india_nian'][str(_ACTIVITY)]
    if level['stage_type'] == 1:
        history = page['clear_id_list']
        if level['id'] not in history:
            history.append(level['id'])
            state['clear_id_list'] = history
        return [(76305, dict(activity_id=_ACTIVITY, clear_id_list=history))]
    _, damage = activity_battle_report(info, team)
    if damage <= 0:
        raise ValueError('年兽讨伐缺少有效伤害')
    for row in page['boss_list']:
        if row['id'] == level['id']:
            row['hp'] = max(0, row['hp'] - damage)
    _next_round(page)
    state.update(round=page['round'], boss_list=page['boss_list'])
    return [(76303, dict(result=0, activity_id=_ACTIVITY, round=page['round'], boss_list=page['boss_list']))]


def india_nian_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录下发 76301, 包含查询响应所没有的个人挑战记录."""
    page = _snapshot(user, activities)
    return [(76301, page)] if page else []


def india_nian_query(user: dict, request: dict) -> dict:
    """查询只返回轮次和首领血量, 未开放、未登录或记录损坏时明确拒绝."""
    activity = request.get('activity_id', 0)
    page = _snapshot(user, build_available_activities()) if activity == _ACTIVITY and user else None
    if not page:
        return dict(result=1, activity_id=activity, round=0, boss_list=[])
    return dict(result=0, activity_id=activity, round=page['round'], boss_list=page['boss_list'])
