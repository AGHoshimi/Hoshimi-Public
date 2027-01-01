"""多维信标条件与已提交业务事实, 历史已解锁信标继续保留授权."""

from .currency_data import build_currency_balances


def terminal_level(user: dict) -> dict:
    """用当前配置和真实终端经验返回等级及可用天赋点."""
    from .polyhedron_game import polyhedron_catalog
    experience = build_currency_balances(user)[46]
    rows = [row for row in polyhedron_catalog()['terminal_levels'] if row['exp'] <= experience]
    if not rows:
        raise ValueError('多维终端经验无效')
    return max(rows, key=lambda row: row['id'])


def beacon_capacity(data: dict) -> int:
    """基础携带数为 3, 已选择的三个扩容终端各增加一个位置."""
    return 3 + len(set(data['terminal']['upgrade_id_list']) & {3001, 3005, 3011})


def validate_terminal(user: dict, ids: list[int]) -> None:
    """在保存选择和开局时共用等级, 点数及前置条件校验."""
    from .polyhedron_game import config_row
    if len(set(ids)) != len(ids):
        raise ValueError('多维天赋重复')
    rows = [config_row('terminal', item) for item in ids]
    level = terminal_level(user)
    if sum(row['cost'] for row in rows) > level['point'] or any(row['need_level'] > level['id'] for row in rows):
        raise ValueError('多维天赋点或等级不足')
    if any(0 not in row['pre_id_list'] and not set(row['pre_id_list']) & set(ids) for row in rows):
        raise ValueError('多维天赋前置条件不足')


def beacon_condition_progress(user: dict, data: dict, beacon: dict) -> tuple[int, int]:
    """统一生成服务端校验和客户端历史推送使用的进度与目标."""
    from .gameplay_protocol import read_client_data
    condition = beacon['condition']
    if not condition:
        return 1, 1
    cfg = read_client_data(f"require('ConditionCfg')[{int(condition)}]")
    kind, params = cfg['type'], cfg['params']
    facts = user.get('polyhedron_conditions') or {}
    if kind == 3002:
        return terminal_level(user)['id'], params[0]
    if kind == 3001:
        clears = dict(facts.get('clears', {}))
        for difficulty in data['clear_difficulty_list']:
            key = str(difficulty)
            clears[key] = max(1, clears.get(key, 0))
        count = sum(count for difficulty, count in clears.items() if int(difficulty) >= params[0])
        return count, params[1]
    if kind == 3004:
        achieved = any(int(difficulty) >= params[0] and health >= params[1]
                       for difficulty, health in facts.get('clear_health', {}).items())
        return int(achieved), 1
    if kind == 3006:
        return sum(count > 0 for count in user.get('polyhedron_leader_clears', {}).values()), params[0]
    fields = {3003: 'coins', 3005: 'upgrades', 3007: 'points', 3008: 'purchases', 3009: 'kills'}
    if kind not in fields:
        raise ValueError('多维信标条件类型尚未支持')
    return facts.get(fields[kind], 0), params[0]


def beacon_condition_met(user: dict, data: dict, beacon: dict) -> bool:
    """以已提交事实判断新的信标解锁申请."""
    progress, target = beacon_condition_progress(user, data, beacon)
    return progress >= target


def condition_history(user: dict, data: dict) -> dict:
    """补齐 51001 历史进度, 保留历史已解锁信标的达成状态."""
    from .polyhedron_game import polyhedron_catalog
    rows = []
    for beacon in polyhedron_catalog()['beacons']:
        if not beacon['condition']:
            continue
        progress, target = beacon_condition_progress(user, data, beacon)
        if beacon['id'] in data['beacon_id_list']:
            progress = max(progress, target)
        rows.append({'id': beacon['condition'], 'data': progress})
    return {'data_list': rows}


def validate_beacons(data: dict, ids: list[int]) -> None:
    """校验当前携带容量和配置, 已解锁的历史成就授权按存档保留."""
    from .polyhedron_game import config_row
    if len(ids) > beacon_capacity(data):
        raise ValueError('多维信标携带数量超限')
    for item in ids:
        config_row('beacons', item)


def record_command(user: dict, data: dict, command: int, request: dict, before_coins: int) -> None:
    """只累计已执行命令的金币收入, 购买件数及升级门进入次数."""
    from .polyhedron_game import coin_value, config_row
    if command not in (18010, 18012, 18014, 18022):
        return
    progress = data['game']['progress']
    facts = user.setdefault('polyhedron_conditions', {})
    spent = 0
    if command == 18022:
        offer = progress['stage']['shop']['item_list'][request['index'] - 1]
        spent = offer['price']
        facts['purchases'] = facts.get('purchases', 0) + 1
    if command == 18014 and config_row('events', progress['event']['id'])['event_type'] == 8:
        facts['upgrades'] = facts.get('upgrades', 0) + 1
    earned = max(0, coin_value(progress) - (0 if command == 18010 else before_coins) + spent)
    facts['coins'] = facts.get('coins', 0) + earned


def record_battle(user: dict, data: dict, battle: dict, before_coins: int) -> None:
    """由已有结算缓存保证仅调用一次, 累计击杀, 金币和最终战队长生命."""
    from .polyhedron_game import coin_value
    facts = user.setdefault('polyhedron_conditions', {})
    kills = battle['reported']['info'].get('11')
    if type(kills) is int and kills >= 0:
        facts['kills'] = facts.get('kills', 0) + kills
    facts['coins'] = facts.get('coins', 0) + max(0, coin_value(data['game']['progress']) - before_coins)
    if data['game']['state'] == 3 and battle['reported']['result'] == 1:
        start = data['game']['start_info']
        leader = start['leader']['hero_id']
        row = next((row for row in battle['reported']['info'].get('characters', [])
                    if row.get('1') == leader and row.get('3', 0) > 0 and '2' in row), None)
        if row is not None:
            health = row['2'] * 1000 // row['3']
            clears = facts.setdefault('clear_health', {})
            key = str(start['difficulty'])
            clears[key] = max(clears.get(key, 0), health)


def record_end(user: dict, data: dict, success: bool, points: int) -> None:
    """在整局首次结算时累计积分和对应难度的成功通关数."""
    facts = user.setdefault('polyhedron_conditions', {})
    facts['points'] = facts.get('points', 0) + points
    if success:
        difficulty = str(data['game']['start_info']['difficulty'])
        clears = facts.setdefault('clears', {})
        previous = max(clears.get(difficulty, 0), int(int(difficulty) in data['clear_difficulty_list']))
        clears[difficulty] = previous + 1
