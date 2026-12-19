"""权钥增幅按活动、难度、队伍序号隔离进度与角色锁。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .reserve_data import save_reserve


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """同一真实关卡可能被复刻，使用难度编号查表并保留原始顺序。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivitySoloChallengeCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            local levels={}
            for index,level in ipairs(row.stage_id) do
                local reward=row.reward_item_list[index]
                assert(#level[2]==3 and reward[2])
                levels[index]={id=level[1],stages=level[2],rewards=reward[2]}
            end
            rows[#rows+1]={child=id,parent=row.main_activity_id,levels=levels,
                pool=row.affix_pool,limit=row.max_affix_count or 2}
        end
        return rows
    end)()""")
    for game in rows:
        game['levels'] = {level['id']: level for level in game['levels']}
    return {game['child']: game for game in rows}


def _open(activities: list[dict]) -> dict[int, dict]:
    """只保留模板匹配且处于主活动子列表的开放挑战。"""
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row['template'] in (118, 124)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not active:
        return {}
    result = {}
    for child, game in _catalog().items():
        parent = active.get(game['parent'])
        if (parent and parent['template'] == 118 and child in parent['sub_activity_id_list']
                and active.get(child, {}).get('template') == 124):
            result[child] = game
    return result


def _members(game: dict, rows: list, editing: bool = False) -> None:
    """编辑时允许空位，非零角色和权钥在同一难度内不能重复。"""
    heroes, used = set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('挑战队伍记录无效')
        hero, keys = row.get('hero_id'), row.get('artifact', [])
        if (type(hero) is not int or hero < 0 or (not editing and not hero) or hero in heroes
                or not isinstance(keys, list) or len(keys) > game['limit']):
            raise ValueError('挑战角色或权钥数量无效')
        if hero:
            heroes.add(hero)
        for key in keys:
            if type(key) is not int or key and (key not in game['pool'] or key in used):
                raise ValueError('挑战权钥无效或重复')
            if key:
                used.add(key)


def _state(user: dict, game: dict) -> dict:
    """重置只解除当前难度角色锁，历史通关与领取资格永久保留。"""
    levels = game['levels']
    records = user.get('solo_challenge', {})
    if not isinstance(records, dict):
        raise ValueError('挑战记录无效')
    saved = records.get(str(game['child']), {})
    if not isinstance(saved, dict):
        raise ValueError('挑战进度无效')
    state = dict(selected=next(iter(levels)), revision=0, cleared=[], claimed=[], locks={})
    state.update(saved)
    if (type(state['selected']) is not int or state['selected'] not in levels
            or type(state['revision']) is not int or state['revision'] < 0 or not isinstance(state['locks'], dict)):
        raise ValueError('挑战难度无效')
    for field, allowed in (('cleared', levels), ('claimed', state['cleared'])):
        values = state[field]
        if (not isinstance(values, list) or any(type(key) is not int or key not in allowed for key in values)
                or len(values) != len(set(values))):
            raise ValueError('挑战领奖记录无效')
    for level in levels.values():
        rows = state['locks'].get(str(level['id']), [])
        if not isinstance(rows, list) or len(rows) > 3 or len(rows) == 3 and level['id'] not in state['cleared']:
            raise ValueError('挑战进度与通关记录不符')
        _members(game, rows)
        for slot, row in enumerate(rows):
            if row.get('stage_id') != level['stages'][slot] or row.get('challenge_id') != game['child']:
                raise ValueError('挑战关卡记录无效')
    return state


def _active(user: dict, child: int) -> tuple[dict, dict]:
    """每次操作复查活动和当前账号进度。"""
    game = _open(build_available_activities()).get(child)
    if not game:
        raise ValueError('权钥增幅未开放')
    return game, _state(user, game)


def solo_challenge_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录、主动查询和战后共用每组三关的标记，隔离损坏的子活动记录。"""
    pushes = []
    for child, game in _open(activities).items():
        try:
            state = _state(user, game)
        except ValueError:
            continue
        members, flags = [], []
        for key in game['levels']:
            rows = state['locks'].get(str(key), [])
            members.extend(rows)
            flags.extend(int(slot < len(rows)) for slot in range(3))
        info = dict(challenge_id=child, select_difficult=state['selected'], solo_info=members,
                    clear_list=flags, is_clear=state['cleared'], is_award_admited=state['claimed'])
        pushes.append((60031, {'info': info}))
    return pushes


def _formation(user: dict, difficulty: int) -> tuple[dict, dict]:
    """只读取 210 专属编队，按容器和队号合并角色及权钥。"""
    entries = user.get('reserve', {}).get('solo_challenge_teams_info_list', [])
    entry = next((row for row in entries if row['team_type'] == 210), {})
    teams = {team['team_index']: team for group in entry.get('cont_teams', []) if group['cont_id'] == difficulty
             for team in group['teams']}
    keys = {row['team_index']: row['artifact'] for row in entry.get('data', []) if row['cont_id'] == difficulty}
    return teams, keys


def _hero(user: dict, team: list, optional: bool = False) -> int:
    """空位不计人数，出战必须有一名已解锁的自有角色。"""
    active = [member for member in team if member['hero_id']]
    if optional and not active:
        return 0
    if len(active) != 1 or active[0]['hero_type'] != 1:
        raise ValueError('挑战需要一名自有角色')
    hero = active[0]['hero_id']
    if not any(row['id'] == hero and row.get('unlock', 1) for row in user.get('heroes', [])):
        raise ValueError('挑战角色未拥有')
    return hero


def _lineup(user: dict, game: dict, state: dict, editing: bool) -> list[dict]:
    """合并已通关快照和剩余预设，开战前必须配齐三队。"""
    difficulty = state['selected']
    members = list(state['locks'].get(str(difficulty), []))
    teams, keys = _formation(user, difficulty)
    stages = game['levels'][difficulty]['stages']
    for index in range(len(members) + 1, 4):
        hero = _hero(user, teams.get(index, {}).get('hero_list', []), optional=editing)
        members.append(dict(challenge_id=game['child'], stage_id=stages[index - 1],
                            hero_id=hero, artifact=keys.get(index, [])))
    _members(game, members, editing)
    return members


def save_solo_formation(user: dict, request: dict) -> None:
    """只允许修改当前难度未通关的队伍，在编队副本上复核合并后的所有成员。"""
    container = request['cont_team']
    difficulty = container['cont_id']
    game, state = _active(user, difficulty // 10)
    if request['team_type'] != 210 or state['selected'] != difficulty:
        raise ValueError('挑战容器无效')
    locked = len(state['locks'].get(str(difficulty), []))
    slots = {team['team_index'] for team in container['teams']}
    if not slots or min(slots) <= locked or max(slots) > 3:
        raise ValueError('挑战队号无效或已锁定')
    seen = set()
    for row in request['data']:
        index = row['team_index']
        if row['cont_id'] != difficulty or index not in slots or index in seen:
            raise ValueError('挑战权钥队号无效')
        seen.add(index)
    save_reserve(user, 63008, request)
    _lineup(user, game, state, editing=True)


def prepare_solo_challenge(user: dict, common: dict) -> dict:
    """目标为队号，开战固定难度、关卡、出战角色与权钥，禁止跳关或复用锁定成员。"""
    game, state = _active(user, common.get('activity_id'))
    difficulty = state['selected']
    locked = state['locks'].get(str(difficulty), [])
    index = common['dest']
    if index != len(locked) + 1 or index > 3 or common.get('battle_times', 1) not in (0, 1):
        raise ValueError('挑战队号或倍率无效')
    hero = _hero(user, common['hero_list'])
    member = _lineup(user, game, state, editing=False)[index - 1]
    if member['hero_id'] != hero:
        raise ValueError('出战角色与挑战编队不符')
    return dict(difficulty=difficulty, revision=state['revision'], member=member)


def validate_solo_challenge(user: dict, battle: dict) -> None:
    """结算前拒绝已重置或切换难度的旧战斗，已结算重放不再检查下一队。"""
    common = battle['common']
    game, state = _active(user, common.get('activity_id'))
    snapshot = battle.get('solo_challenge')
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('member'), dict):
        raise ValueError('挑战快照无效')
    member = snapshot['member']
    index = common['dest']
    if (snapshot.get('revision') != state['revision'] or snapshot.get('difficulty') != state['selected']
            or not 1 <= index <= 3 or member.get('challenge_id') != game['child']
            or game['levels'][state['selected']]['stages'][index - 1] != battle['config']['id']
            or member.get('stage_id') != battle['config']['id']):
        raise ValueError('挑战快照已失效')
    if battle.get('settlement') is None:
        locked = state['locks'].get(str(state['selected']), [])
        if index != len(locked) + 1 or member.get('hero_id') != _hero(user, common['hero_list']):
            raise ValueError('挑战进度与快照不符')
        _members(game, [*locked, member])


def complete_solo_challenge(user: dict, battle: dict) -> None:
    """胜利锁定一队，第三场完成后才取得本难度领奖资格。"""
    snapshot = battle['solo_challenge']
    child, difficulty = snapshot['member']['challenge_id'], snapshot['difficulty']
    state = _state(user, _catalog()[child])
    locked = state['locks'].setdefault(str(difficulty), [])
    locked.append(snapshot['member'])
    if len(locked) == 3 and difficulty not in state['cleared']:
        state['cleared'].append(difficulty)
    user.setdefault('solo_challenge', {})[str(child)] = state


def _save_legacy_teams(user: dict, request: dict) -> None:
    """旧版整批未通关队伍转换成当前 63008 容器，避免两份阵容冲突。"""
    rows = request['before_solo_info']
    if not rows:
        raise ValueError('挑战队伍为空')
    game, state = _active(user, rows[0]['challenge_id'])
    difficulty = state['selected']
    locked = state['locks'].get(str(difficulty), [])
    expected = game['levels'][difficulty]['stages'][len(locked):]
    if len(rows) != len(expected):
        raise ValueError('挑战队伍数量错误')
    _members(game, [*locked, *rows])
    teams, data = [], []
    for index, (stage, row) in enumerate(zip(expected, rows), len(locked) + 1):
        if row['challenge_id'] != game['child'] or row['stage_id'] != stage:
            raise ValueError('挑战队伍关卡不符')
        hero = dict(hero_id=row['hero_id'], hero_type=1)
        _hero(user, [hero])
        mimir = dict(mimir_id=0, chip_list=[], hero_id=0, hero_chip_list=[])
        teams.append(dict(team_index=index, hero_list=[hero], cooperate_unique_skill_id=0, mimir_info=mimir))
        data.append(dict(cont_id=difficulty, team_index=index, artifact=row['artifact']))
    save_reserve(user, 63008, dict(team_type=210, cont_team=dict(cont_id=difficulty, teams=teams), data=data))


def solo_challenge_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """选难度和放弃均使旧战斗失效，领奖按真实难度编号独立去重。"""
    if command == 60032:
        _save_legacy_teams(user, request)
        return {'result': 0}, []
    game, state = _active(user, request['activity_id'])
    key = request.get('difficult', state['selected'])
    if key not in game['levels']:
        raise ValueError('挑战难度不属于当前活动')
    pushes, result = [], {'result': 0}
    if command == 60038:
        if key != state['selected']:
            state['revision'] += 1
            state['selected'] = key
    elif command == 60036:
        state['locks'].pop(str(key), None)
        state['revision'] += 1
    elif command == 60034:
        if key not in state['cleared'] or key in state['claimed']:
            raise ValueError('挑战未完成或已领奖')
        pairs = game['levels'][key]['rewards']
        result['reward_list'] = give_items(user, [{'id': item, 'num': num} for item, num in pairs])
        state['claimed'].append(key)
        pushes = inventory_pushes(user)
    else:
        raise ValueError('未知挑战请求')
    user.setdefault('solo_challenge', {})[str(game['child'])] = state
    return result, pushes
