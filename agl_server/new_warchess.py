"""新版战棋的章节地图、事件、任务、解谜、骰子和探索奖励."""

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
    local pools=require('NewWarChessEventPoolCfg')
    local tasks=require('NewWarChessTaskPoolCfg')
    local heroes=require('NewWarChessHeroCfg')
    local buffs=require('NewWarChessBuffPoolCfg')
    result.tasks={}
    for _,id in ipairs(tasks.all) do
        local task=tasks[id]
        local pool=pools[task.finishevent]
        table.insert(result.tasks,{id=id,need=task.need,condition=task.condition_type,
            pool=task.finishevent,commands=pool and pool.params or nil})
    end
    result.heroes={}
    for _,id in ipairs(heroes.all) do
        local hero=heroes[id]
        table.insert(result.heroes,{id=id,temp=hero.temp_id,hero=hero.hero_id,kind=hero.effect_type,effect=hero.effect_id})
    end
    result.buffs={}
    for _,id in ipairs(buffs.all) do
        local buff=buffs[id]
        table.insert(result.buffs,{id=id,rounds=buff.remainround,period=buff.updateround,
            attr=buff.type==1000 and buff.param[1] or 0,amount=buff.param[2] or 0,
            pool=buff.type==1001 and buff.param[1] or 0})
    end
    for _,id in ipairs(levels.all) do
        local r=levels[id]
        table.insert(result.levels,{id=id,child=r.activity,parent=activities.get_id_list_by_sub_activity_list[r.activity][1],
            pool=r.eventpool_id,commands=pools[r.eventpool_id].params,
            front=r.front_level_id,x=r.init_pos[1],z=r.init_pos[2],goals=r.explore,rewards=r.reward})
    end
    for _,r in pairs(require('NewWarChessAttributeCfg')) do
        if type(r)=='table' and r.id then table.insert(result.attrs,{id=r.id,value=r.default,cap=r.max}) end
    end
    table.sort(result.attrs,function(a,b) return a.id<b.id end)
    local skills=require('NewWarChessDiceSkillCfg')
    local inputs=require('NewWarChessDiceEventCfg')
    local dice=require('NewWarChessDiceCfg')
    local chancePages=require('NewWarChessChanceCfg')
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
    result.pages={}
    result.trade={}
    local pages={
        {10200,10200,102001,1},{10300,10300,103001,1},{10400,10400,104001,1},
        {10600,10600,106001,1},{10700,10700,107001,1},{10800,10800,108001,1},
        {20100,20100,201001,201002},{20100,20101,2},{20100,20102,2},
        {21100,21100,211001,211002},{21100,21101,211011},{21100,21102,211021},
        {21200,21200,212001,212002},{21200,21201,212011},{21200,21202,212021},
        {21200,21203,212031},{21200,21204,212041},{21200,21205,212051},{21200,21206,2},
        {21900,21900,219001},{21900,21901,2},
        {21800,21800,218001,218002},{21800,21801,2},{21800,21802,2},
        {30100,30100,301001,301002},{30100,30101,301011},{30100,30102,3},
        {20300,20300,203001,203002},{20300,20301,2},{20300,20302,2},
        {11000,11000,110001,1},{11100,11100,111001,1},
        {11300,11300,113001,113002,113003},
        {22503,22503,225031},{22513,22513,225131},
        {23500,23500,235001,235002},{23500,23501,235011,235012},{23500,23502,2},
        {30300,30300,303001,303002},{30300,30301,303011},{30300,30302,3},{30300,30303,303031},
        {17000,17000,170001},{17000,17001,170011},
        {17100,17100,171001,171002},{17100,17101,171011},
        {17200,17200,172001,172002},{17200,17201,172011},
        {32700,32700,327001,327002,327003,327004},{32700,32701,327011},{32700,32702,3}
    }
    for _,root in ipairs({19100,19200}) do
        table.insert(pages,{root,root,root*10+1})
        table.insert(pages,{root,root+1,root*10+11})
    end
    for _,root in ipairs({18200,18300}) do
        table.insert(pages,{root,root,root*10+3,3})
        table.insert(pages,{root,root+2,root*10+21})
        table.insert(pages,{root,root+3,root*10+31})
    end
    for _,root in ipairs({31100,31300,31500,32100,32300,32500,33100,33300,34100,34300,34500,35100,35300,35500,35700}) do
        local base=root*10
        table.insert(pages,{root,root,base+1,base+2,base+3,base+4})
        table.insert(pages,{root,root+1,base+11})
        table.insert(pages,{root,root+2,base+21})
        if root<33000 then table.insert(pages,{root,root+3,3}) end
    end
    for _,root in ipairs({20200,20400,20500,20600,21300,21500,21700,22000,22100,22300,22400,
                           22500,22510,22600,22700,22800,22900,23000,23400}) do
        local options={root,root}
        local linked={}
        for id=root*10+1,root*10+3 do
            local choice=choices[id]
            if choice then
                table.insert(options,id)
                local nextPage=choice.jump_event[2]
                if nextPage and not linked[nextPage] then
                    local close=choices[nextPage*10+1] and nextPage*10+1 or 2
                    table.insert(pages,{root,nextPage,close})
                    linked[nextPage]=true
                end
            end
        end
        table.insert(pages,options)
    end
    local stations={}
    for _,root in ipairs({30200,30400,31200,31400,31600,32200,32400,32600,32800,33000,
                           33200,33400,34200,34400,34600,35200,35400,35600,35800}) do
        local base=root*10
        local options={root,root,base+1,base+2,base+3}
        if choices[base+4] then table.insert(options,base+4)
        elseif root==33000 then table.insert(options,3) end
        stations[root]=true
        table.insert(pages,options)
        table.insert(pages,{root,root+1,base+11})
        table.insert(pages,{root,root+2,base+21})
        if choices[base+31] then
            local hints={root,root+3}
            for id=base+31,base+34 do
                if choices[id] then table.insert(hints,id) end
            end
            table.insert(pages,hints)
        end
    end
    local formulas=require('NewWarChessDiceEventTypeCfg')
    local function flatCommands(pool)
        if not pool then return nil end
        local commands={}
        for _,args in ipairs(pool.params) do
            if args[1]==10015 then
                table.insert(commands,{10015,unpack(args[2])})
            elseif args[1]==10031 then
                local formula=formulas[args[2]].param
                local target=args[3]
                table.insert(commands,{10031,formula[1],formula[2],formula[3],target[1],target[1]==10026 and target[2] or 0})
            else
                table.insert(commands,args)
            end
        end
        return commands
    end
    -- 战斗机遇沿用配置中的页面编号和选项, 胜败公共页保留对应的离开事件.
    local battleRoots={}
    local outcomes={}
    for _,id in ipairs(choices.all) do
        local jump=choices[id].jump_event
        if jump[1]==4 then
            battleRoots[math.floor(id/1000)*100]=true
            outcomes[jump[3]]=true; outcomes[jump[4]]=true
        end
    end
    local filtered={}
    for _,page in ipairs(pages) do
        if not battleRoots[page[1]] then table.insert(filtered,page) end
    end
    pages=filtered
    local battlePages={}
    for _,id in ipairs(choices.all) do
        local page=math.floor(id/10)
        local root=math.floor(page/100)*100
        if battleRoots[root] or outcomes[page] then
            if not battlePages[page] then battlePages[page]={root,page} end
            table.insert(battlePages[page],id)
        end
    end
    for page in pairs(outcomes) do
        if not battlePages[page] then battlePages[page]={0,page,2} end
    end
    local pageIDs={}
    for id in pairs(battlePages) do table.insert(pageIDs,id) end
    table.sort(pageIDs)
    for _,id in ipairs(pageIDs) do
        local root=math.floor(id/100)*100
        local options={}
        for _,choice in ipairs(choices.all) do
            if math.floor(choice/10)==id then table.insert(options,choice) end
        end
        if #options==0 then options={2} end
        table.sort(options)
        local page={battleRoots[root] and root or 0,id}
        for _,choice in ipairs(options) do table.insert(page,choice) end
        table.insert(pages,page)
    end
    -- 地图会直接引用任意 chance 根页, 并把后续跳转落到配置中的子页.
    -- 保留上面的定制的战斗/站点页面, 其余配置页统一生成默认选项.
    local knownPages={}
    for _,page in ipairs(pages) do knownPages[page[2]]=true end
    local chanceIDs={}
    for _,id in ipairs(chancePages.all) do table.insert(chanceIDs,id) end
    table.sort(chanceIDs)
    for _,id in ipairs(chanceIDs) do
        if not knownPages[id] then
            local options={}
            for _,choice in ipairs(choices.all) do
                if math.floor(choice/10)==id then table.insert(options,choice) end
            end
            table.sort(options)
            if #options==0 then options={2} end
            local page={math.floor(id/100)*100,id}
            for _,choice in ipairs(options) do table.insert(page,choice) end
            table.insert(pages,page)
            knownPages[id]=true
        end
    end
    local seen={}
    for _,page in ipairs(pages) do
        local options={}
        for index=3,#page do
            local id=page[index]
            local item=choices[id]
            local pool=pools[item.new_warchess_event]
            table.insert(options,id)
            if not seen[id] then
                local slots=item.dice_type>0 and diceSlots(item.dice_type) or nil
                local jump=item.jump_event
                local battle=jump[1]==4 and {stage=jump[2],win=jump[3],lose=jump[4],
                    affixes=#jump[5]>0 and jump[5] or nil} or nil
                local route=battle and {unpack(jump,1,4)} or jump
                local cases=nil
                if jump[1]==6 then
                    route={jump[1],jump[2]}
                    cases={}
                    for _,case in ipairs(jump[3]) do
                        table.insert(cases,{value=case[1],page=case[2]})
                    end
                elseif jump[1]==8 then
                    route={jump[1],jump[2],jump[3]}
                    cases={}
                    for _,case in ipairs(jump[4]) do
                        table.insert(cases,{low=case[1][1],high=case[1][2],page=case[2]})
                    end
                end
                table.insert(result.trade,{id=id,slots=slots,jump=route,cases=cases,battle=battle,pool=item.new_warchess_event,
                    pair=item.dice_type>0 and inputs[item.dice_type].dice_limit_type==1,
                    total=item.dice_type>0 and inputs[item.dice_type].dice_limit_output or 0,
                    commands=flatCommands(pool)})
                seen[id]=true
            end
        end
        local mask=0
        local station=stations[page[1]] or false
        if not station and not battleRoots[page[1]] and #options==4 then
            local choice=choices[options[1]]
            local pool=choice and pools[choice.new_warchess_event]
            local first=pool and pool.params[1]
            if first and first[1]==10026 and first[2]==14 then mask=first[3] end
        end
        local task=0
        if not station and page[1]==page[2] and page[1]>=30300 then
            local close=choices[page[1]*10+21] or choices[page[1]*10+31]
            local pool=close and pools[close.new_warchess_event]
            if pool then
                for _,args in ipairs(pool.params) do
                    if args[1]==10018 then task=args[2] end
                end
            end
        end
        table.insert(result.pages,{id=page[2],root=page[1],options=options,mask=mask,task=task,station=station})
    end
    local hex=require('NewWarChessHexCfg')
    for _,id in ipairs(hex.all) do
        local r=hex[id]
        if r.walkable==1 then table.insert(result.floors,{id=id,height=r.height,cost=math.max(0,r.penalty),fog=r.foglength}) end
    end
    local thing=require('NewWarChessThingCfg')
    for _,id in ipairs(thing.all) do if thing[id].walkable==1 then table.insert(result.objects,id) end end
    local globals=require('NewWarChessGlobalCfg')
    result.puzzles={}
    for _,id in ipairs(globals.all) do
        local puzzle=globals[id]
        local cells={}
        for _,group in ipairs(puzzle.params[1]) do
            if puzzle.type==1 then
                table.insert(cells,{x=group[1],z=group[2],extension=puzzle.params[2]})
            else
                for i=2,#group do
                    table.insert(cells,{x=group[i][1],z=group[i][2],extension=group[1]})
                end
            end
        end
        table.insert(result.puzzles,{id=id,cells=cells,
            steps=#puzzle.params[1],ordered=puzzle.type==2,success=puzzle.success_event,failure=puzzle.fail_event})
        for _,pool in ipairs({id,puzzle.success_event,puzzle.fail_event}) do
            table.insert(result.events,{id=pool,pool=pool,commands=flatCommands(pools[pool])})
        end
    end
    for _,id in ipairs({12,402,403,404,405,406,407,408,409,410,1101,1102,1103,1104,1105,1106,1111,
                         1001,1002,1003,1004,1005,1006,1007,1008,1009,
                         1010,1011,1012,1013,1014,1015,1016,1017,1018,1019,1020,1021,1022,1023,1024,1025,2,6,7,8,11,2433}) do
        if pools[id] then
            table.insert(result.events,{id=id,pool=id,commands=flatCommands(pools[id])})
        end
    end
    return result
end)()""")
    for key in ('levels', 'attrs', 'floors', 'events', 'skills', 'trade', 'pages', 'tasks', 'heroes', 'buffs', 'puzzles'):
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
    return width, cells, data['extendInfo'], data['extendThingInfo']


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
    dice = row.get('dice')
    if (not isinstance(dice, list) or len(dice) > _attribute(row, 2)
            or any(type(value) is not int or not 1 <= value <= 6 for value in dice)):
        raise ValueError('战棋骰子存档无效')
    for value, slot in zip(selected, slots):
        if (value not in dice or not slot['min'] <= value <= slot['max']
                or slot['kind'] == 5 and not value % 2 or slot['kind'] == 6 and value % 2):
            raise ValueError('未持有该骰子或点数不符')
        dice.remove(value)


def _use_skill(row: dict, request: dict) -> list[int]:
    """使用一次技能, 满仓时按生效倍率兑换移动力."""
    cfg = _catalog()
    skill, selected = request['skill_id'], request['dice_list']
    entry = _skills(row).get(skill)
    rule = cfg['skills'].get(skill)
    if not entry or entry['times'] >= rule['limit'] or not selected:
        raise ValueError('战棋技能不可用')
    _consume_dice(row, selected, rule['slots'])
    output = _skill_output(skill, selected)
    for value in output:
        _give_die(row, value)
    entry['times'] += 1
    return output


def _object_at(row, board, point):
    """按扩展序号还原当前位置的物件, 已移除的坐标不能再次点击."""
    cell = board[1].get((point['x'], point['z']), {})
    for change in _objects(row):
        if change['pos'] != point:
            continue
        index = _change_index(change, 'object')
        if index == -1:
            return {}
        if index == 0:
            return cell
        if not 1 <= index <= len(board[3]):
            raise ValueError('物件扩展序号无效')
        return board[3][index - 1]
    return cell


def _station_options(row, rule):
    """已建站点每处可修理一次, 按地图标记从高到低提示首个未调查的站点."""
    root = rule['root']
    options = rule['options']
    marks = row.get('chance_mark', 0)
    if root == 33000:
        # 教学站点只指向任务48对应的第一处调查点.
        marks = (marks & 2) >> 1
    if rule['id'] == root + 3:
        for index, choice in enumerate(options):
            if not marks & (1 << (len(options) - index - 1)):
                return [choice]
        raise ValueError('战棋站点已全部调查')
    if rule['id'] != root:
        return options
    visible = options.copy()
    if root in row.get('repaired', []):
        visible.remove(root * 10 + 2)
    hints = _catalog()['pages'].get(root + 3)
    if hints:
        all_marks = (1 << len(hints['options'])) - 1
        has_news = marks & all_marks != all_marks
        if root == 33000:
            task = _tasks(row).get(42)
            has_news = has_news and task and not task['progress']
        if not has_news:
            visible.remove(root * 10 + 3)
    return visible


def _page_options(row, rule):
    """过滤已标记的站点选项, 最后一个调查点负责派遣支援."""
    if rule['station']:
        return _station_options(row, rule)
    options = rule['options']
    if rule['mask']:
        return options[2:] if row.get('chance_mark', 0) & rule['mask'] else options[:2]
    if rule['id'] in (17100, 17200):
        task_id = 21 if rule['id'] == 17100 else 31
        task = _tasks(row).get(task_id)
        if not task:
            raise ValueError('战棋调查任务未接取')
        last = task['progress'] + 1 >= _catalog()['tasks'][task_id]['need']
        return [options[1 if last else 0]]
    return options


def _trade_page(row, board):
    """按服务端保存的选择页和实际物件恢复机遇, 上传后可继续接应支援."""
    if 'trade' not in row:
        return dict(chance_id=0, pos=dict(x=0, z=0), choose_list=[])
    trade = row['trade']
    if not isinstance(trade, dict) or any(type(trade.get(key)) is not int for key in ('x', 'z', 'chance_id')):
        raise ValueError('战棋交换记录无效')
    point = dict(x=trade['x'], z=trade['z'])
    chance = trade['chance_id']
    rule = _catalog()['pages'].get(chance)
    distance = _distance(row, point)
    on_lift = distance == 0 and chance in (10300, 10400, 10600, 10700, 10800, 11000, 11100)
    if not rule or (distance != 1 and not on_lift) or (point['x'], point['z']) not in board[1]:
        raise ValueError('战棋交换目标不可用')
    targets = _targets(row, board, point)
    if chance not in (17001, 17101, 17201) and targets != [trade.get('root', rule['root'])]:
        raise ValueError('战棋交换目标不可用')
    options = _page_options(row, rule)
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


def _entries(row, field):
    """按编号读取章节记录, 拒绝重复项和无法恢复的旧档."""
    items = row.setdefault(field, [])
    if not isinstance(items, list):
        raise ValueError('战棋记录格式无效')
    entries = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get('id')) is not int or item['id'] in entries:
            raise ValueError('战棋记录编号无效')
        entries[item['id']] = item
    return entries


def _tasks(row):
    """从配置校验本章已接任务和非负进度."""
    tasks = _entries(row, 'task')
    for key, task in tasks.items():
        if key not in _catalog()['tasks'] or type(task.get('progress')) is not int or not 0 <= task['progress'] < 2**32:
            raise ValueError('战棋任务进度无效')
    return tasks


def _attribute(row, key):
    """按章节基础值和生效中的增益计算属性, 始终受属性表上限约束."""
    cfg = _catalog()
    rule = cfg['attrs'][key]
    value = rule['value']
    for buff_id, entry in _entries(row, 'buff').items():
        buff = cfg['buffs'].get(buff_id)
        duration = entry.get('duration')
        if not buff or type(duration) is not int or not 0 <= duration < 2**32:
            raise ValueError('战棋增益记录无效')
        if buff['attr'] == key and (buff['rounds'] < 0 or duration < buff['rounds']):
            value += buff['amount']
    return min(value, rule['cap'])


def _add_explore(row, points):
    """保留不足一个百分点的探索点, 旧档沿用已显示的百分比."""
    total = row.get('explore_remainder', 0) + points
    percent, row['explore_remainder'] = divmod(total, 10)
    row['explore'] = min(100, row['explore'] + percent)


def _exchange_die(row, die):
    """手动兑换和背包溢出共用当前章节的千分比倍率."""
    gain = die * _attribute(row, 9) // 1000
    row['move'] = min(_catalog()['attrs'][1]['cap'], row['move'] + gain)


def _give_die(row, die):
    """按当前背包容量放入骰子, 溢出时转换为行动值."""
    if len(row['dice']) < _attribute(row, 2):
        row['dice'].append(die)
    else:
        _exchange_die(row, die)


def _add_hero(row, hero_id):
    """按战棋角色编号授予试用模板及技能或被动, 保留已有使用次数."""
    hero = _catalog()['heroes'][hero_id]
    if hero_id in _entries(row, 'hero'):
        return
    row['hero'].append(dict(id=hero_id, temp_id=hero['temp'], hp_ratio=100000))
    effect = hero['effect']
    if hero['kind'] == 1:
        if effect not in _entries(row, 'buff'):
            row['buff'].append(dict(id=effect, duration=0))
    elif effect not in _skills(row):
        row.setdefault('skill', []).append(dict(id=effect, times=0))


def _change_index(change, field):
    """兼容旧档的 extension 字段, 新档直接以扩展表序号作为 tag."""
    if field == 'object' and change.get('tag') == -1:
        return -1
    index = change.get('extension', change.get('tag'))
    if type(index) is not int or (field == 'floor' and index < 0) or (field == 'object' and index < -1):
        raise ValueError('战棋替换序号无效')
    return index


def _floor_rotation(row, board, point):
    """读取当前地块已持久化的朝向角, 未变更时沿用地图基础值."""
    for change in row.get('floor', []):
        if change['pos'] == point:
            return change.get('rotation', 0)
    return _floor_at(row, board, point).get('rotationY', 0)


def _replace_cell(row, board, point, index, field, inherit=False):
    """按地图扩展序号替换地块或物件, 同坐标仅保存最后一次变更."""
    _, cells, floors, things = board
    source = floors if field == 'floor' else things
    if (point['x'], point['z']) not in cells or not 0 <= index <= len(source):
        raise ValueError('战棋替换位置或模板无效')
    rotation = _floor_rotation(row, board, point) if inherit and field == 'floor' else 0
    if index == 0:
        change = dict(pos=point, tag=0 if field == 'floor' else -1, rotation=0)
        if field == 'floor':
            change['state'] = 0
    else:
        template = source[index - 1]
        if field == 'floor':
            change = dict(pos=point, tag=index, state=template['status'],
                          rotation=rotation if inherit else template['rotationY'])
        else:
            change = dict(pos=point, tag=index, rotation=template['objectRotationY'])
    row[field] = [entry for entry in row.get(field, []) if entry['pos'] != point] + [change]


def _rotate_floor(row, board, point, delta):
    """按六向步数旋转当前地块, 并保存可跨重登恢复的朝向."""
    if (point['x'], point['z']) not in board[1]:
        raise ValueError('战棋旋转位置无效')
    rotation = (_floor_rotation(row, board, point) + delta * 60) % 360
    changes = row.setdefault('floor', [])
    for change in changes:
        if change['pos'] == point:
            change['rotation'] = rotation
            return
    changes.append(dict(pos=point, tag=0, state=0, rotation=rotation))


def _apply_area_rules(row, board, point, radius, rules):
    """按客户端扫描顺序快照匹配格, 再在命中格上执行嵌套事件."""
    if point is None or not isinstance(radius, int) or radius < 0 or not isinstance(rules, list):
        raise ValueError('战棋区域事件配置无效')
    matches = []
    for dx in range(-radius, radius + 1):
        for dz in range(max(-radius, dx - radius), min(radius, dx + radius) + 1):
            cell = dict(x=point['x'] + dx, z=point['z'] + dz)
            if (cell['x'], cell['z']) not in board[1]:
                continue
            tile_type = _floor_at(row, board, cell).get('typeID')
            for rule in rules:
                if not isinstance(rule, list) or len(rule) != 2 or not isinstance(rule[1], list):
                    raise ValueError('战棋区域事件规则无效')
                if tile_type == rule[0]:
                    matches.append((cell, rule[1]))
                    break
    for cell, commands in matches:
        for command in commands:
            if not isinstance(command, list) or not command or command[0] not in (10004, 10029, 10041, 10046, 10052):
                raise ValueError('战棋区域事件命令无效')
            _apply_event(row, board, command, cell)


def _check_area_rules(row, board, rules):
    """检查玩家当前地块类型, 返回客户端修复角色高度或重定位所需的坐标."""
    if not isinstance(rules, list):
        raise ValueError('战棋区域检查规则无效')
    point = dict(x=row['x'], z=row['z'])
    tile_type = _floor_at(row, board, point).get('typeID')
    matched = None
    for rule in rules:
        if not isinstance(rule, list) or len(rule) != 2 or not isinstance(rule[0], list) or not isinstance(rule[1], list):
            raise ValueError('战棋区域检查规则无效')
        if tile_type in rule[0]:
            matched = rule[1]
    if matched is None:
        return []
    for command in matched:
        if not isinstance(command, list) or not command or command[0] not in (10041, 10055):
            raise ValueError('战棋区域检查命令无效')
    return [1, tile_type, row['x'], row['z']]


def _reveal(row, board, center, radius, points):
    """按横向优先的高位位图保存可见格, 先校验整批坐标."""
    width, cells, _, _ = board
    if len(points) > len(cells) or any((p['x'], p['z']) not in cells or _distance(center, p) > radius for p in points):
        raise ValueError('迷雾坐标超出视野')
    for point in points:
        index = point['z'] * width + point['x']
        row['fog'][index // 32] |= 1 << (31 - index % 32)


def _start_puzzle(row, board, puzzle_id):
    """按章节扩展表放置全部密码格, 仅允许启动已接且未完成的目标."""
    rule = _catalog()['puzzles'][puzzle_id]
    task = _tasks(row).get(puzzle_id)
    if not task or task['progress'] or _active_puzzle(row, puzzle_id):
        raise ValueError('该解谜任务已完成或尚未接取')
    row.setdefault('global_event', []).append(dict(global_event_id=puzzle_id, status=0, event_pos=[]))
    for cell in rule['cells']:
        _replace_cell(row, board, dict(x=cell['x'], z=cell['z']), cell['extension'], 'object')


def _active_puzzle(row, puzzle_id):
    """按编号查找当前章节中仍在等待移动的解谜事件."""
    return next((event for event in row.get('global_event', []) if event['global_event_id'] == puzzle_id), None)


def _puzzle_move(row, board, point):
    """记录连续路径, 重复或走错则恢复开关, 成功仅给对应的任务计次."""
    pushes = []
    for event in list(row.get('global_event', [])):
        puzzle_id = event['global_event_id']
        rule = _catalog()['puzzles'][puzzle_id]
        path = event['event_pos']
        cell = next((c for c in rule['cells'] if (c['x'], c['z']) == (point['x'], point['z'])), None)
        if not path and not cell:
            continue
        if not cell or point in path or rule['ordered'] and cell['extension'] != len(path) + 1:
            event['status'] = 4
        else:
            path.append(point)
            if len(path) == rule['steps']:
                event['status'] = 3
        pushes.append((80060, dict(global_event=event)))
        if event['status']:
            row['global_event'].remove(event)
            for tile in rule['cells']:
                _replace_cell(row, board, dict(x=tile['x'], z=tile['z']), 0, 'object')
            pool = rule['success'] if event['status'] == 3 else rule['failure']
            pushes.extend(_events(row, board, _catalog()['events'][pool], 12, [puzzle_id]))
    return pushes


_DIRECTION_STEPS = ((1, 0), (0, -1), (-1, -1), (-1, 0), (0, 1), (1, 1))


def _move_direction(origin, target):
    """按六向邻格坐标返回客户端使用的 0-5 方向. 非相邻时返回 None."""
    delta = (target['x'] - origin['x'], target['z'] - origin['z'])
    try:
        return _DIRECTION_STEPS.index(delta)
    except ValueError:
        return None


def _forced_step(row, board, direction, motion):
    """沿指定方向强制前进一格, 逐格触发地格事件并阻止死循环."""
    if type(direction) is not int or not 0 <= direction < 6:
        raise ValueError('战棋机关方向无效')
    old = dict(x=row['x'], z=row['z'])
    dx, dz = _DIRECTION_STEPS[direction]
    target = dict(x=old['x'] + dx, z=old['z'] + dz)
    cfg = _catalog()
    if (target['x'], target['z']) not in board[1]:
        return []
    depth = motion.get('depth', 0) if motion else 0
    visited = set(motion.get('visited', set())) if motion else set()
    visited.add((old['x'], old['z']))
    if depth >= len(board[1]) or (target['x'], target['z']) in visited:
        return []
    tile = _floor_at(row, board, target)
    thing = _object_at(row, board, target)
    if (tile.get('typeID') not in cfg['floors']
            or thing.get('objectTypeID') and thing['objectTypeID'] not in cfg['objects']):
        return []
    origin = _floor_at(row, board, old)
    row.update(x=target['x'], z=target['z'])
    next_motion = dict(direction=direction, depth=depth + 1,
                       visited=visited | {(target['x'], target['z'])})
    pushes = []
    triggers = [
        (2, old, origin.get('exitParamList'), _object_at(row, board, old).get('objectExitParamList')),
        (3, target, tile.get('enterParamList'), _object_at(row, board, target).get('objectEnterParamList')),
    ]
    for timing, pos, floor_pools, object_pools in triggers:
        for pool in floor_pools or []:
            rule = cfg['events'].get(pool)
            if not rule:
                raise ValueError('尚未支持该战棋地块事件')
            pushes.extend(_events(row, board, rule, timing, [pos['x'], pos['z']], pos, next_motion))
        for pool in object_pools or []:
            rule = cfg['events'].get(pool)
            if not rule:
                raise ValueError('尚未支持该战棋地块事件')
            pushes.extend(_events(row, board, rule, timing + 6, [pos['x'], pos['z']], pos, next_motion))
    pushes.extend(_puzzle_move(row, board, target))
    return pushes


def _apply_event(row, board, args, point, motion=None):
    """应用开场、任务与机遇的持久效果, 剧情、镜头和动画交由客户端执行."""
    op = args[0]
    if op == 10006:
        rolls = [secrets.randbelow(6) + 1 for _ in range(args[1])]
        for die in rolls:
            _give_die(row, die)
        return rolls
    if op == 10004:
        _replace_cell(row, board, point, args[1], 'floor')
    elif op == 10008:
        buffs = _entries(row, 'buff')
        if args[1] not in buffs:
            row['buff'].append(dict(id=args[1], duration=0))
        else:
            buffs[args[1]]['duration'] = 0
    elif op == 10009:
        _add_hero(row, args[1])
    elif op in (10011, 10013):
        _replace_cell(row, board, point, args[1] if op == 10011 else 0, 'object')
    elif op in (10005, 10012, 10014):
        pos = dict(x=args[1], z=args[2])
        _replace_cell(row, board, pos, args[3] if op != 10014 else 0, 'floor' if op == 10005 else 'object')
    elif op == 10015:
        for die in args[1:]:
            _give_die(row, die)
    elif op == 10016:
        center = dict(x=args[1], z=args[2])
        points = [dict(x=x, z=z) for x, z in board[1] if _distance(center, dict(x=x, z=z)) <= args[3]]
        _reveal(row, board, center, args[3], points)
    elif op == 10022:
        if point is None:
            raise ValueError('战棋局部迷雾缺少执行格')
        points = [dict(x=x, z=z) for x, z in board[1]
                  if _distance(point, dict(x=x, z=z)) <= args[1]]
        _reveal(row, board, point, args[1], points)
    elif op == 10020:
        if (args[1], args[2]) not in board[1]:
            raise ValueError('战棋传送位置无效')
        row.update(x=args[1], z=args[2])
    elif op == 10021:
        for skill in _skills(row).values():
            skill['times'] = 0
    elif op == 10018:
        if args[1] not in _tasks(row):
            row['task'].append(dict(id=args[1], progress=0))
    elif op == 10019:
        for key, task in _tasks(row).items():
            if _catalog()['tasks'][key]['condition'] == args[1]:
                task['progress'] += args[2]
    elif args[:2] == [10026, 1]:
        row['move'] = min(_catalog()['attrs'][1]['cap'], row['move'] + args[2])
    elif args[:2] == [10026, 10]:
        _add_explore(row, args[2])
    elif args[:2] == [10026, 14]:
        row['chance_mark'] = row.get('chance_mark', 0) | args[2]
    elif args[:2] == [10026, 15]:
        row['task_mark'] = row.get('task_mark', 0) + args[2]
    elif args[:2] == [10026, 13]:
        row['choice_value'] = row.get('choice_value', 0) + args[2]
    elif op == 10028 and args[1] == 13:
        row['choice_value'] = args[2]
    elif args == [10028, 12, 1]:
        row['complete'] = 1
    elif op == 10049:
        row['x'], row['z'] = point['x'] + args[1], point['z'] + args[2]
        if (row['x'], row['z']) not in board[1]:
            raise ValueError('站点传送坐标无效')
    elif op == 10023:
        if point is None:
            raise ValueError('战棋传送带缺少执行格')
        rotation = _floor_rotation(row, board, point)
        if type(rotation) is not int or rotation % 60:
            raise ValueError('战棋传送带方向无效')
        direction = rotation // 60 % 6
        if len(args) != 2 or args[1] not in (0, 1):
            raise ValueError('战棋传送带参数无效')
        if args[1]:
            direction = (direction + 3) % 6
        return [1], _forced_step(row, board, direction, motion)
    elif op == 10024:
        if len(args) != 2 or type(args[1]) is not int or args[1] <= 0:
            raise ValueError('战棋跳跃距离无效')
        direction = motion.get('direction') if motion else None
        if direction is None and point is not None:
            direction = _floor_rotation(row, board, point) // 60 % 6
        if direction is None:
            raise ValueError('战棋跳跃缺少方向')
        pushes = []
        current = dict(motion or {'direction': direction, 'depth': 0, 'visited': set()})
        current['direction'] = direction
        for _ in range(args[1]):
            before = (row['x'], row['z'])
            pushes.extend(_forced_step(row, board, direction, current))
            if (row['x'], row['z']) == before:
                break
            current['depth'] = current.get('depth', 0) + 1
            current['visited'] = set(current.get('visited', set())) | {(row['x'], row['z'])}
        return [1], pushes
    elif op == 10044:
        direction = motion.get('direction') if motion else None
        if len(args) > 1 and type(args[1]) is int and 0 <= args[1] < 6:
            direction = args[1]
        if direction is None:
            raise ValueError('战棋冰面缺少方向')
        return [1, direction], _forced_step(row, board, direction, motion)
    elif op == 10045:
        _apply_area_rules(row, board, point, args[1], args[2])
    elif op == 10046:
        if point is None:
            raise ValueError('战棋旋转缺少执行格')
        _rotate_floor(row, board, point, args[1])
    elif op == 10047:
        _rotate_floor(row, board, dict(x=args[1], z=args[2]), args[3])
    elif op == 10048:
        return _check_area_rules(row, board, args[1])
    elif op == 10052:
        if point is None:
            raise ValueError('战棋继承替换缺少执行格')
        _replace_cell(row, board, point, args[1], 'floor', inherit=True)
    elif op == 10053:
        _replace_cell(row, board, dict(x=args[1], z=args[2]), args[3], 'floor', inherit=True)
    elif op == 10054:
        _start_puzzle(row, board, args[1])
    elif op == 10032:
        for hero in _entries(row, 'hero').values():
            hero['hp_ratio'] = min(100000, max(0, hero['hp_ratio'] + args[1] * 1000))
    elif op == 10037:
        del row['dice'][:args[1]]
    elif op == 10038:
        row['dice'] = [secrets.randbelow(6) + 1 for _ in row['dice']]
        return row['dice'][:]
    elif op == 10036 and args[1] == 13:
        die = secrets.randbelow(6) + 1
        _give_die(row, die)
        row['choice_value'] = row.get('choice_value', 0) + die
        return [die]
    elif op == 10039:
        row['dice'] = [args[1] for _ in row['dice']]
    elif op == 10040:
        count = args[1] + (args[2] if not row['dice'] else 0)
        rolls = [secrets.randbelow(6) + 1 for _ in range(count)]
        for die in rolls:
            _give_die(row, die)
        return rolls
    elif op == 10033:
        row['dice'] = [max(1, min(6, die + args[1])) for die in row['dice']]
    elif op not in (10017, 10027, 10029, 10030, 10041, 10042, 10050, 10055):
        raise ValueError('战棋事件配置无效')
    return []


def _event_values(args):
    """将一条事件配置编码为 80059 的 value_net_rec 参数列表."""
    if not isinstance(args, list) or not args:
        raise ValueError('战棋事件配置无效')
    op = args[0]
    if op == 10015:
        return [dict(type=1, integer=10015), dict(type=2, array=args[1:])]
    if op == 10045:
        if len(args) != 3 or not isinstance(args[2], list):
            raise ValueError('战棋区域事件配置无效')
        groups = []
        for rule in args[2]:
            if not isinstance(rule, list) or len(rule) != 2 or not isinstance(rule[1], list):
                raise ValueError('战棋区域事件规则无效')
            groups.append(dict(integer=rule[0],
                               two_array=[dict(array=command) for command in rule[1]]))
        return [dict(type=1, integer=10045), dict(type=1, integer=args[1]),
                dict(type=4, array3=groups)]
    if op == 10048:
        if len(args) != 2 or not isinstance(args[1], list):
            raise ValueError('战棋区域检查配置无效')
        groups = []
        for rule in args[1]:
            if not isinstance(rule, list) or len(rule) != 2 or not isinstance(rule[0], list) or not isinstance(rule[1], list):
                raise ValueError('战棋区域检查规则无效')
            groups.append(dict(list=rule[0],
                               two_array=[dict(array=command) for command in rule[1]]))
        return [dict(type=1, integer=10048), dict(type=5, array4=groups)]
    return [dict(type=1, integer=value) for value in args]


def _events(row, board, rule, timing, params, point=None, motion=None):
    """按配置顺序执行事件, 事件包之后仅在百分比变化时推送探索进度."""
    if not rule['pool']:
        return []
    previous = row['explore']
    events = []
    for args in rule['commands']:
        result = _apply_event(row, board, args, point, motion)
        if isinstance(result, tuple):
            output, nested = result
        else:
            output, nested = result, []
        events.append(dict(event_pool=_event_values(args), params=output))
        # 机关逐格推进产生的事件包必须排在当前事件之后, 保持客户端执行顺序.
        if nested:
            events[-1]['pending'] = nested
    pool = dict(type=timing, param=params, event_pool_id=rule['pool'], event_list=events)
    pushes = [(80059, dict(event_pool=pool))]
    for event in events:
        for push in event.pop('pending', []):
            pushes.append(push)
    if timing not in (2, 3, 8, 9) and row['explore'] != previous:
        pushes.append((80057, dict(exchange_point=row['explore'])))
    return pushes


def _finish_task(row, board, task_id):
    """仅结算已接且达标的任务, 在同一章节副本上执行其完成事件."""
    task = _tasks(row).get(task_id)
    rule = _catalog()['tasks'].get(task_id)
    if not task or task['progress'] < rule['need']:
        raise ValueError('战棋任务不存在或尚未完成')
    row['task'].remove(task)
    return _events(row, board, rule, 7, [task_id])


def _teleport(row, board, point):
    """只接受已建站点的远程事件, 落地后处理该格的剧情和任务."""
    if _object_at(row, board, point).get('objectFarClickParamList') != [1024]:
        raise ValueError('战棋站点尚未激活')
    events = _catalog()['events']
    pushes = _events(row, board, events[1024], 11, [point['x'], point['z']], point)
    dest = dict(x=row['x'], z=row['z'])
    for pool in _object_at(row, board, dest).get('objectEnterParamList', []):
        pushes.extend(_events(row, board, events[pool], 9, [dest['x'], dest['z']], dest))
    pushes.extend(_puzzle_move(row, board, dest))
    return pushes


def _dice_event(args, selected):
    """按本次实际投入计算总和、差值或乘积, 将结果写入客户端可直接执行的事件."""
    _, kind, operator, factor, opcode, attr = args
    if kind == 1 and operator == 3:
        amount = sum(selected) * factor
    elif kind == 8 and operator == 2:
        amount = abs(selected[0] - selected[1]) * factor
    elif kind == 8 and operator == 3:
        amount = selected[0] * selected[1] * factor
    else:
        raise ValueError('战棋骰子公式无效')
    return [opcode, attr, amount] if opcode == 10026 else [opcode, amount]


def _trade_next(row, rule, selected):
    """按骰子多重集或当前属性选择下一 chance 页, 未命中时使用配置回退页."""
    jump = rule['jump']
    kind = jump[0]
    if kind == 1:
        return jump[1]
    if kind == 5:
        return jump[3] if row.get('choice_value', 0) >= jump[2] else jump[4]
    if kind == 6:
        values = sorted(selected)
        for case in rule.get('cases') or []:
            if sorted(case['value']) == values:
                return case['page']
        return jump[1]
    if kind == 8:
        attr = jump[1]
        value = row.get('choice_value', 0) if attr == 13 else _attribute(row, attr)
        for case in rule.get('cases') or []:
            if case['low'] <= value <= case['high']:
                return case['page']
        return jump[2]
    return None


def _trade(row, board, command, request):
    """从实际物件确定机遇, 验证骰子并保存后续页面或待战状态."""
    if command == 80102:
        point = request['pos']
        if request['is_far'] not in (0, 1) or 'trade' in row:
            raise ValueError('战棋交换距离或当前状态无效')
        _consume_dice(row, [], [])
        if request['is_far']:
            return _teleport(row, board, point)
        object_clicks = _object_at(row, board, point).get('objectClickParamList', [])
        targets = object_clicks or _floor_at(row, board, point).get('clickParamList', [])
        if len(targets) == 1 and targets[0] in _catalog()['events']:
            if _distance(row, point) > 1:
                raise ValueError('战棋交互目标不在相邻范围')
            timing = 10 if object_clicks else 4
            return _events(row, board, _catalog()['events'][targets[0]], timing,
                           [point['x'], point['z']], point)
        if len(targets) != 1 or targets[0] not in _catalog()['pages']:
            raise ValueError('机遇未开放')
        root = targets[0]
        if root == 21100 and len(row['dice']) < 3 and 1 not in row['dice']:
            raise ValueError('没有可用于交换的骰子')
        if root == 21800 and len(set(row['dice'])) == len(row['dice']) and 1 not in row['dice']:
            raise ValueError('需要一对骰子或一点骰子')
        if root == 30100 and 10 not in _tasks(row):
            raise ValueError('当前章节没有建立站点任务')
        task = _catalog()['pages'][root]['task']
        if task and task in _tasks(row):
            raise ValueError('当前站点正在调查')
        row['trade'] = dict(x=point['x'], z=point['z'], chance_id=root, root=root)
    page = _trade_page(row, board)
    point = page.pop('pos')
    if command == 80102:
        return [(80051, page)]
    choice = request['choose_id']
    if not any(option['id'] == choice for option in page['choose_list']):
        raise ValueError('战棋交换选项无效')
    rule = _catalog()['trade'][choice]
    selected = request['dice_list']
    if rule['total'] and sum(selected) != rule['total']:
        raise ValueError('骰子点数总和不符')
    if rule['pair'] and len(set(selected)) != 1:
        raise ValueError('机遇需要相同点数的骰子')
    if rule.get('battle'):
        # 选人页可以返回或重登, 骰子在战后统一核销, 此处只验证并保存选择.
        _consume_dice(dict(row, dice=row['dice'][:]), selected, rule.get('slots', []))
        pending = row.get('pending_battle', {})
        if pending.get('choice') == choice and pending.get('dice') == selected:
            return []
        row['battle_serial'] = row.get('battle_serial', 0) + 1
        row['pending_battle'] = dict(choice=choice, serial=row['battle_serial'], dice=selected[:])
        return []
    _consume_dice(row, selected, rule.get('slots', []))
    row.pop('pending_battle', None)
    current = _catalog()['pages'][page['chance_id']]
    if current['station'] and choice == current['root'] * 10 + 2:
        row.setdefault('repaired', []).append(current['root'])
    if rule.get('commands'):
        commands = [_dice_event(args, selected) if args[0] == 10031 else args for args in rule['commands']]
        rule = dict(rule, commands=commands)
    pushes = _events(row, board, rule, 5, [choice], point)
    next_page = _trade_next(row, rule, selected)
    if next_page is not None:
        row['trade']['chance_id'] = next_page
        page = _trade_page(row, board)
        page.pop('pos')
        pushes.append((80051, page))
    else:
        del row['trade']
    return pushes


def _map_page(row: dict, board: tuple) -> dict:
    """恢复位置、迷雾、技能、当前交换选项和已变更的地块及物件."""
    cfg = _catalog()
    attrs = {i: _attribute(row, i) for i in cfg['attrs']}
    attrs.update({1: row['move'], 10: row['explore'] * 10 + row.get('explore_remainder', 0),
                  11: row.get('entered', 1), 12: row['complete'], 14: row.get('chance_mark', 0),
                  15: row.get('task_mark', 0), 13: row.get('choice_value', 0)})
    objects = [dict(pos=o['pos'], tag=_change_index(o, 'object'), rotation=o.get('rotation', 0))
               for o in _objects(row)]
    return dict(pos=dict(x=row['x'], z=row['z']), direction=0, fog=row['fog'], dice=row['dice'],
                global_event=row.get('global_event', []),
                task=list(_tasks(row).values()), hero=list(_entries(row, 'hero').values()),
                buff=list(_entries(row, 'buff').values()),
                skill=[dict(id=key, times=entry['times']) for key, entry in _skills(row).items()],
                choose_list=_trade_page(row, board), object=objects,
                floor=[dict(pos=f['pos'], tag=_change_index(f, 'floor'), state=f.get('state', 0),
                            rotation=f.get('rotation', 0)) for f in row['floor']],
                attribute=[dict(id=i, value=v) for i, v in attrs.items()])


def _distance(row: dict, point: dict) -> int:
    """按六向轴坐标计算步数."""
    x, z = point['x'] - row['x'], point['z'] - row['z']
    return max(abs(x), abs(z), abs(x-z))


def _floor_at(row, board, point):
    """替换后的地块使用扩展表内的进入、离开和点击事件."""
    tile = board[1].get((point['x'], point['z']), {})
    for change in row['floor']:
        if change['pos'] == point:
            index = _change_index(change, 'floor')
            if index == 0:
                return tile
            if not 1 <= index <= len(board[2]):
                raise ValueError('地块扩展序号无效')
            return board[2][index - 1]
    return tile


def _targets(row, board, point):
    """优先点击物件, 空位使用当前地块的机关."""
    return (_object_at(row, board, point).get('objectClickParamList')
            or _floor_at(row, board, point).get('clickParamList', []))


def _move(row: dict, point: dict, board: tuple) -> list:
    """按顺序执行离开、进入地块和接触物件的事件, 一次移动只结算一次探索进度."""
    cfg = _catalog()
    old = dict(x=row['x'], z=row['z'])
    if _distance(row, point) != 1 or (point['x'], point['z']) not in board[1]:
        raise ValueError('新版战棋目标不是相邻格')
    origin = _floor_at(row, board, old)
    tile = _floor_at(row, board, point)
    thing = _object_at(row, board, point)
    src = cfg['floors'].get(origin['typeID'])
    dst = cfg['floors'].get(tile['typeID'])
    if not src or not dst:
        raise ValueError('地块不可通行')
    cost = dst['cost'] * _attribute(row, 8) // 1000
    slope = src['id'] in (30103, 30203) or dst['id'] in (30103, 30203)
    if (src['height'] != dst['height'] and not slope or cost > row['move']
            or thing.get('objectTypeID') and thing['objectTypeID'] not in cfg['objects']):
        raise ValueError('地块不可通行或移动力不足')
    pushes = []
    previous = row['explore']
    row.update(x=point['x'], z=point['z'], move=row['move'] - cost)
    direction = _move_direction(old, point)
    motion = dict(direction=direction, depth=0, visited={(old['x'], old['z']), (point['x'], point['z'])})
    triggers = [(2, old, origin.get('exitParamList')), (8, old, _object_at(row, board, old).get('objectExitParamList')),
                (3, point, tile.get('enterParamList')), (9, point, thing.get('objectEnterParamList'))]
    for timing, pos, pools in triggers:
        for pool in pools or []:
            rule = cfg['events'].get(pool)
            if not rule:
                raise ValueError('尚未支持该战棋地块事件')
            context = motion if timing in (3, 9) else None
            pushes.extend(_events(row, board, rule, timing, [pos['x'], pos['z']], pos, context))
    pushes.extend(_puzzle_move(row, board, point))
    steps, gain = cfg['rate']
    count, row['spent'] = divmod(row['spent'] + cost, steps)
    _add_explore(row, count * gain)
    for key, buff in _entries(row, 'buff').items():
        rule = cfg['buffs'][key]
        if rule['rounds'] > 0 or rule['period'] > 0:
            buff['duration'] += 1
        if rule['pool'] and rule['period'] > 0 and buff['duration'] >= rule['period']:
            pushes.extend(_events(row, board, cfg['events'][rule['pool']], 6, [key]))
            if rule['rounds'] < 0:
                buff['duration'] = 0
        if rule['rounds'] > 0 and buff['duration'] >= rule['rounds']:
            row['buff'].remove(buff)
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
    board = _board(chapter)
    cells = board[1]
    if command == 80030 and row is None:
        row = chapters[str(chapter)] = dict(x=level['x'], z=level['z'], move=_catalog()['attrs'][1]['value'],
            day=day, spent=0, explore=0, complete=0, entered=0, claimed=[], dice=[], floor=[], fog=[0]*((len(cells)+31)//32))
    if not row or (row['x'], row['z']) not in cells or len(row['fog']) != (len(cells)+31)//32:
        raise ValueError('新版战棋地图进度无效')
    row.update(move=_balance(row, day), day=day)
    before = []
    if command == 80030:
        # 战前重连保留待战机遇和预留骰子, 开战可继续绑定同一选择.
        state['current'] = chapter
        if 'entered' not in row:
            # 旧档缺少开场记录时补齐任务和角色, 只回传恢复后的地图.
            if not row['complete'] and not row.get('task'):
                _events(row, board, level, 1, [])
            row['entered'] = 1
        page = _map_page(row, board)
        if not row['entered']:
            page['fog'] = row['fog'][:]
            before = _events(row, board, level, 1, [])
            row['entered'] = 1
        return dict(result=0, map=page), before, []
    if command == 80108:
        return dict(result=0), _finish_task(row, board, req['task_id']), []
    if 'trade' in row and command in (80100, 80106, 80112):
        raise ValueError('请先完成当前战棋交换')
    if command == 80100:
        before = _move(row, req['next_pos'], board)
    elif command in (80102, 80104):
        before = _trade(row, board, command, req)
    elif command == 80106:
        return {'result': 0, 'dice_list': _use_skill(row, req)}, [], []
    elif command == 80110:
        if _distance(row, req['central_pos']):
            raise ValueError('迷雾中心无效')
        tag = _floor_at(row, board, dict(x=row['x'], z=row['z']))['typeID']
        if tag not in _catalog()['floors']:
            raise ValueError('战棋当前位置不可通行')
        radius = _attribute(row, 3) + _catalog()['floors'][tag]['fog']
        _reveal(row, board, row, radius, req['fog'])
    elif command == 80112:
        _consume_dice(row, [], [])
        die = req['dice']
        if not 1 <= die <= 6 or die not in row['dice']:
            raise ValueError('没有对应点数的骰子')
        row['dice'].remove(die)
        _exchange_die(row, die)
    else:
        raise ValueError('未知新版战棋请求')
    return {'result': 0}, before, []


def _battle_context(user: dict) -> tuple:
    """只恢复当前开放章节中, 与地图物件和选择页一致的待战机遇."""
    state = user.get('new_warchess', {})
    chapter = state.get('current')
    row = state.get('chapters', {}).get(str(chapter), {})
    level = _opened(build_available_activities(), int(time.time())).get(chapter)
    pending = row.get('pending_battle')
    if (not level or not isinstance(pending, dict)
            or type(pending.get('serial')) is not int or pending['serial'] <= 0
            or pending['serial'] != row.get('battle_serial')):
        raise ValueError('新版战棋没有可继续的战斗机遇')
    page = _trade_page(row, _board(chapter))
    choice = pending.get('choice')
    rule = _catalog()['trade'].get(choice, {})
    if not rule.get('battle') or not any(option['id'] == choice for option in page['choose_list']):
        raise ValueError('新版战棋战斗选项已失效')
    return chapter, row, level, pending, rule


def prepare_new_chess_battle(user: dict, common: dict) -> None:
    """开战限定当前机遇、单次挑战和本章已招募且存活的试用角色."""
    _, row, level, _, rule = _battle_context(user)
    if (common['dest'] != rule['battle']['stage'] or common.get('battle_times', 1) not in (0, 1)
            or common.get('activity_id') not in (level['child'], level['parent'])):
        raise ValueError('新版战棋关卡、倍率或活动不匹配')
    heroes = {hero['temp_id']: hero for hero in _entries(row, 'hero').values()}
    selected = set()
    for member in common['hero_list']:
        hero_id = member['hero_id']
        if not hero_id:
            continue
        hero = heroes.get(hero_id)
        if (member['hero_type'] != 2 or hero_id in selected or not hero
                or not 0 < hero['hp_ratio'] <= 100000):
            raise ValueError('新版战棋角色未招募、重复或已退场')
        selected.add(hero_id)
    if not 1 <= len(selected) <= 3:
        raise ValueError('新版战棋出战队伍无效')


def bind_new_chess_battle(user: dict, battle: dict) -> None:
    """把本次战斗编号绑定到预留骰子的选择, 后开的战斗使旧战报失效."""
    chapter, _, _, pending, _ = _battle_context(user)
    pending['id'] = battle['id']
    battle['new_chess'] = dict(chapter=chapter, serial=pending['serial'])


def validate_new_chess_battle(user: dict, battle: dict) -> None:
    """结算前校验章节、选择序号和战斗编号, 已提交的结果交由通用缓存重放."""
    if battle['settlement'] is not None:
        return
    chapter, _, _, pending, rule = _battle_context(user)
    if (battle.get('new_chess') != dict(chapter=chapter, serial=pending['serial'])
            or pending.get('id') != battle['id'] or battle['config']['id'] != rule['battle']['stage']):
        raise ValueError('新版战棋战斗状态已改变')


def _battle_health(row: dict, common: dict, characters: list) -> None:
    """按实际出战模板核对原生战报, 以十万分比保存血量并忽略空槽."""
    from .neural_matrix import report_hero

    heroes = {hero['temp_id']: hero for hero in _entries(row, 'hero').values()}
    expected = {_catalog()['heroes'][heroes[member['hero_id']]['id']]['hero']: heroes[member['hero_id']]
                for member in common['hero_list'] if member['hero_id']}
    seen = set()
    for character in characters:
        if not isinstance(character, dict):
            raise ValueError('新版战棋战报角色无效')
        current, maximum = character.get('2', 0), character.get('3', 0)
        if type(current) is not int or type(maximum) is not int:
            raise ValueError('新版战棋战报生命值无效')
        if current == maximum == 0 and character.get('1', 0) == 0:
            continue
        if (type(character.get('1')) is not int or character['1'] <= 0
                or not 0 <= current <= maximum < 2**63 or maximum == 0):
            raise ValueError('新版战棋战报生命值无效')
        hero = report_hero(character['1'])
        if hero not in expected or hero in seen:
            raise ValueError('新版战棋战报角色与队伍不符')
        seen.add(hero)
        expected[hero]['hp_ratio'] = current * 100000 // maximum
    if seen != expected.keys():
        raise ValueError('新版战棋战报缺少出战角色')


def settle_new_chess_battle(user: dict, battle: dict, result: int, info: dict) -> list:
    """先保存战后血量和胜败页面, 地图移除与探索奖励仍由对应选项执行一次."""
    chapter, row, _, pending, rule = _battle_context(user)
    _consume_dice(row, pending['dice'], rule.get('slots', []))
    if result in (1, 2):
        _battle_health(row, battle['common'], info.get('characters', []))
        row['trade']['chance_id'] = rule['battle']['win' if result == 1 else 'lose']
    del row['pending_battle']
    page = _trade_page(row, _board(chapter))
    page.pop('pos')
    return [(80055, dict(hero=list(_entries(row, 'hero').values()))), (80051, page)]
