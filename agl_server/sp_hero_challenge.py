"""薇儿丹蒂特别挑战的每日日程, 故地重游委托, 演绎行乐与闲暇时刻."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day

_MAIN, _PUZZLE, _GRILL = 242841, 242871, 242861


@lru_cache(maxsize=1)
def _rules() -> dict:
    """读取小游戏, 委托费用与时限, 槽位条件及日程积分."""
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
            if row.activity_id==242841 and (row.server_type==6 or row.server_type==7 or row.server_type==8) then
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
                table.insert(data.grills,{id=id,grades=grades})
            end
        end
        return data
    end)()""")
    for field in ('plans', 'puzzles', 'grills', 'tasks'):
        data[field] = {row['id']: row for row in data[field]}
    return data


def _opened(activities: list, now: int) -> set:
    """委托依赖主活动, 两类小游戏另需各自关联的子活动同时开放."""
    rows = {row['activity_id']: row for row in activities if row['activity_id'] in (_MAIN, _PUZZLE, _GRILL)
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = rows.get(_MAIN)
    if not parent or parent['template'] != 284:
        return set()
    return {8} | {kind for kind, child, template in ((6, _PUZZLE, 287), (7, _GRILL, 286))
                  if child in parent.get('sub_activity_id_list', ()) and rows.get(child, {}).get('template') == template}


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


def sp_challenge_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """登录和跨日按业务日恢复委托队列, 累计条件, 日程及小游戏记录."""
    now = int(time.time())
    opened = _opened(activities, now)
    if not opened:
        return []
    state, changed = _state(user, business_day(now))
    if daily and not changed:
        return []
    try:
        entrust = _entrust_state(user, state['day'], now)
    except ValueError:
        return []
    _advance(entrust, now)
    pushes = [_history(entrust),
              (83016, dict(activity_id=_MAIN, begin_entrust_list=entrust['jobs'], entrust_id_list=entrust['choices'],
                           entrust_refresh_times=entrust['refresh'], passed_chapter_level_list=[], train_list=[],
                           challenge_times=0)), _schedule_page(state)]
    if 6 in opened and not daily:
        pushes.append((83021, dict(stage_completed_list=state['cleared'])))
    if 7 in opened:
        pushes.append((83026, dict(reward_record=state['coins'], ticket_record=state['tickets'])))
    return pushes


def _set_schedule(state: dict, rows: list, opened: set) -> None:
    """接受未完成格子的完整替换,已完成的格子和首通容量由服务端保留."""
    rules = _rules()
    slots = {row['index']: row for row in state['schedule'] if row['is_finish']}
    remaining = len(rules['puzzles']) - len(state['cleared'])
    for row in rows:
        index, plan = row['index'], rules['plans'].get(row['schedule_id'])
        if (not plan or plan['kind'] not in opened or row['is_finish']
                or not 1 <= index <= rules['slots'] or index in slots):
            raise ValueError('日程选择无效')
        if plan['kind'] == 6:
            remaining -= 1
        slots[index] = dict(index=index, schedule_id=plan['id'], is_finish=False)
    if not rows or len(slots) != rules['slots'] or remaining < 0:
        raise ValueError('日程未填满或超过剩余关卡数')
    state['schedule'] = [slots[index] for index in sorted(slots)]


def _finish_one(state: dict, kind: int) -> bool:
    """一次结算只完成第一个匹配的未完成日程."""
    for row in state['schedule']:
        if not row['is_finish'] and _rules()['plans'][row['schedule_id']]['kind'] == kind:
            row['is_finish'] = True
            return True
    return False


def sp_challenge_request(user: dict, command: int, request: dict) -> tuple:
    """在账号副本结算日程, 委托及小游戏, 按实际收支同步累计条件及库存."""
    now = int(time.time())
    opened = _opened(build_available_activities(), now)
    if not opened or command not in (83022, 83024) and request.get('activity_id') != _MAIN:
        raise ValueError('特别挑战未开放')
    rules = _rules()
    state, _ = _state(user, business_day(now))
    response, pushes, items, costs = dict(result=0), [], [], []
    if command == 83003:
        _set_schedule(state, request.get('schedule_info_list', []), opened)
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
    if costs or items:
        pushes.extend(inventory_pushes(user))
    return response, pushes
