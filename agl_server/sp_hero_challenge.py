"""薇儿丹蒂特别挑战的日程、章节战斗、故地重游委托、演绎行乐与闲暇时刻."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day
from .sp_hero_battle import SPBattleState, sp_battle_state

_MAIN, _BOSS, _PUZZLE, _GRILL = 242841, 242851, 242871, 242861


@lru_cache(maxsize=1)
def _rules() -> dict:
    """读取小游戏难度、委托费用与时限、槽位条件及主活动和首领的日程积分."""
    data = read_client_data("""(function()
        local settings=require('GameSetting')
        local function value(key) return settings['activity_hero_challenge_'..key].value[1] end
        local main=require('ActivityHeroChallengeCfg')[242841]
        local data={hero=main.hero_id,daily=main.daily_award,slots=value('schedule_limit'),
            goal=value('schedule_award_point_limit'),cost=value('color_cost'),
            coins=value('barbecue_coin_limit'),tickets=value('barbecue_ticket_limit'),
            plans={},puzzles={},grills={}}
        local tasks=require('ActivityHeroChallengeTaskCfg')
        local conditions=require('ConditionCfg')
        data.tasks,data.lines={},{}
        data.refresh=main.refresh_cost
        data.free=value('task_free_refresh_num')
        data.limit=value('task_refresh_num')
        data.choices=value('task_choose_num')
        data.speed=value('certificate_time')*60
        for _,id in ipairs(tasks.all) do
            local row=tasks[id]
            if row.activity_id==242841 then
                assert(row.time>0 and #row.cost>0 and #row.reward_list>0)
                table.insert(data.tasks,{id=id,cost=row.cost,rewards=row.reward_list,duration=row.time*60})
            end
        end
        for i,pair in ipairs(settings.activity_hero_challenge_task_line_num.value) do
            local row=conditions[pair[2]]
            assert(pair[1]==i and row.type==11206 and row.params[1]==53100)
            table.insert(data.lines,{id=row.id,goal=row.params[2]})
        end
        assert(data.speed>0 and data.choices<=#data.tasks and #data.refresh>0)
        local plans=require('ActivityHeroChallengeScheduleCfg')
        for _,id in ipairs(plans.all) do
            local row=plans[id]
            if row.server_type>=1 and row.server_type<=8 and
                row.activity_id==(row.server_type==5 and 242851 or 242841) then
                table.insert(data.plans,{id=id,kind=row.server_type,score=row.score})
            end
        end
        local puzzles=require('ActivityHeroChallengeColor')
        for _,id in ipairs(puzzles.all) do
            local row=puzzles[id]
            if row.activity_id==242871 then
                table.insert(data.puzzles,{id=id,prior=row.pre_stage,reward=row.reward})
            end
        end
        local grills=require('ActivityHeroChallengeBarbecueCfg')
        for _,id in ipairs(grills.all) do
            local row=grills[id]
            if row.activity_id==242861 then
                local grades={}
                for grade,coin in ipairs(row.reward_list_coin) do
                    local ticket=row.reward_list_ticket[grade]
                    assert(coin[1]==53100 and (not ticket[1] or ticket[1]==54057))
                    table.insert(grades,{coin[2],ticket[2] or 0})
                end
                table.insert(data.grills,{id=id,grades=grades,difficulty=row.difficult})
            end
        end
        return data
    end)()""")
    for field in ('plans', 'puzzles', 'grills', 'tasks'):
        data[field] = {row['id']: row for row in data[field]}
    return data


def _opened(activities: list, now: int) -> set:
    """主活动提供剧情、训练和委托, 首领和小游戏另需关联的子活动开放."""
    rows = {row['activity_id']: row for row in activities if row['activity_id'] in (_MAIN, _BOSS, _PUZZLE, _GRILL)
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = rows.get(_MAIN)
    if not parent or parent['template'] != 284:
        return set()
    children = ((5, _BOSS, 285), (6, _PUZZLE, 287), (7, _GRILL, 286))
    return {1, 2, 3, 4, 8} | {kind for kind, child, template in children
                              if child in parent.get('sub_activity_id_list', ())
                              and rows.get(child, {}).get('template') == template}


def sp_task_activities(activities: list, now: int) -> set[int]:
    """任务展示、累计和领奖均要求主活动有效, 两组子任务另查模板、归属和时间窗."""
    rows = {row['activity_id']: row for row in activities if row['activity_id'] in (_MAIN, 240045, 240046)
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = rows.get(_MAIN)
    if not parent or parent['template'] != 284:
        return set()
    return {_MAIN} | {child for child in (240045, 240046) if child in parent.get('sub_activity_id_list', ())
                      and rows.get(child, {}).get('template') == 4}


def _claimed_wreaths(saved: dict) -> int:
    """只按四项已交付奖励给旧档补进度下限, 不因花环已被使用而回退."""
    return sum(isinstance(row, dict) and row.get('complete_flag') == 1
               for row in (saved.get(str(task)) for task in range(202801, 202805)))


def _update_tasks(user: dict, state: dict, entrust: dict, combat: SPBattleState | None = None,
                  *, jobs: int = 0, grill: bool = False) -> bool:
    """按已校验的累计战绩和本次成功结算推进任务, 不把派遣、取消或退款算作完成."""
    from .gameplay_data import client_catalog
    from .task_progress import advance_activity_task
    now = int(time.time())
    active = sp_task_activities(build_available_activities(), now)
    saved = user.get('tasks', {})
    changed = False
    for task in client_catalog()['tasks']:
        if task['activity_id'] not in active:
            continue
        entry = saved.get(str(task['id']), {})
        if entry.get('complete_flag') or 0 < entry.get('expired_timestamp', 0) <= now:
            continue
        condition, params = task['condition'], task['additional_parameter']
        if condition == 302 and params == [53100]:
            value = entrust['earned']
        elif condition == 302 and params == [53101]:
            value = _claimed_wreaths(saved)
        elif condition == 160001 and jobs:
            value = entry.get('progress', 0) + jobs
        elif condition in (160006, 160008) and grill:
            value = entry.get('progress', 0) + 1
        elif condition == 160004:
            value = int(len(state['cleared']) == len(_rules()['puzzles']))
        elif combat and condition == 160002:
            value = combat.training.get(params[0], {}).get('value', 0)
        elif combat and condition == 160007:
            value = int(any(row['value'] >= params[0] for row in combat.training.values()))
        elif combat and condition == 160003:
            value = int(any(row['stage_id'] == params[0] and row['score'] >= params[1]
                            for row in combat.boss['score_info_list']))
        else:
            continue
        if value > 0:
            changed |= advance_activity_task(saved, task['id'], min(value, task['need']))
    if changed:
        user['tasks'] = saved
    return changed


def _state(user: dict, day: int) -> tuple[dict, bool]:
    """检查存档中的关卡顺序、日程和奖励上限,跨日只保留拼图首通记录."""
    rules = _rules()
    state = user.get('sp_hero_challenge', {'cleared': [], 'day': -1})
    if not isinstance(state, dict) or not isinstance(state.get('cleared'), list):
        raise ValueError('特别挑战存档无效')
    seen = set()
    for stage in state['cleared']:
        puzzle = rules['puzzles'].get(stage) if type(stage) is int else None
        if not puzzle or stage in seen or puzzle['prior'] and puzzle['prior'] not in seen:
            raise ValueError('拼图通关记录无效')
        seen.add(stage)
    if type(state.get('day')) is not int or state['day'] > day:
        raise ValueError('特别挑战日期无效')
    if state['day'] < day:
        state.update(day=day, schedule=[], claimed=False, coins=0, tickets=0)
        user['sp_hero_challenge'] = state
        return state, True
    for key in ('coins', 'tickets'):
        if type(state.get(key)) is not int or not 0 <= state[key] <= rules[key]:
            raise ValueError('烧烤奖励记录无效')
    rows = state.get('schedule')
    if (type(state.get('claimed')) is not bool or not isinstance(rows, list)
            or len(rows) not in (0, rules['slots'])):
        raise ValueError('日程存档无效')
    for index, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.get('index') != index or type(row.get('is_finish')) is not bool
                or type(row.get('schedule_id')) is not int or row['schedule_id'] not in rules['plans']):
            raise ValueError('日程项目无效')
    return state, False


def _schedule_page(state: dict) -> tuple:
    """生成客户端用于恢复日程顺序和完成标记的完整列表."""
    return 83017, dict(activity_id=_MAIN, schedule_list=state['schedule'])


_RUNNING = 3


def _candidates(day: int, refresh: int) -> list:
    """没有官方权重时按业务日及刷新次数轮换配置顺序, 同一批不重复."""
    rules = _rules()
    ids = list(rules['tasks'])
    return [ids[(day + refresh * rules['choices'] + i) % len(ids)] for i in range(rules['choices'])]


def _entrust_state(user: dict, day: int, now: int) -> dict:
    """核对已接委托和候选, 跨日只重置刷新次数和候选, 保留时间及累计纪念品."""
    rules = _rules()
    state = user.get('sp_hero_entrust')
    if 'sp_hero_entrust' not in user:
        state = dict(day=-1, refresh=0, earned=0, jobs=[], choices=[])
    if (not isinstance(state, dict) or any(type(state.get(k)) is not int for k in ('day', 'refresh', 'earned'))
            or not -1 <= state['day'] <= day or not 0 <= state['refresh'] <= rules['limit']
            or not 0 <= state['earned'] <= 2_000_000_000 or not isinstance(state.get('jobs'), list)):
        raise ValueError('委托存档无效')
    choices = state.get('choices')
    if (not isinstance(choices, list) or len(choices) > rules['choices']
            or any(type(i) is not int or i not in rules['tasks'] for i in choices)
            or len(set(choices)) != len(choices)):
        raise ValueError('委托候选无效')
    occupied = set()
    capacity = _capacity(state)
    for job in state['jobs']:
        if not isinstance(job, dict) or any(type(job.get(k)) is not int for k in ('index', 'entrust_id', 'start_time')):
            raise ValueError('委托记录无效')
        index, start = job['index'], job['start_time']
        if (index in occupied or not 1 <= index <= capacity or job['entrust_id'] not in rules['tasks']
                or not 0 <= start <= now or index <= _RUNNING and not start
                or index > _RUNNING and start and _end(job) > now):
            raise ValueError('委托槽位无效')
        occupied.add(index)
    if any(not job['start_time'] for job in state['jobs']) and not occupied.issuperset(range(1, _RUNNING + 1)):
        raise ValueError('存在空闲运行格的等待队列无效')
    if state['day'] != day:
        state.update(day=day, refresh=0, choices=_candidates(day, 0))
    user['sp_hero_entrust'] = state
    return state


def _capacity(state: dict) -> int:
    """前三格直接运行, 其余等待格按历史累计获得量解锁."""
    return _RUNNING + sum(state['earned'] >= line['goal'] for line in _rules()['lines'])


def _end(job: dict) -> int:
    """按委托配置的分钟数换算完成时间."""
    return job['start_time'] + _rules()['tasks'][job['entrust_id']]['duration']


def _advance(state: dict, now: int) -> None:
    """按接取顺序把等待任务换入最早空出的运行格, 已完成的任务保留至领奖."""
    jobs = state['jobs']
    for job in jobs:
        if job['start_time']:
            continue
        ready = [row for row in jobs if row['index'] <= _RUNNING and _end(row) <= now]
        if not ready:
            break
        done = min(ready, key=lambda row: (_end(row), row['index']))
        job['start_time'] = _end(done)
        done['index'], job['index'] = job['index'], done['index']


def _history(state: dict) -> tuple:
    """同步客户端用于判断等待槽位的三个历史条件."""
    return 51001, dict(data_list=[dict(id=line['id'], data=state['earned']) for line in _rules()['lines']])


def _entrust_request(state: dict, command: int, request: dict, now: int, response: dict) -> tuple:
    """在账号副本处理刷新, 派遣, 撤销, 加速和批量领取, 由调用者统一结算库存."""
    rules = _rules()
    jobs, choices = state['jobs'], state['choices']
    index = request.get('index')
    costs, items = [], []
    if command == 83007:
        if state['refresh'] >= rules['limit']:
            raise ValueError('委托刷新次数不足')
        if state['refresh'] >= rules['free']:
            costs = rules['refresh']
        state['refresh'] += 1
        response['entrust_id_list'] = state['choices'] = _candidates(state['day'], state['refresh'])
        return costs, items
    # 加速前先核验原槽位, 避免到期换槽后误扣下一项委托的券.
    if command != 83018:
        _advance(state, now)
    slots = {row['index']: row for row in jobs}
    job = slots.get(index)
    if command == 83009:
        task = request['entrust_id']
        if job or not 1 <= index <= _capacity(state) or task not in choices:
            raise ValueError('委托槽位或候选无效')
        if index > _RUNNING and any(i not in slots or _end(slots[i]) <= now for i in range(1, _RUNNING + 1)):
            raise ValueError('请先处理运行中的委托')
        costs = rules['tasks'][task]['cost']
        choices.remove(task)
        jobs.append(dict(index=index, entrust_id=task, start_time=now if index <= _RUNNING else 0))
    elif command == 83011:
        if not job or job['start_time']:
            raise ValueError('只能撤销等待中的委托')
        items = rules['tasks'][job['entrust_id']]['cost']
        jobs.remove(job)
    elif command == 83018:
        count = request['use_cnt']
        if not job or not job['start_time'] or not 0 < count <= (_end(job) - now + rules['speed'] - 1) // rules['speed']:
            raise ValueError('加速数量无效')
        costs = [(54057, count)]
        job['start_time'] -= min(_end(job) - now, count * rules['speed'])
        _advance(state, now)
    elif command == 83013:
        indexes = request.get('index_list', [])
        if not indexes or len(set(indexes)) != len(indexes):
            raise ValueError('委托领取列表无效')
        for key in indexes:
            row = slots.get(key)
            if not row or not row['start_time'] or _end(row) > now:
                raise ValueError('委托尚未完成')
            items.extend(rules['tasks'][row['entrust_id']]['rewards'])
            jobs.remove(row)
    elif command != 83040:
        raise ValueError('未知委托请求')
    response['begin_entrust_list'] = jobs
    return costs, items


def _battle_pages(user: dict, state: dict, entrust: dict, combat: SPBattleState, training: bool = False) -> list:
    """先同步战绩任务, 首领状态先于整页缓存, 随后恢复刚完成的日程."""
    progress = combat.save(user)
    _update_tasks(user, state, entrust, combat)
    page = dict(activity_id=_MAIN, begin_entrust_list=entrust['jobs'], entrust_id_list=entrust['choices'],
                entrust_refresh_times=entrust['refresh'], **progress)
    pushes = [_history(entrust), (83020, combat.boss), (83016, page), _schedule_page(state)]
    if training:
        pushes.append((83015, dict(activity_id=_MAIN, train_list=progress['train_list'])))
    return pushes


def sp_challenge_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """登录和跨日恢复章节、训练、首领、委托、日程及小游戏, 只重置每日记录."""
    now = int(time.time())
    opened = _opened(activities, now)
    if not opened:
        return []
    state, changed = _state(user, business_day(now))
    if daily and not changed:
        return []
    try:
        entrust = _entrust_state(user, state['day'], now)
        combat = sp_battle_state(user, state['day'], 5 in opened)
    except ValueError:
        return []
    _advance(entrust, now)
    pushes = _battle_pages(user, state, entrust, combat)
    if 6 in opened and not daily:
        pushes.append((83021, dict(stage_completed_list=state['cleared'])))
    if 7 in opened:
        pushes.append((83026, dict(reward_record=state['coins'], ticket_record=state['tickets'])))
    return pushes


def _set_schedule(state: dict, rows: list, opened: set, combat: SPBattleState) -> None:
    """替换未完成格, 核验剧情解锁、周末首领及两类一次性关卡的剩余容量."""
    rules = _rules()
    slots = {row['index']: row for row in state['schedule'] if row['is_finish']}
    remaining = len(rules['puzzles']) - len(state['cleared'])
    story = combat.story_left()
    for row in rows:
        index, plan = row['index'], rules['plans'].get(row['schedule_id'])
        if (not plan or plan['kind'] not in opened or row['is_finish']
                or not 1 <= index <= rules['slots'] or index in slots):
            raise ValueError('日程选择无效')
        if plan['kind'] == 1:
            story -= 1
        elif 2 <= plan['kind'] <= 5 and combat.story_left():
            raise ValueError('日程尚未解锁')
        elif plan['kind'] == 5 and not combat.boss['is_start']:
            raise ValueError('首领日程未开放')
        elif plan['kind'] == 6:
            remaining -= 1
        slots[index] = dict(index=index, schedule_id=plan['id'], is_finish=False)
    if not rows or len(slots) != rules['slots'] or min(remaining, story) < 0:
        raise ValueError('日程未填满或超过剩余关卡数')
    state['schedule'] = [slots[index] for index in sorted(slots)]


def _finish_one(state: dict, kind: int) -> bool:
    """一次结算只完成第一个匹配的未完成日程."""
    for row in state['schedule']:
        if not row['is_finish'] and _rules()['plans'][row['schedule_id']]['kind'] == kind:
            row['is_finish'] = True
            return True
    return False


def _battle_context(user: dict, common: dict, now: int) -> tuple:
    """找本场可推进的日程, 剧情重玩不占用下一个首通槽位."""
    opened = _opened(build_available_activities(), now)
    if not opened:
        raise ValueError('特别挑战未开放')
    state, _ = _state(user, business_day(now))
    combat = sp_battle_state(user, state['day'], 5 in opened)
    stage = combat.stage(common)
    kind = stage['kind']
    slot = 0
    if kind != 1 or stage['id'] not in combat.story:
        plans = _rules()['plans']
        slot = next((row['index'] for row in state['schedule'] if not row['is_finish']
                     and plans[row['schedule_id']]['kind'] == kind), 0)
        if kind == 1 and not slot:
            raise ValueError('没有未完成的剧情日程')
    return state, combat, stage, slot


def prepare_sp_challenge_battle(user: dict, common: dict) -> tuple[int, int]:
    """开战时绑定业务日及匹配格, 未安排的训练或首领战不冒领日程积分."""
    state, _, _, slot = _battle_context(user, common, int(time.time()))
    return state['day'], slot


def settle_sp_challenge_battle(user: dict, battle: dict, won: bool, info: dict) -> tuple[list, list]:
    """只对新胜局推进一次日程和奖励, 纪念品同步计入委托的累计解锁条件."""
    now = int(time.time())
    state, combat, stage, slot = _battle_context(user, battle['common'], now)
    if (battle.get('sp_day') != state['day'] or battle.get('sp_slot') != slot
            or battle['config']['id'] != stage['id']):
        raise ValueError('特别挑战已跨日、日程变化或关卡不匹配')
    if not won:
        return [], []
    items = combat.complete(stage, info)
    if slot:
        state['schedule'][slot - 1]['is_finish'] = True
    entrust = _entrust_state(user, state['day'], now)
    _advance(entrust, now)
    earned = sum(item['num'] for item in items if item['id'] == 53100)
    entrust['earned'] = min(2_000_000_000, entrust['earned'] + earned)
    return items, _battle_pages(user, state, entrust, combat, 2 <= stage['kind'] <= 4)


def sp_challenge_request(user: dict, command: int, request: dict) -> tuple:
    """按章节进度安排日程, 在账号副本结算委托和小游戏并同步任务与实际收支."""
    now = int(time.time())
    opened = _opened(build_available_activities(), now)
    if not opened or command not in (83022, 83024) and request.get('activity_id') != _MAIN:
        raise ValueError('特别挑战未开放')
    rules = _rules()
    state, _ = _state(user, business_day(now))
    response, pushes, items, costs = dict(result=0), [], [], []
    if command == 83003:
        combat = sp_battle_state(user, state['day'], 5 in opened)
        _set_schedule(state, request.get('schedule_info_list', []), opened, combat)
        return response, pushes
    entrust = _entrust_state(user, state['day'], now)
    if command in (83007, 83009, 83011, 83013, 83018, 83040):
        costs, items = _entrust_request(entrust, command, request, now, response)
        if command == 83009 and _finish_one(state, 8):
            pushes.append(_schedule_page(state))
    elif command == 83005:
        score = sum(rules['plans'][row['schedule_id']]['score'] for row in state['schedule'] if row['is_finish'])
        if state['claimed'] or score < rules['goal']:
            raise ValueError('日程积分不足或已经领取')
        state['claimed'], items = True, rules['daily']
    elif command == 83024:
        stage, result, auto = request['stage_id'], request['result'], request['auto_completed']
        puzzle = rules['puzzles'].get(stage)
        cleared = state['cleared']
        if (6 not in opened or not puzzle or puzzle['prior'] and puzzle['prior'] not in cleared
                or result not in (1, 4) or auto not in (0, 1) or result == 4 and auto):
            raise ValueError('拼图关卡或结算参数无效')
        if stage not in cleared:
            if result == 1:
                if not _finish_one(state, 6):
                    raise ValueError('没有未完成的拼图日程')
                cleared.append(stage)
                items = puzzle['reward']
                pushes.append(_schedule_page(state))
            elif not any(not row['is_finish'] and rules['plans'][row['schedule_id']]['kind'] == 6
                         for row in state['schedule']):
                raise ValueError('没有未完成的拼图日程')
        elif auto:
            raise ValueError('已完成的拼图不能自动完成')
        if auto:
            costs = [(53100, rules['cost'])]
        response.update(stage_id=stage, finished_list=cleared)
    elif command == 83022:
        stage, grade = rules['grills'].get(request['stage_id']), request['grade_id']
        if (7 not in opened or not stage or request['hero_id'] != rules['hero'] or request['result'] != 1
                or not 1 <= grade <= len(stage['grades'])):
            raise ValueError('烧烤结算参数无效')
        if _finish_one(state, 7):
            pushes.append(_schedule_page(state))
        for (key, item), amount in zip((('coins', 53100), ('tickets', 54057)), stage['grades'][grade - 1]):
            quantity = min(amount, rules[key] - state[key])
            if quantity:
                state[key] += quantity
                items.append((item, quantity))
        response.update(reward_recode=state['coins'], ticket_recode=state['tickets'])
    else:
        raise ValueError('未知特别挑战请求')
    if costs:
        spend_items(user, [dict(id=item, num=num) for item, num in costs])
    if items:
        rewards = give_items(user, [dict(id=item, num=num) for item, num in items])
        if command != 83011:
            response['reward_list'] = rewards
            coins = sum(row['num'] for row in rewards if row['id'] == 53100)
            if coins:
                entrust['earned'] = min(2_000_000_000, entrust['earned'] + coins)
                pushes.append(_history(entrust))
    if command in (83005, 83013, 83022, 83024):
        from .gameplay_data import task_data
        jobs = len(request['index_list']) if command == 83013 else 0
        if _update_tasks(user, state, entrust, jobs=jobs, grill=command == 83022):
            pushes.append((28001, task_data(user)))
    if costs or items:
        pushes.extend(inventory_pushes(user))
    return response, pushes
