"""新版战棋的地图进入, 普通移动, 迷雾, 骰子和探索奖励."""

from functools import lru_cache
import json
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, inventory_pushes
from .client_text_assets import client_texts
from .gameplay_protocol import read_client_data
from .server_clock import business_day


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取地图、属性、技能与交换的骰子限制及已知拾取事件."""
    rules = read_client_data("""(function()
    local levels=require('NewWarChessLevelCfg')
    local activities=require('ActivityCfg')
    local settings=require('NewWarChessGameSettingCfg')[1]
    local result={levels={},attrs={},floors={},objects={},events={},
        recovery=settings.new_warchess_recover[1],rate=settings.new_warchess_move_explore_point}
    for _,id in ipairs(levels.all) do
        local r=levels[id]
        table.insert(result.levels,{id=id,child=r.activity,parent=activities.get_id_list_by_sub_activity_list[r.activity][1],
            front=r.front_level_id,x=r.init_pos[1],z=r.init_pos[2],goals=r.explore,rewards=r.reward})
    end
    for _,r in pairs(require('NewWarChessAttributeCfg')) do
        if type(r)=='table' and r.id then table.insert(result.attrs,{id=r.id,value=r.default,cap=r.max}) end
    end
    table.sort(result.attrs,function(a,b) return a.id<b.id end)
    local skills=require('NewWarChessDiceSkillCfg')
    local inputs=require('NewWarChessDiceEventCfg')
    local dice=require('NewWarChessDiceCfg')
    local function diceSlots(diceType)
        local slots={}
        for _,key in ipairs(inputs[diceType].dice_configuration) do
            local slot=dice[key]
            table.insert(slots,{min=slot.input_range[1],max=slot.input_range[2],kind=slot.limit_type})
        end
        return slots
    end
    result.skills={}
    for _,id in ipairs(skills.all) do
        local rule=skills[id]
        if rule.dice_type>0 and rule.use_limit>0 then
            table.insert(result.skills,{id=id,limit=rule.use_limit,slots=diceSlots(rule.dice_type)})
        end
    end
    local choices=require('NewWarChessChanceItemCfg')
    local pools=require('NewWarChessEventPoolCfg')
    result.trade={}
    for _,id in ipairs({211001,211002,211011,211021}) do
        local item=choices[id]
        if item and pools[item.new_warchess_event] then
            local slots=item.dice_type>0 and diceSlots(item.dice_type) or nil
            table.insert(result.trade,{id=id,slots=slots,jump=item.jump_event,pool=item.new_warchess_event,
                commands=pools[item.new_warchess_event].params})
        end
    end
    local hex=require('NewWarChessHexCfg')
    for _,id in ipairs(hex.all) do
        local r=hex[id]
        if r.walkable==1 then table.insert(result.floors,{id=id,height=r.height,cost=math.max(0,r.penalty)}) end
    end
    local thing=require('NewWarChessThingCfg')
    for _,id in ipairs(thing.all) do if thing[id].walkable==1 then table.insert(result.objects,id) end end
    local events=require('NewWarChessEventPoolCfg')
    for _,id in ipairs(events.all) do
        local p=events[id].params
        if #p==3 and p[1][1]==10026 and p[1][2]==10 and p[3][1]==10004
            and (p[2][1]==10006 and p[2][2]==1 or p[2][1]==10015 and #p[2][2]==1) then
            table.insert(result.events,{id=id,points=p[1][3],die=p[2][1]==10015 and p[2][2][1] or 0,replace=p[3][2]})
        end
    end
    return result
end)()""")
    for key in ('levels', 'attrs', 'floors', 'events', 'skills', 'trade'):
        rules[key] = {row['id']: row for row in rules[key]}
    return rules


@lru_cache(maxsize=6)
def _board(chapter: int) -> tuple:
    """只在进入或操作地图时读取本机资源, 验证完整网格和出生点."""
    try:
        raw = client_texts('combattle/map/newchess.ys')[str(chapter)]
        data = json.loads(raw.decode('utf-8-sig'))
    except (ImportError, KeyError, OSError) as error:
        raise ValueError('本机缺少新版战棋地图') from error
    width, height = int(data['width']), int(data['height'])
    cells = {(r['x'], r['z']): r for r in data['mapInfo']}
    level = _catalog()['levels'][chapter]
    if (int(data['id']) != chapter or len(cells) != len(data['mapInfo']) or len(cells) != width * height
            or (level['x'], level['z']) not in cells or any(
                not 0 <= x < width or not 0 <= z < height for x, z in cells)):
        raise ValueError('新版战棋地图数据无效')
    return width, cells, data['extendInfo']


def _opened(activities: list, now: int) -> dict:
    """只选择主活动和对应关卡子活动均在开放期内的章节."""
    active = {r['activity_id']: r['template'] for r in activities if r['template'] in (246, 247)
              and r['state'] == 1 and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}
    if 246 not in active.values():
        return {}
    return {i: r for i, r in _catalog()['levels'].items()
            if active.get(r['parent']) == 246 and active.get(r['child']) == 247}


def _balance(row: dict, day: int) -> int:
    """从上次落盘的业务日计算恢复量, 登录只读时不改变恢复起点."""
    cfg = _catalog()
    return min(cfg['attrs'][1]['cap'], row['move'] + max(0, day - row['day']) * cfg['recovery'])


def new_chess_pushes(user: dict, activities: list) -> list:
    """按配置顺序恢复本期各地图探索进度和已领百分比."""
    now = int(time.time())
    opened = _opened(activities, now)
    if not opened:
        return []
    chapters = user.get('new_warchess', {}).get('chapters', {})
    day = business_day(now)
    return [(80115, {'value_list': [
        dict(chapter_id=i, explore_value=r['explore'], move_value=_balance(r, day),
             is_finish=r['complete'], value_list=r['claimed'])
        for i in opened if (r := chapters.get(str(i))) is not None]})]


def _skills(row: dict) -> dict:
    """仅恢复本章已持有的限次技能, 不接受重复编号或越界使用记录."""
    rules = _catalog()['skills']
    entries = row.get('skill', [])
    if not isinstance(entries, list):
        raise ValueError('战棋技能存档无效')
    skills = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('战棋技能记录无效')
        skill, times = entry.get('id'), entry.get('times')
        if (type(skill) is not int or skill not in rules or skill in skills
                or type(times) is not int or not 0 <= times <= rules[skill]['limit']):
            raise ValueError('战棋技能编号或次数无效')
        skills[skill] = entry
    return skills


def _skill_output(skill: int, selected: list[int]) -> list[int]:
    """按技能描述生成新骰子, 重掷和拆分按合法点数均匀选择."""
    first = selected[0]
    if skill == 1:
        return [secrets.randbelow(6) + 1]
    if skill == 2:
        return [first - 1]
    if skill == 3 and sum(selected) <= 6:
        return [sum(selected)]
    if skill == 4 and first < 6:
        return [first + 1]
    if skill == 5:
        return [first, first]
    if skill == 6:
        return [first * 2]
    if skill == 7:
        part = secrets.randbelow(first - 1) + 1
        return [part, first - part]
    if skill == 8 and first > 1:
        return [secrets.randbelow(first - 1) + 1]
    if skill == 10:
        return [7 - first]
    if skill == 11:
        return [first // 2, first // 2]
    raise ValueError('战棋技能无法生成有效骰子')


def _consume_dice(row, selected, slots):
    """技能和交换共用逐槽校验, 重复点数按实际持有颗数核销."""
    if len(selected) != len(slots):
        raise ValueError('战棋骰子数量不符')
    attrs = _catalog()['attrs']
    dice = row.get('dice')
    if (not isinstance(dice, list) or len(dice) > attrs[2]['value']
            or any(type(value) is not int or not 1 <= value <= 6 for value in dice)):
        raise ValueError('战棋骰子存档无效')
    for value, slot in zip(selected, slots):
        if (value not in dice or not slot['min'] <= value <= slot['max']
                or slot['kind'] == 6 and value % 2):
            raise ValueError('未持有该骰子或点数不符')
        dice.remove(value)


def _use_skill(row: dict, request: dict) -> list[int]:
    """使用一次技能, 满仓时按基础倍率兑换移动力."""
    cfg = _catalog()
    skill, selected = request['skill_id'], request['dice_list']
    entry = _skills(row).get(skill)
    rule = cfg['skills'].get(skill)
    if not entry or entry['times'] >= rule['limit'] or not selected:
        raise ValueError('战棋技能不可用')
    _consume_dice(row, selected, rule['slots'])
    dice, attrs = row['dice'], cfg['attrs']
    output = _skill_output(skill, selected)
    for value in output:
        if len(dice) < attrs[2]['value']:
            dice.append(value)
        else:
            row['move'] = min(attrs[1]['cap'], row['move'] + value * attrs[9]['value'] // 1000)
    entry['times'] += 1
    return output


def _trade_page(row, cells):
    """从当前机遇和实际地块恢复可选项, 不接受客户端指定的后续页."""
    trade = row.get('trade')
    if 'trade' not in row:
        return dict(chance_id=0, pos=dict(x=0, z=0), choose_list=[])
    if not isinstance(trade, dict) or any(type(trade.get(key)) is not int for key in ('x', 'z', 'chance_id')):
        raise ValueError('战棋交换记录无效')
    objects = _objects(row)
    point = dict(x=trade['x'], z=trade['z'])
    cell = cells.get((point['x'], point['z']), {})
    chance = trade['chance_id']
    options = {21100: (211001, 211002), 21101: (211011,), 21102: (211021,)}.get(chance)
    if (not options or _distance(row, point) != 1 or cell.get('objectClickParamList') != [21100]
            or any(change['pos'] == point and change['tag'] == -1 for change in objects)
            or any(key not in _catalog()['trade'] for key in options)):
        raise ValueError('战棋交换目标不可用')
    return dict(chance_id=chance, pos=point, choose_list=[dict(id=key, state=0, is_pre=0) for key in options])


def _objects(row):
    """校验新版战棋物件变更列表, 损坏存档按业务错误拒绝."""
    objects = row.get('object', [])
    if not isinstance(objects, list):
        raise ValueError('新版战棋物件存档无效')
    for change in objects:
        if (not isinstance(change, dict) or not isinstance(change.get('pos'), dict)
                or type(change['pos'].get('x')) is not int or type(change['pos'].get('z')) is not int
                or type(change.get('tag')) is not int):
            raise ValueError('新版战棋物件存档无效')
    return objects


def _finish_task(row, request):
    """完成已有进度且无需后续事件的新版战棋任务 17."""
    task_id = request['task_id']
    if task_id != 17:
        raise ValueError('新版战棋任务完成事件尚未支持')
    tasks = row.get('task')
    if not isinstance(tasks, list):
        raise ValueError('新版战棋任务存档无效')
    for index, task in enumerate(tasks):
        if (not isinstance(task, dict) or type(task.get('id')) is not int
                or type(task.get('progress')) is not int):
            raise ValueError('新版战棋任务存档无效')
        if task['id'] == task_id:
            if task['progress'] < 1:
                raise ValueError('新版战棋任务尚未完成')
            del tasks[index]
            return
    raise ValueError('新版战棋任务不存在')


def _trade(row, cells, command, request):
    """按相邻商人的交换和告别事件推进, 结算前保存选择页以防断线重复兑换."""
    if command == 80102:
        point = request['pos']
        if request['is_far'] or 'trade' in row:
            raise ValueError('战棋交换距离或当前状态无效')
        _consume_dice(row, [], [])
        if len(row['dice']) < 3 and 1 not in row['dice']:
            raise ValueError('没有可用于交换的骰子')
        row['trade'] = dict(x=point['x'], z=point['z'], chance_id=21100)
    page = _trade_page(row, cells)
    page.pop('pos')
    if command == 80102:
        return [(80051, page)]
    choice = request['choose_id']
    if not any(option['id'] == choice for option in page['choose_list']):
        raise ValueError('战棋交换选项无效')
    rule = _catalog()['trade'][choice]
    _consume_dice(row, request['dice_list'], rule.get('slots', []))
    previous = row['explore']
    events = []
    for args in rule['commands']:
        params = []
        if args == [10006, 3]:
            params = [secrets.randbelow(6) + 1 for _ in range(3)]
            row['dice'].extend(params)
        elif args[:2] == [10026, 1]:
            row['move'] = min(_catalog()['attrs'][1]['cap'], row['move'] + args[2])
        elif args[:2] == [10026, 10]:
            row['explore'] = min(100, row['explore'] + args[2])
        elif args == [10013]:
            trade = row.pop('trade')
            _objects(row).append(dict(pos=dict(x=trade['x'], z=trade['z']), tag=-1, rotation=0))
        else:
            raise ValueError('尚未支持该战棋交换事件')
        events.append(dict(event_pool=[dict(type=1, integer=value) for value in args], params=params))
    pushes = [(80059, {'event_pool': dict(type=5, param=[choice], event_pool_id=rule['pool'], event_list=events)})]
    if rule['jump'][0] == 1:
        row['trade']['chance_id'] = rule['jump'][1]
        page = _trade_page(row, cells)
        page.pop('pos')
        pushes.append((80051, page))
    if row['explore'] != previous:
        pushes.append((80057, {'exchange_point': row['explore']}))
    return pushes


def _map_page(row: dict, cells: dict) -> dict:
    """恢复位置、迷雾、技能、当前交换选项和已变更的地块及物件."""
    cfg = _catalog()
    attrs = {i: r['value'] for i, r in cfg['attrs'].items()}
    attrs.update({1: row['move'], 10: row['explore'], 11: 1, 12: row['complete']})
    objects = _objects(row)
    return dict(pos=dict(x=row['x'], z=row['z']), direction=0, fog=row['fog'], dice=row['dice'],
                skill=[dict(id=key, times=entry['times']) for key, entry in _skills(row).items()],
                choose_list=_trade_page(row, cells), object=objects,
                floor=row['floor'], attribute=[dict(id=i, value=v) for i, v in attrs.items()])


def _distance(row: dict, point: dict) -> int:
    """按六向轴坐标计算步数."""
    x, z = point['x'] - row['x'], point['z'] - row['z']
    return max(abs(x), abs(z), abs(x-z))


def _pickup(row: dict, point: dict, event: dict, extension: dict) -> tuple:
    """首次拾取按配置增加探索值, 记录骰子或转为移动力并替换地块."""
    cfg = _catalog()
    die = event['die'] or secrets.randbelow(6) + 1
    row['explore'] = min(100, row['explore'] + event['points'])
    if len(row['dice']) >= cfg['attrs'][2]['value']:
        row['move'] = min(cfg['attrs'][1]['cap'], row['move'] + die)
    else:
        row['dice'].append(die)
    row['floor'].append(dict(pos=point, tag=extension['typeID'], state=extension['status'],
                             rotation=extension['rotationY']))
    commands = [[10026, 10, event['points']], [10006, 1], [10004, event['replace']]]
    events = [dict(event_pool=[dict(type=1, integer=n) for n in args], params=[die] if args[0] == 10006 else [])
              for args in commands]
    return 80059, {'event_pool': dict(type=3, param=[point['x'], point['z']], event_pool_id=event['id'],
                                      event_list=events)}


def _move(row: dict, point: dict, board: tuple) -> list:
    """扣除相邻地块移动力, 已移除的商人不再阻拦通行."""
    cfg = _catalog()
    _, cells, extensions = board
    old, new = (row['x'], row['z']), (point['x'], point['z'])
    if _distance(row, point) != 1 or new not in cells:
        raise ValueError('新版战棋目标不是相邻格')
    changed = {(r['pos']['x'], r['pos']['z']): r['tag'] for r in row['floor']}
    tile = cells[new]
    src = cfg['floors'].get(changed.get(old, cells[old]['typeID']))
    dst = cfg['floors'].get(changed.get(new, tile['typeID']))
    if (not src or not dst or src['height'] != dst['height'] or dst['cost'] > row['move']
            or (tile['objectTypeID'] and tile['objectTypeID'] not in cfg['objects']
                and not any(change['pos'] == point and change['tag'] == -1 for change in _objects(row)))
            or tile.get('objectEnterParamList') or cells[old]['exitParamList'] or cells[old].get('objectExitParamList')):
        raise ValueError('地块不可通行或移动力不足')
    pushes = []
    previous = row['explore']
    row.update(x=new[0], z=new[1], move=row['move'] - dst['cost'])
    if new not in changed and tile['enterParamList']:
        event = cfg['events'].get(tile['enterParamList'][0])
        if len(tile['enterParamList']) != 1 or not event or not 1 <= event['replace'] <= len(extensions):
            raise ValueError('尚未支持该战棋地块事件')
        pushes.append(_pickup(row, point, event, extensions[event['replace']-1]))
    steps, gain = cfg['rate']
    count, row['spent'] = divmod(row['spent'] + dst['cost'], steps)
    row['explore'] = min(100, row['explore'] + count * gain)
    if row['explore'] != previous:
        pushes.append((80057, {'exchange_point': row['explore']}))
    return pushes


def new_chess_request(user: dict, command: int, req: dict) -> tuple:
    """在账号副本校验前置、技能、迷雾视野和奖励门槛, 失败不提交任何进度."""
    now = int(time.time())
    day = business_day(now)
    state = user.setdefault('new_warchess', {'chapters': {}})
    chapters = state['chapters']
    chapter = req.get('chapter_id', state.get('current', 0))
    level = _opened(build_available_activities(), now).get(chapter)
    if not level or level['front'] and chapters.get(str(level['front']), {}).get('complete') != 1:
        raise ValueError('新版战棋章节未开放或前置未完成')
    row = chapters.get(str(chapter))
    if command == 80116:
        values = req['value_list']
        if (not row or req['activity_id'] != level['child'] or not values or len(set(values)) != len(values)
                or any(n not in level['goals'] or n > row['explore'] or n in row['claimed'] for n in values)):
            raise ValueError('新版战棋探索奖励无效或已领取')
        items = [dict(id=i, num=n) for v in values for i, n in level['rewards'][level['goals'].index(v)]]
        grant_rewards(user, items)
        row['claimed'].extend(values)
        return dict(result=0, item_list=items), [], inventory_pushes(user)
    width, cells, extensions = _board(chapter)
    if command == 80030 and row is None:
        row = chapters[str(chapter)] = dict(x=level['x'], z=level['z'], move=_catalog()['attrs'][1]['value'],
            day=day, spent=0, explore=0, complete=0, claimed=[], dice=[], floor=[], fog=[0]*((len(cells)+31)//32))
    if not row or (row['x'], row['z']) not in cells or len(row['fog']) != (len(cells)+31)//32:
        raise ValueError('新版战棋地图进度无效')
    row.update(move=_balance(row, day), day=day)
    before = []
    if command == 80030:
        state['current'] = chapter
        return dict(result=0, map=_map_page(row, cells)), [], []
    if command == 80108:
        _finish_task(row, req)
        return dict(result=0), [], []
    if 'trade' in row and command in (80100, 80106, 80112):
        raise ValueError('请先完成当前战棋交换')
    if command == 80100:
        before = _move(row, req['next_pos'], (width, cells, extensions))
    elif command in (80102, 80104):
        before = _trade(row, cells, command, req)
    elif command == 80106:
        return {'result': 0, 'dice_list': _use_skill(row, req)}, [], []
    elif command == 80110:
        if _distance(row, req['central_pos']) or len(req['fog']) > len(cells):
            raise ValueError('迷雾中心或范围无效')
        for point in req['fog']:
            if (point['x'], point['z']) not in cells or _distance(row, point) > _catalog()['attrs'][3]['value']:
                raise ValueError('迷雾坐标超出视野')
            index = point['z'] * width + point['x']
            row['fog'][index//32] |= 1 << (31-index%32)
    elif command == 80112:
        die = req['dice']
        if not 1 <= die <= 6 or die not in row['dice']:
            raise ValueError('没有对应点数的骰子')
        row['dice'].remove(die)
        row['move'] = min(_catalog()['attrs'][1]['cap'], row['move'] + die)
    else:
        raise ValueError('未知新版战棋请求')
    return {'result': 0}, before, []
