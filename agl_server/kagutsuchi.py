"""惑山行纪的委托、心情、养心锻刀、空暇鱼钓和花斗弈牌。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_progress import validate_timed_report
from .battle_rewards import inventory_currencies, inventory_pushes
from .currency_data import build_currency_balances
from .gameplay_protocol import read_client_data
from .hero_collection import owned_characters
from .item_catalog import give_items
from .server_clock import business_day

_ACTIVITY = 202401
_MOOD = 54036
_MAX = 0xffffffff


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从活动配置读取轮换表、天赋条件、等级加成和对应关卡的固定奖励。"""
    data = read_client_data("""(function()
        local settings=require('GameSetting')
        local function value(key) return settings['activity_kagutsuchi_'..key].value end
        local result={
            interval=value('battle_boss_come')[1]+1, normal=value('battle_normal_stage_list'),
            bosses=value('battle_boss_stage_list'), slots=value('battle_entrust_num')[1],
            heroes=value('battle_entrust_hero_list'), team=value('battle_entrust_hero_num_need')[1],
            level=value('battle_entrust_hero_level')[1], pay=value('battle_entrust_reward')[1],
            initial=value('battle_fatigue_initial')[1], maximum=value('battle_fatigue_max')[1],
            cost=value('battle_fatigue_normal_stage_cost')[1], boss_cost=value('battle_fatigue_boss_stage_cost')[1],
            fish=value('fatigue_fish_recover')[1], cards=value('fatigue_hanafuda_card_recover')[1],
            fish_limit=value('fish_times_max')[1], copies=value('card_level_up_need')[3][2],
            species=require('HanafudaCardCfg').all, combos={}, talents={}, levels={}, stages={}
        }
        local groups=require('HanafudaCardCombineCfg')
        for _,key in ipairs(groups.all) do
            if groups[key].activity_id==202401 then
                table.insert(result.combos,{id=key,rewards=groups[key].reward_item_list})
            end
        end
        local conditions=require('ConditionCfg')
        local tree=require('TalentTreeCfg')
        for _,key in ipairs(tree.get_id_list_by_activity_id[202401]) do
            local gates={}
            for level=1,tree[key].max_level do
                local gate=conditions[tree[key].unlock_condition[level]]
                table.insert(gates,{gate.type,gate.params[1],gate.params[2] or 0})
            end
            table.insert(result.talents,{id=key,gates=gates})
        end
        local levels=require('ActivityKagutsuchiBattleCfg')
        for _,key in ipairs(levels.all) do
            local row=levels[key]
            local rule=conditions[row.level_up_condition[1]]
            assert(rule.type==2511)
            table.insert(result.levels,{rule.params[1],row.addition_reward[1],row.addition_reward[2]})
        end
        local stages=require('BattleKagutsuchiStageCfg')
        for _,id in ipairs(stages.all) do
            local drop=require('DropCfg')[stages[id].drop_lib_id].base_drop[1]
            assert(drop[1]==result.pay[1] and drop[3]==100)
            table.insert(result.stages,{id,drop[2]})
        end
        return result
    end)()""")
    data['combos'] = {row['id']: row['rewards'] for row in data['combos']}
    data['talents'] = {row['id']: row['gates'] for row in data['talents']}
    data['stages'] = dict(data['stages'])
    return data


def _window(activities: list, now: int) -> int | None:
    """固定排期按开放日计算地图，滚动排期从账号第一次参与算起。"""
    for row in activities:
        if (row['activity_id'] == _ACTIVITY and row['template'] == 240 and row['state'] == 1
                and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)):
            return business_day(row.get('start_time', now))
    return None


def _rotation(index: int) -> tuple[list, bool]:
    """普通日和首领日分别循环，首领日不占用普通关卡序号。"""
    cfg = _rules()
    bosses, offset = divmod(index, cfg['interval'])
    if not offset:
        return cfg['bosses'][(bosses - 1) % len(cfg['bosses'])], True
    return cfg['normal'][(index - bosses - 1) % len(cfg['normal'])], False


def _number(value, minimum: int = 0, maximum: int = _MAX) -> bool:
    """拒绝布尔值、负数和协议无法编码的旧记录。"""
    return type(value) is int and minimum <= value <= maximum


def _ids(values, choices) -> bool:
    """只接受配置范围内无重复的编号。"""
    return (isinstance(values, list) and all(_number(key, 1) and key in choices for key in values)
            and len(values) == len(set(values)))


def _validate(state: dict, today: int) -> None:
    """在清理跨日数据之前检查所有进度，避免错误记录被重置后重复发奖。"""
    cfg = _rules()
    if (not _number(state['day'], 1, today) or not _number(state['map_type'], 1, state['day'])
            or not _number(state['map_level'], 1, len(cfg['levels'])) or not _number(state['total_currency_num'])
            or not _number(state['today_fish_num'], 0, cfg['fish_limit'])):
        raise ValueError('惑山行纪日期或计数无效')
    stages, boss = _rotation(state['map_type'])
    slots = range(len(stages) + 1, len(stages) + 1 + (0 if boss else cfg['slots']))
    assigned = set()
    for field, key, choices in (('entrust_battle_list', 'grid_id', slots), ('mission_list', 'id', stages),
                                ('fish_list', 'id', cfg['species']), ('talent_list', 'id', cfg['talents'])):
        rows = state[field]
        if (not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows)
                or not _ids([row.get(key) for row in rows], choices)):
            raise ValueError('惑山行纪记录归属无效')
    for row in state['entrust_battle_list']:
        heroes = row.get('hero_list')
        if not _ids(heroes, cfg['heroes']) or len(heroes) != cfg['team'] or assigned.intersection(heroes):
            raise ValueError('委托角色无效')
        assigned.update(heroes)
    for row in state['mission_list']:
        if not _number(row.get('min_time'), 1) or not _number(row.get('clear_times'), 1):
            raise ValueError('通关时间或次数无效')
    for row in state['talent_list']:
        if not _number(row.get('level'), 1, len(cfg['talents'][row['id']])):
            raise ValueError('天赋等级无效')
    if any(not _number(row.get('num'), 1, cfg['copies']) for row in state['fish_list']):
        raise ValueError('鱼鱼数量无效')
    streak = state['card_result']
    if (not isinstance(streak, dict) or not _number(streak.get('result'), 0, 1)
            or not _number(streak.get('num')) or not _ids(state['card_reward_list'], cfg['combos'])
            or not _ids(state['card_combine_list'], cfg['combos'])
            or set(state['card_reward_list']).intersection(state['card_combine_list'])):
        raise ValueError('花札战绩或领奖历史无效')


def _state(user: dict, today: int, start: int) -> dict:
    """每日清空委托、关卡和钓鱼次数，达成前日计时目标时仅升一级。"""
    cfg = _rules()
    raw = user.get('kagutsuchi', {})
    if not isinstance(raw, dict):
        raise ValueError('惑山行纪存档无效')
    state = dict(day=today, map_type=today-start+1, map_level=1, total_currency_num=0, today_fish_num=0,
                 entrust_battle_list=[], mission_list=[], talent_list=[], fish_list=[],
                 card_result={'result': 0, 'num': 0}, card_reward_list=[], card_combine_list=[])
    state.update(raw)
    _validate(state, today)
    if state['day'] < today:
        level = state['map_level']
        limit = cfg['levels'][level-1][0]
        if level < len(cfg['levels']) and any(row['min_time'] <= limit for row in state['mission_list']):
            state['map_level'] += 1
        state.update(map_type=state['map_type'] + today - state['day'], day=today,
                     entrust_battle_list=[], mission_list=[], today_fish_num=0)
    if 'kagutsuchi' not in user:
        balances = user.setdefault('currencies', {})
        balances[str(_MOOD)] = max(cfg['initial'], balances.get(str(_MOOD), 0))
    user['kagutsuchi'] = state
    return state


def _current(user: dict, activity: int) -> dict:
    """所有写请求及战斗入口均核对同一份主活动排期。"""
    now = int(time.time())
    start = _window(build_available_activities(), now)
    if activity != _ACTIVITY or start is None:
        raise ValueError('惑山行纪未开放')
    return _state(user, business_day(now), start)


def kagutsuchi_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """初始化心情后恢复活动页面，跨日保留累计代币、鱼鱼、天赋和组合。"""
    now = int(time.time())
    start = _window(activities, now)
    if start is None:
        return []
    today = business_day(now)
    raw = user.get('kagutsuchi')
    if daily and isinstance(raw, dict) and raw.get('day') == today:
        return []
    try:
        state = _state(user, today, start)
    except ValueError:
        return []
    page = {key: value for key, value in state.items() if key != 'day'}
    page['activity_id'] = _ACTIVITY
    pushes = [(76001, page)]
    if daily and raw is None:
        pushes.insert(0, (15009, inventory_currencies(build_currency_balances(user), user)))
    return pushes


def _add_coins(state: dict, count: int) -> dict:
    """累计代币只随事件收益增加，抽奖消费不扣减天赋进度。"""
    state['total_currency_num'] += count
    if state['total_currency_num'] > _MAX:
        raise ValueError('小金刀镡累计值溢出')
    return {'id': _rules()['pay'][0], 'num': count}


def _entrust(user: dict, state: dict, request: dict) -> dict:
    """普通日可派遣两名达到等级的指定角色，同日不能跨委托复用。"""
    cfg = _rules()
    stages, boss = _rotation(state['map_type'])
    grid, heroes = request['grid_id'], request.get('hero_list', [])
    jobs = state['entrust_battle_list']
    allowed = {hero['id'] for hero, _ in owned_characters(user) if hero['level'] >= cfg['level']}
    if (boss or not len(stages) < grid <= len(stages)+cfg['slots'] or len(heroes) != cfg['team']
            or not _ids(heroes, cfg['heroes']) or not allowed.issuperset(heroes)
            or any(job['grid_id'] == grid or set(heroes).intersection(job['hero_list']) for job in jobs)):
        raise ValueError('委托或派遣角色无效')
    jobs.append({'grid_id': grid, 'hero_list': heroes})
    return _add_coins(state, cfg['pay'][1])


def _upgrade(user: dict, state: dict, key: int) -> None:
    """逐级检查迦具土星级或活动累计代币条件。"""
    gates = _rules()['talents'].get(key, [])
    entries = state['talent_list']
    row = next((item for item in entries if item['id'] == key), None)
    level = row['level'] if row else 0
    if level >= len(gates):
        raise ValueError('天赋不存在或已满级')
    kind, target, stars = gates[level]
    if not (kind == 2510 and state['total_currency_num'] >= target or kind == 1020 and any(
            hero['id'] == target and hero['star'] >= stars*100 for hero, _ in owned_characters(user))):
        raise ValueError('天赋条件未满足')
    if row:
        row['level'] += 1
    else:
        entries.append({'id': key, 'level': 1})


def _card_result(state: dict, request: dict) -> None:
    """按客户端零表示胜利的约定更新连胜或连败，仅保留尚未领取的已达成组合。"""
    result, ids = request['is_success'], request.get('combine_id_list', [])
    if result not in (0, 1) or not _ids(ids, _rules()['combos']):
        raise ValueError('花札结算无效')
    streak = state['card_result']
    count = streak['num'] + 1 if streak['result'] == result else 1
    if count > _MAX:
        raise ValueError('花札战绩溢出')
    state['card_result'] = {'result': result, 'num': count}
    for key in ids:
        if key not in state['card_reward_list'] and key not in state['card_combine_list']:
            state['card_combine_list'].append(key)


def kagutsuchi_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """共用账号副本事务，钓鱼和花札只恢复到心情上限，已达上限仍可收集。"""
    state = _current(user, request['activity_id'])
    cfg = _rules()
    result, items, recover = {'result': 0}, [], 0
    if command == 76002:
        items.append(_entrust(user, state, request))
    elif command == 76004:
        _upgrade(user, state, request['talent_id'])
    elif command == 76006:
        key = request['fish_id']
        fish = next((row for row in state['fish_list'] if row['id'] == key), None)
        if (key not in cfg['species'] or state['today_fish_num'] >= cfg['fish_limit']
                or fish and fish['num'] >= cfg['copies']):
            raise ValueError('鱼鱼不存在、已满级或次数不足')
        state['today_fish_num'] += 1
        if fish:
            fish['num'] += 1
        else:
            state['fish_list'].append({'id': key, 'num': 1})
        recover = cfg['fish']
    elif command == 76010:
        _card_result(state, request)
        if request['is_success'] == 0:
            recover = cfg['cards']
    elif command == 76012:
        key = request['combine_id']
        if key not in state['card_combine_list']:
            raise ValueError('花札组合未达成或已领取')
        state['card_combine_list'].remove(key)
        state['card_reward_list'].append(key)
        items = [{'id': item, 'num': count} for item, count in cfg['combos'][key]]
    else:
        raise ValueError('未知惑山行纪操作')
    if recover:
        gain = min(recover, cfg['maximum'] - build_currency_balances(user)[_MOOD])
        if gain > 0:
            items.append({'id': _MOOD, 'num': gain})
    if not items:
        return result, []
    rewards = give_items(user, items)
    if command == 76012:
        result['reward_list'] = rewards
    return result, inventory_pushes(user)


def prepare_kagutsuchi_battle(user: dict, common: dict) -> dict:
    """仅允许迦具土单人挑战当天地图，固定业务日和首通心情消耗。"""
    from .battle_data import _resolve_battle_hero_id
    state = _current(user, common.get('activity_id', 0))
    stages, boss = _rotation(state['map_type'])
    team = [row for row in common.get('hero_list', []) if row['hero_id']]
    if (common['dest'] not in stages or common.get('battle_times', 0) > 1 or len(team) != 1
            or _resolve_battle_hero_id(team[0]['hero_id'], team[0]['hero_type']) != 1158):
        raise ValueError('惑山行纪队伍、倍率或关卡无效')
    cleared = any(row['id'] == common['dest'] for row in state['mission_list'])
    cost = 0 if cleared else _rules()['boss_cost' if boss else 'cost']
    return {'cost': [_MOOD, cost], 'kagutsuchi_day': state['day']}


def validate_kagutsuchi_battle(user: dict, battle: dict) -> None:
    """结算复核活动日期和费用；已提交战斗只校验同日归属与关卡。"""
    cfg, common = battle['config'], battle['common']
    expected = prepare_kagutsuchi_battle(user, common)
    if (cfg['id'] != common['dest'] or cfg.get('kagutsuchi_day') != expected['kagutsuchi_day']
            or battle['settlement'] is None and cfg.get('cost') != expected['cost']):
        raise ValueError('惑山行纪关卡已刷新')
    validate_timed_report(battle, '惑山行纪')


def complete_kagutsuchi_battle(user: dict, battle: dict) -> list:
    """按毫秒向上取整判定升级门槛，重复胜利只刷新通关次数和最快用时。"""
    state = user['kagutsuchi']
    stage = battle['config']['id']
    seconds = (battle['reported']['info']['2'] + 999) // 1000
    for row in state['mission_list']:
        if row['id'] == stage:
            if row['clear_times'] == _MAX:
                raise ValueError('通关次数溢出')
            row['clear_times'] += 1
            row['min_time'] = min(seconds, row['min_time'])
            return []
    state['mission_list'].append({'id': stage, 'min_time': seconds, 'clear_times': 1})
    cfg = _rules()
    _, boss = _rotation(state['map_type'])
    extra = cfg['levels'][state['map_level']-1][2 if boss else 1]
    return [_add_coins(state, cfg['stages'][stage] + extra)]
