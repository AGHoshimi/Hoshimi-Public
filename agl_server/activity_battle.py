"""活动战斗共用的队伍身份与原生战报校验."""

from typing import NamedTuple

from .gameplay_protocol import read_client_data


class BattleMember(NamedTuple):
    """分别保留原请求编号、出战类型和用于锁队的真实角色编号."""
    selected: int
    kind: int
    hero: int


def activity_battle_hero(selected: int, kind: int, trials: list[int]) -> int:
    """解析当前关卡的角色身份, 不根据不同期次的模板编号后缀猜角色."""
    if kind == 1:
        return selected
    if kind != 2 or selected not in trials:
        raise ValueError('活动试用模板无效')
    return read_client_data(f"(require('HeroStandardSystemCfg')[{int(selected)}] or {{}}).hero_id or 0")


def activity_battle_team(common: dict, trials: list[int]) -> list[BattleMember]:
    """在活动允许的模板内解析实际角色, 防止自有与试用重复占位."""
    members = common['hero_list']
    if not 1 <= len(members) <= 3 or common.get('battle_times', 0) not in (0, 1):
        raise ValueError('活动战斗队伍或倍率无效')
    team = []
    for member in members:
        selected, kind = member['hero_id'], member['hero_type']
        if not selected:
            continue
        hero = activity_battle_hero(selected, kind, trials)
        if hero <= 0 or any(row.hero == hero for row in team):
            raise ValueError('活动战斗角色无效或重复')
        team.append(BattleMember(selected, kind, hero))
    if not team:
        raise ValueError('活动战斗队伍为空')
    return team


def local_battle_heroes(user: dict, common: dict, trials: list[int]) -> list[int]:
    """单人活动只接受本人队伍或本关试用角色, 按出战顺序保留真实角色编号."""
    members = activity_battle_team(common, trials)
    if any(row.get('owner_id', 0) not in (0, user['uid']) for row in common['hero_list'] if row['hero_id']):
        raise ValueError('单人活动不能借用其他玩家的角色')
    return [member.hero for member in members]


def single_trial_hero(user: dict, common: dict, trials: list[int]) -> int:
    """只允许队长槽位的一个本关试用模板, 其余位置可以是客户端发送的空槽."""
    heroes = local_battle_heroes(user, common, trials)
    leader = common['hero_list'][0]
    if len(heroes) != 1 or not leader['hero_id'] or leader['hero_type'] != 2:
        raise ValueError('活动必须使用单个指定试用角色')
    return heroes[0]


def activity_battle_period(activity: dict) -> int:
    """以明确的活动起始时间标识期次, 无固定窗口时不使用随系统时间滚动的默认值."""
    start = activity.get('start_time', 0)
    return start if 0 < start < activity.get('stop_time', 0) else 0


def activity_battle_millis(info: dict) -> int:
    """计分只使用本场有效的原生毫秒数, 不用会话存续时间代替."""
    elapsed = info.get('2')
    if type(elapsed) is not int or not 0 < elapsed <= 0xffffffff:
        raise ValueError('活动战报缺少有效用时')
    return elapsed


def activity_battle_records(info: dict) -> dict[int, int]:
    """原生统计键值必须成对且编号唯一, 不用数组位置猜测统计项."""
    keys, values = info.get('14', []), info.get('15', [])
    if (not isinstance(keys, list) or not isinstance(values, list) or len(keys) != len(values)
            or any(type(value) is not int or not 0 <= value <= 0xffffffff for value in keys + values)
            or len(set(keys)) != len(keys)):
        raise ValueError('活动战报统计无效')
    return dict(zip(keys, values))


def single_trial_record(info: dict, hero: int, key: int) -> tuple[int, int]:
    """单人小游戏允许只上报统计, 附带角色时必须与队长相符, 显式零分不同于缺项."""
    millis = activity_battle_millis(info)
    if info.get('characters'):
        activity_battle_report(info, [hero])
    records = activity_battle_records(info)
    if key not in records:
        raise ValueError('单人战报缺少关卡成绩')
    return millis // 1000, records[key]


def activity_battle_report(info: dict, team: list[int]) -> tuple[int, int]:
    """忽略空槽, 按皮肤归属核对出战成员, 只累计每人一次伤害."""
    from .neural_matrix import report_hero
    elapsed, entries = info.get('2'), info.get('characters')
    if type(elapsed) is not int or not 0 < elapsed <= 0x7fffffff or not isinstance(entries, list):
        raise ValueError('战报缺少有效计时或队伍')
    damage, seen = 0, set()
    for row in entries:
        if not isinstance(row, dict):
            raise ValueError('战报角色无效')
        identifier, amount = row.get('1', 0), row.get('4', 0)
        if (type(identifier) is not int or not 0 <= identifier < 2**32
                or type(amount) is not int or not 0 <= amount < 2**63 - damage):
            raise ValueError('战报伤害无效')
        if not identifier and not amount:
            continue
        hero = report_hero(identifier)
        if hero not in team or hero in seen:
            raise ValueError('战报与编队不符')
        seen.add(hero)
        damage += amount
    if len(seen) != len(team):
        raise ValueError('战报队伍不完整')
    return elapsed // 1000, damage
