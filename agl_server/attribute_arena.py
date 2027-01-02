"""属性擂台的每日轮次、战报计分、队伍锁定与重置."""

from functools import lru_cache
import time

from .activity_battle import activity_battle_hero, activity_battle_millis, activity_battle_team
from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .resident_catalog import resident_rows
from .server_clock import business_day

_ARENA_BLOCKS = ((212551, 7), (242551, 14), (302551, 14), (3825501, 21))
_ARENA_CYCLE_DAYS = sum(days for _, days in _ARENA_BLOCKS)


@lru_cache(maxsize=1)
def attribute_arena_catalog() -> dict:
    """按活动和轮次保留擂台顺序、实际关卡和试用名单."""
    arenas = {row['id']: row for row in resident_rows('ActivityAttributeArenaCfg')}
    rounds = {}
    for row in resident_rows('ActivityAttributeArenaRoundCfg'):
        activity = row['activity_id']
        rounds[activity, row['round']] = {
            key: arenas[key] for key in row['arena_id_list']
            if arenas[key]['activity_id'] == activity
        }
    return rounds


def _uint(value) -> bool:
    """只接受协议范围内的整数, 排除布尔值."""
    return type(value) is int and 0 <= value <= 0xffffffff


def _arena_cycle(now: int) -> tuple[int, int, int]:
    """按项目周一锚点依次运行 7/14/14/21 天档位, 每业务日推进一轮."""
    from .activity_periods import DEFAULT_ANCHOR

    day = max(0, (now - DEFAULT_ANCHOR) // 86400)
    position = day % _ARENA_CYCLE_DAYS
    offset = 0
    for activity, days in _ARENA_BLOCKS:
        if position < offset + days:
            return activity, position - offset + 1, day
        offset += days
    raise ValueError('属性擂台周期无效')


def _arena_page(user: dict, schedule: dict) -> dict | None:
    """按本地业务日周期投影当前轮, 查询不写盘, 旧周期状态隔离."""
    activity = schedule['activity_id']
    current_activity, number, day = _arena_cycle(int(time.time()))
    if activity != current_activity:
        return None
    saved = user.get('attribute_arena', {})
    if not isinstance(saved, dict):
        return None
    state = saved.get(str(activity), {})
    games = attribute_arena_catalog().get((activity, number))
    if not games:
        return None
    if not isinstance(state, dict):
        state = {}
    active_state = state.get('cycle_day') == day and state.get('rounds') == number
    if not active_state:
        rows = [dict(id=key, index=index, score=0, team_list=[]) for index, key in enumerate(games, 1)]
        return dict(activity_id=activity, rounds=number, arena_list=rows)
    if not _uint(state.get('revision', 0)):
        return None
    expected = attribute_arena_catalog().get((activity, number))
    rows = state.get('arena_list')
    if not expected or not isinstance(rows, list) or len(rows) != len(expected):
        return None
    ids, indexes = set(), set()
    for row in rows:
        if not isinstance(row, dict) or not _uint(row.get('score')):
            return None
        key, index, team = row.get('id'), row.get('index'), row.get('team_list')
        if (not _uint(key) or key not in expected or key in ids or not _uint(index)
                or index in indexes or not isinstance(team, list)):
            return None
        ids.add(key)
        indexes.add(index)
        for member in team:
            if not isinstance(member, dict):
                return None
            hero, kind = member.get('hero_id'), member.get('hero_type')
            if (not _uint(hero) or not hero or not _uint(kind) or kind not in (1, 2)
                    or kind == 2 and hero not in expected[key]['trial_hero_list']):
                return None
    return dict(activity_id=activity, rounds=state['rounds'], arena_list=rows)


def _open(row: dict, now: int) -> bool:
    """仅投影本地周期选中的属性擂台主活动."""
    activity, _, _ = _arena_cycle(now)
    return row['template'] == 255 and row.get('state', 1) == 1 and row['activity_id'] == activity


def attribute_arena_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录下发当前轮的擂台, 固定排期未开始或结束后不显示."""
    now = int(time.time())
    return [(72301, page) for row in activities if _open(row, now)
            and (page := _arena_page(user, row))]


def _active_arena(user: dict, activity: int) -> dict:
    """战斗和重置共用开放窗口与当前轮次校验."""
    now = int(time.time())
    for row in build_available_activities():
        if row['activity_id'] == activity and _open(row, now):
            page = _arena_page(user, row)
            if page:
                return page
    raise ValueError('属性擂台未开放或轮次无效')


def _arena_entry(user: dict, common: dict) -> tuple:
    """将客户端擂台编号映射到当前轮的关卡, 区分真实轮次和重置序号."""
    activity, key = common['activity_id'], common['dest']
    page = _active_arena(user, activity)
    rules = attribute_arena_catalog()[activity, page['rounds']]
    if key not in rules:
        raise ValueError('擂台不属于当前轮次')
    saved = user.get('attribute_arena', {}).get(str(activity), {})
    if not isinstance(saved, dict):
        saved = {}
    _, _, day = _arena_cycle(int(time.time()))
    revision = saved.get('revision', 0) if saved.get('cycle_day') == day and saved.get('rounds') == page['rounds'] else 0
    return page, rules, revision


def _arena_team(common: dict, page: dict, rules: dict) -> list:
    """已计分擂台必须先重置, 其余擂台锁定的自有及试用角色不能再次上阵."""
    key = common['dest']
    team = activity_battle_team(common, rules[key]['trial_hero_list'])
    identities = {member.hero for member in team}
    for row in page['arena_list']:
        if row['id'] == key and (row['score'] or row['team_list']):
            raise ValueError('已通关擂台须先重置')
        trials = rules[row['id']]['trial_hero_list']
        if any(activity_battle_hero(member['hero_id'], member['hero_type'], trials) in identities
               for member in row['team_list']):
            raise ValueError('修正者已在其他擂台锁定')
    return team


def prepare_attribute_arena(user: dict, common: dict) -> tuple[int, int, int]:
    """校验出战队伍并固定实际关卡、轮次和重置版本."""
    page, rules, revision = _arena_entry(user, common)
    _arena_team(common, page, rules)
    return rules[common['dest']]['stage_id'], page['rounds'], revision


def settle_attribute_arena(user: dict, battle: dict, won: bool, info: dict) -> list:
    """重放只校验版本, 新胜利按配置进行本地毫秒衰减计分并发送当轮全页."""
    common = battle['common']
    page, rules, revision = _arena_entry(user, common)
    key = common['dest']
    _, _, started_day = _arena_cycle(battle.get('started', 0))
    _, _, current_day = _arena_cycle(int(time.time()))
    if (started_day != current_day or battle.get('arena_round') != page['rounds'] or battle.get('arena_revision') != revision
            or battle['config']['id'] != rules[key]['stage_id']):
        raise ValueError('擂台轮次、关卡或重置版本已变化')
    if not won:
        return []
    team = _arena_team(common, page, rules)
    base, rate = read_client_data("require('GameSetting').attribute_arena_score.value")
    score = max(1, base - rate * activity_battle_millis(info))
    row = next(row for row in page['arena_list'] if row['id'] == key)
    row.update(score=score, team_list=[dict(hero_id=member.selected, hero_type=member.kind) for member in team])
    root = user.setdefault('attribute_arena', {})
    saved = root.get(str(page['activity_id']))
    if not isinstance(saved, dict):
        saved = root[str(page['activity_id'])] = {}
    _, _, day = _arena_cycle(int(time.time()))
    saved.update(cycle_day=day, rounds=page['rounds'], arena_list=page['arena_list'], revision=revision)
    return [(72301, page)]


def attribute_arena_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按擂台 ID 清除当前成绩并解锁队伍, 重置使旧战斗失效, 不清除历史任务."""
    activity, key = request['activity_id'], request['index']
    page = _active_arena(user, activity)
    for row in page['arena_list']:
        if command == 72302 and row['id'] == key and (row['score'] or row['team_list']):
            saved = user['attribute_arena'][str(activity)]
            revision = saved.get('revision', 0)
            if revision == 0xffffffff:
                raise ValueError('擂台重置序号无效')
            saved['revision'] = revision + 1
            row.update(score=0, team_list=[])
            return {'result': 0}, []
    raise ValueError('属性擂台记录无效或已重置')
