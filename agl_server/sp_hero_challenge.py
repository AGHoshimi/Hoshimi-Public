"""薇儿丹蒂特别挑战的每日日程、演绎行乐与闲暇时刻."""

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
    """从客户端读取两类小游戏的前置、奖励档位和日程积分."""
    data = read_client_data("""(function()
        local settings=require('GameSetting')
        local function value(key) return settings['activity_hero_challenge_'..key].value[1] end
        local main=require('ActivityHeroChallengeCfg')[242841]
        local data={hero=main.hero_id,daily=main.daily_award,slots=value('schedule_limit'),
            goal=value('schedule_award_point_limit'),cost=value('color_cost'),
            coins=value('barbecue_coin_limit'),tickets=value('barbecue_ticket_limit'),
            plans={},puzzles={},grills={}}
        local plans=require('ActivityHeroChallengeScheduleCfg')
        for _,id in ipairs(plans.all) do
            local row=plans[id]
            if row.activity_id==242841 and (row.server_type==6 or row.server_type==7) then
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
    for field in ('plans', 'puzzles', 'grills'):
        data[field] = {row['id']: row for row in data[field]}
    return data


def _opened(activities: list, now: int) -> set:
    """只有主活动与关联子活动同时在开放窗口内才提供对应小游戏."""
    rows = {row['activity_id']: row for row in activities if row['activity_id'] in (_MAIN, _PUZZLE, _GRILL)
            and row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = rows.get(_MAIN)
    if not parent or parent['template'] != 284:
        return set()
    return {kind for kind, child, template in ((6, _PUZZLE, 287), (7, _GRILL, 286))
            if child in parent['sub_activity_id_list'] and rows.get(child, {}).get('template') == template}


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


def sp_challenge_pushes(user: dict, activities: list, daily: bool = False) -> list:
    """先初始化主活动再下发日程,按子活动开放范围同步首通和每日奖励记录."""
    now = int(time.time())
    opened = _opened(activities, now)
    if not opened:
        return []
    state, changed = _state(user, business_day(now))
    if daily and not changed:
        return []
    pushes = [(83016, dict(activity_id=_MAIN, begin_entrust_list=[], entrust_id_list=[],
                          entrust_refresh_times=0, passed_chapter_level_list=[], train_list=[], challenge_times=0)),
              _schedule_page(state)]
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
    """在账号副本结算日程和小游戏,按实际奖励与消耗同步库存."""
    now = int(time.time())
    opened = _opened(build_available_activities(), now)
    if not opened or command in (83003, 83005) and request['activity_id'] != _MAIN:
        raise ValueError('特别挑战未开放')
    rules = _rules()
    state, _ = _state(user, business_day(now))
    response, pushes, items, spent = dict(result=0), [], [], False
    if command == 83003:
        _set_schedule(state, request.get('schedule_info_list', []), opened)
        return response, pushes
    if command == 83005:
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
            spend_items(user, [dict(id=53100, num=rules['cost'])])
            spent = True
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
    response['reward_list'] = give_items(user, [dict(id=item, num=num) for item, num in items]) if items else []
    if spent or items:
        pushes.extend(inventory_pushes(user))
    return response, pushes
