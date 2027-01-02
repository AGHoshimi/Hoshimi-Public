"""本机可加载的主题活动、主线解锁排期与常驻入口。"""

from functools import lru_cache
import json
import time

RESOURCE_ACTIVITY_THEME = 44

# 保留活动记录，结束旧换装图标及未采用的古远期次，避免重复同名入口。
HIDDEN_ACTIVITY_ENTRIES = {3700413, 4435002, 4435003, 4435004, 4435005}

# activity_id: (theme, template, sub_activity_ids)
RESOURCE_ACTIVITIES = {
    111: (0, 74, (4443301, 4443302, 4443303, 4443304)),
    4400101: (44, 1, ()),
    4400301: (44, 3, ()),
    4400303: (44, 3, ()),
    4405601: (44, 56, (4418201,)),
    4407301: (44, 73, ()),
    4407302: (44, 73, ()),
    4410001: (44, 100, (4435001, 4435002, 4435003, 4435004, 4435005)),
    4412001: (44, 120, (4405601,)),
    4418201: (44, 182, ()),
    4435001: (44, 350, ()),
    4435002: (44, 350, ()),
    4435003: (44, 350, ()),
    4435004: (44, 350, ()),
    4435005: (44, 350, ()),
    4443301: (44, 433, (4443401, 4443501)),
    4443302: (44, 433, (4443402, 4443502)),
    4443303: (44, 433, (4443403, 4443503)),
    4443304: (44, 433, (4443404, 4443504)),
    4443401: (44, 434, ()),
    4443402: (44, 434, ()),
    4443403: (44, 434, ()),
    4443404: (44, 434, ()),
    4443501: (44, 435, ()),
    4443502: (44, 435, ()),
    4443503: (44, 435, ()),
    4443504: (44, 435, ()),
}

# 常驻玩法在原主题活动结束后开放，父记录必须使用已结束的排期。
RESIDENT_ACTIVITY_MAINS = {
    281001: (28, 100, (280001, 281201, 271073, 282981, 281891, 282491, 281002, 282431, 281311, 282911, 282261, 282131, 282432, 281892, 282132, 283181, 271312, 272702, 281071, 281521, 282701, 282702, 282703, 282704, 282705)),
    321001: (32, 100, (321201, 323641, 323401, 321311, 321051, 322921, 323601, 321891, 321071, 322431, 322121, 322122, 323501, 322141, 321202)),
    331001: (33, 100, (332261, 333501, 333231, 332431, 331201, 331891, 323801, 331071, 331161, 332131, 331311)),
    3510001: (35, 100, (3539101, 3522101, 3530901, 3512001, 3524501, 3500301, 3500302, 3500303, 3500304, 3500305, 3500101, 3510701, 3513101, 3518901, 3524301, 3535001, 3521301)),
    3610001: (36, 100, (3600101, 3612001, 3618901, 3635001, 3639901, 3613101, 3639701, 3624301, 3600301, 3600302, 3600303, 3600304, 3600305, 3621301, 3610701, 3621401)),
    3710001: (37, 100, (3740601, 3721301, 3721302, 3733801, 3735001, 3734001, 3721601, 3718901, 3724301, 3712001, 3710701, 3713101, 3729101)),
    3810001: (38, 100, (3840801, 3840901, 3814801, 3822601, 3825501, 3818901, 3812001, 3821001, 3821002, 3811601, 3810701, 3835001, 3824301, 3813101, 3821301, 3838701)),
    3910001: (39, 100, (3900301, 3900302, 3900303, 3900304, 3900305, 3941101, 3913101, 3910701, 3938701, 3934205, 3912001, 3918901, 3921301, 3924301, 3924501, 3935001)),
    4010001: (40, 100, (4041301, 4038701, 4042101, 4038702, 4022101, 4042501, 4043001, 4043010, 4035001, 4034001, 4018901, 4038703, 4021301, 4010701, 4013101, 4012001, 4024301, 4036501, 4032301, 4042301, 4042901)),
    4110001: (41, 100, (4142701, 4138701, 4121401, 4121301, 4121302, 4118901, 4129201, 4134001, 4135001, 4110701, 4124301, 4113101, 4138501, 4112002, 4112001, 4143201, 4121101)),
    4210001: (42, 100, (4243101, 4218901, 4214801, 4212001, 4210701, 4213101, 4221301, 4224301, 4235001, 4222601)),
    4310001: (43, 100, (4312001, 4343601, 4318901, 4310701, 4321301, 4335001, 4300102, 4324301, 4322101)),
}

@lru_cache(maxsize=1)
def chapter_activity_catalog() -> list[dict]:
    """只读取主线解锁依赖及已核对页面资源的常驻玩法，补齐其子活动。"""
    from .gameplay_protocol import read_client_data
    return read_client_data('''(function()
        local result={};local seen={};local activities=require('ActivityCfg')
        local function add(id)
            if id==0 or seen[id] then return end
            local c=assert(activities[id], '活动配置缺失: '..id)
            seen[id]=true
            result[#result+1]={activity_id=id,theme=c.activity_theme,
                template=c.activity_template,sub_activity_id_list=c.sub_activity_list}
            for _,sub in ipairs(c.sub_activity_list) do add(sub) end
        end
        local function link(parent, child)
            if not seen[parent] then
                local c=assert(activities[parent], '活动配置缺失: '..parent)
                seen[parent]=true
                result[#result+1]={activity_id=parent,theme=c.activity_theme,
                    template=c.activity_template,sub_activity_id_list={}}
            end
            for _,row in ipairs(result) do if row.activity_id==parent then
                local exists=false
                for _,sub in ipairs(row.sub_activity_id_list) do if sub==child then exists=true end end
                if not exists then table.insert(row.sub_activity_id_list,child) end
            end end
        end
        local function linkParents(child)
            for _,parent in ipairs(activities.get_id_list_by_sub_activity_list[child] or {}) do
                if activities[parent] then link(parent,child) end
            end
        end
        local chapters=require('ChapterCfg')
        for _,id in ipairs(chapters.all) do
            if chapters[id].type==1 then
                add(chapters[id].activity_id);add(chapters[id].unlock_activity_id)
            end
        end
        local maps=require('ChapterMapCfg')
        for _,id in ipairs(maps.all) do
            if chapters[maps[id].chapter_id] and chapters[maps[id].chapter_id].type==1 then
                add(maps[id].activity_id)
            end
        end
        local clients=require('ChapterClientCfg')
        for _,id in ipairs(clients.get_id_list_by_toggle[8]) do add(clients[id].activity_id) end
        -- 新版战棋保留两组历史期次, 按实际章节配置补齐父子排期.
        for _,id in ipairs(require('NewWarChessLevelCfg').all) do
            local child=require('NewWarChessLevelCfg')[id].activity
            local parent=activities.get_id_list_by_sub_activity_list[child][1]
            add(parent)
            local root=activities.get_id_list_by_sub_activity_list[parent][1]
            if not seen[root] then
                local c=activities[root]
                seen[root]=true
                result[#result+1]={activity_id=root,theme=c.activity_theme,
                    template=c.activity_template,sub_activity_id_list={parent}}
            end
        end
        add(require('ActivityConst').SIGN)
        -- 历史玩法仅补齐已核对分支, 不开放同主题的其他玩法.
        for _,name in ipairs({'ActivityPtRepeatCfg','ActivityPt2Cfg','ActivityQuickTrainingCfg','ActivityLimitCalculationCfg','ActivityDodgeBarrageCfg','ActivityArtifactLevelCfg','SwimsuitBattleHeroCfg','ActivityMatrixCfg','StrategyMatrixCfg','PuzzleNewCfg','TangramPuzzleCfg','SimBusinessCfg','ActivityReforgeChapterCfg','ActivityRaceCfg','ActivitySoloChallengeCfg','ActivityCrossWaveCfg','TowerGameCfg','IchiBanTeaserCfg'}) do
            local cfg=require(name)
            for _,id in ipairs(cfg.all) do
                local usesActivityKey=name=='SwimsuitBattleHeroCfg' or name=='PuzzleNewCfg'
                    or name=='TangramPuzzleCfg' or name=='SimBusinessCfg'
                local child=usesActivityKey and id or cfg[id].activity_id
                local selectedParent=(activities.get_id_list_by_sub_activity_list[child] or {})[1]
                if name~='ActivityLimitCalculationCfg' or selectedParent==71281 or selectedParent==131281 or selectedParent==231281 then
                    add(child)
                    local parents=activities.get_id_list_by_sub_activity_list[child] or {}
                    local parent=parents[1]
                    if parent then
                        local branch=child
                        local c=activities[parent]
                        if c.activity_template~=100 then
                            add(parent)
                            branch=parent
                            local roots=activities.get_id_list_by_sub_activity_list[parent] or {}
                            parent=roots[1]
                            c=parent and activities[parent]
                        end
                        if parent then
                            if not seen[parent] then
                                seen[parent]=true
                                table.insert(result,{activity_id=parent,theme=c.activity_theme,
                                    template=c.activity_template,sub_activity_id_list={}})
                            end
                            for _,r in ipairs(result) do if r.activity_id==parent then
                                local exists=false
                                for _,sub in ipairs(r.sub_activity_id_list) do if sub==branch then exists=true end end
                                if not exists then table.insert(r.sub_activity_id_list,branch) end
                            end end
                        end
                    end
                end
            end
        end
        -- 集成考验只开放技能解锁引用完整的当前期, 旧期保留取证但不开放.
        add(4032301)
        -- 江胡只开放三名牌手及其对局分支, 保留同一活动容器里的其他玩法关闭.
        add(313431)
        link(313641,313431)
        link(311001,313641)
        -- 已接入的渔获和月饼保留各自活动分支, 不开放同主题其他玩法.
        add(71271)
        link(71001,71271)
        add(192271)
        link(192273,192271)
        link(191001,192273)
        add(191361)
        link(192273,191361)
        add(81361)
        link(81001,81361)
        -- 团雪单人与任务子活动单独开放, 团体入口继续关闭.
        link(221001,222581)
        link(222581,222591)
        for _,id in ipairs({222611,222612,222621,222622,222631,222632,220041,220042,220043,220044}) do
            add(id)
            link(222591,id)
        end
        -- 泡泡危机和旧版弹珠只开放已核对的成绩与领奖子活动.
        add(283091)
        link(280017,283091)
        link(280002,280017)
        link(280001,280002)
        link(281001,280001)
        add(3530901)
        link(3510001,3530901)
        add(303481)
        link(301001,303481)
        -- 春节红包作为常驻玩法, 七个红包阶段随父活动同时开放.
        add(313581)
        -- 泳装热度排行四周循环, 每个周期只开放当前轮次.
        add(282961)
        -- 属性擂台四期和单人心象历年配置进入本地周期候选集.
        for _,id in ipairs({212551,242551,302551,3825501}) do add(id);linkParents(id) end
        local hearts=require('SoloHeartDemonCfg')
        for _,id in ipairs(hearts.all) do
            for _,activity in ipairs(hearts[id].activity_id) do
                if activities[activity] then add(activity);linkParents(activity) end
            end
        end
        -- 两期轨道弹珠, 夏日雪球和玄素相映均已具备完整配置与结算.
        add(242791)
        link(241001,242791)
        add(312791)
        link(313641,312791)
        add(202341)
        link(201001,202341)
        add(4042901)
        link(4010001,4042901)
        -- 盛夏水枪只开放当前七日期次, 同一地图由本地排期或 GM 覆盖给出.
        add(282171)
        -- 普通与 SP 远征按本地周常驻开放, 只保留已核对的报名和结算入口.
        add(91551)
        link(91001,91551)
        add(192291)
        link(192301,192291)
        link(191001,192301)
        add(212291)
        link(212301,212291)
        link(211001,212301)
        -- 深海幻梦仅在当前平台包含完整入口配置时开放.
        if activities[71211] then
            add(71211)
            link(71001,71211)
        end
        -- 黄金矿工只接入已核对的八关及其祖先入口, 保留其他联动分支关闭.
        local branch=require('ActivityConst').ACTIVITY_GOLDMINER
        add(branch)
        while true do
            local parent=(activities.get_id_list_by_sub_activity_list[branch] or {})[1]
            if not parent then break end
            if not seen[parent] then
                local c=activities[parent]
                seen[parent]=true
                result[#result+1]={activity_id=parent,theme=c.activity_theme,
                    template=c.activity_template,sub_activity_id_list={}}
            end
            for _,row in ipairs(result) do if row.activity_id==parent then
                local exists=false
                for _,id in ipairs(row.sub_activity_id_list) do if id==branch then exists=true end end
                if not exists then table.insert(row.sub_activity_id_list,branch) end
            end end
            branch=parent
        end
        -- 情报兑换入口按商店的活动排期判断开放状态。
        add(require('ShopListCfg')[12].activity_id)
        return result
    end)()''')


def _guild_boss_windows(now: int) -> list[dict]:
    """联合攻坚每周一刷新, 周六转入挑战, 两阶段使用同一挑战期编号."""
    from .server_clock import business_day, refresh_hour
    day = business_day(now)
    monday = (day - (day - 4) % 7) * 86400 - (8 - refresh_hour()) * 3600
    saturday = monday + 5 * 86400
    return [dict(activity_id=aid, theme=0, template=template, sub_activity_id_list=[],
                 state=int(start <= now < end), start_time=start, stop_time=end)
            for aid, template, start, end in ((102, 57, monday, saturday), (103, 58, saturday, monday + 7 * 86400))]


def _swimsuit_heat_schedule(now: int) -> tuple[dict, list[dict]]:
    """按四周本地周期生成泳装热度主活动和唯一当前轮次."""
    from .activity_periods import DEFAULT_ANCHOR
    week = 7 * 86400
    cycle = 4 * week
    start = DEFAULT_ANCHOR + max(0, (now - DEFAULT_ANCHOR) // cycle) * cycle
    end = start + cycle
    current = 283171 + max(0, min(3, (now - start) // week))
    phase_start = start + (current - 283171) * week
    main = {
        'activity_id': 282961, 'theme': 28, 'template': 296, 'state': 1,
        'start_time': start, 'stop_time': end, 'sub_activity_id_list': [current],
    }
    children = [
        {
            'activity_id': activity, 'theme': 28, 'template': 317,
            'state': int(activity == current),
            'start_time': phase_start if activity == current else now - 30 * 86400,
            'stop_time': phase_start + week if activity == current else now - 86400,
            'sub_activity_id_list': [],
        }
        for activity in range(283171, 283175)
    ]
    return main, children


def _attribute_arena_schedule(now: int) -> tuple[int, int, int]:
    """按四个本地周档循环属性擂台, 每档内按业务日推进已配置轮次."""
    from .activity_periods import DEFAULT_ANCHOR
    blocks = ((212551, 7), (242551, 14), (302551, 14), (3825501, 21))
    cycle = sum(days for _, days in blocks)
    elapsed = max(0, (now - DEFAULT_ANCHOR) // 86400)
    position = elapsed % cycle
    start_offset = 0
    for activity, days in blocks:
        if position < start_offset + days:
            start = DEFAULT_ANCHOR + (elapsed - position + start_offset) * 86400
            return activity, start, start + days * 86400
        start_offset += days
    raise ValueError('属性擂台周期无效')


def _solo_heart_schedule(now: int, editions: list[int]) -> tuple[int, int, int]:
    """按单人心象配置顺序每 14 天轮换, 前七天挑战, 后七天命中心象领奖."""
    from .activity_periods import DEFAULT_ANCHOR
    if not editions:
        raise ValueError('单人心象没有可用期次')
    period = 14 * 86400
    index = max(0, (now - DEFAULT_ANCHOR) // period)
    start = DEFAULT_ANCHOR + index * period
    return editions[index % len(editions)], start, start + period


def _summer_water_schedule(now: int, result: dict[int, dict]) -> None:
    """按六期本地周循环或 GM 覆盖只开放当前赛程和地图."""
    from .summer_water import MAIN_ACTIVITY, summer_water_catalog, summer_water_period

    period = summer_water_period(now=now)
    active = period['activity_id']
    start, stop = period['start_time'], period['stop_time']
    if MAIN_ACTIVITY in result:
        result[MAIN_ACTIVITY].update(
            state=1, start_time=start, stop_time=stop, sub_activity_id_list=[active])
    for schedule in summer_water_catalog():
        activity = schedule['activity_id']
        if activity not in result:
            continue
        enabled = activity == active
        result[activity].update(
            state=int(enabled),
            start_time=start if enabled else start - 30 * 86400,
            stop_time=stop if enabled else start - 86400,
        )
    if 280044 in result:
        result[280044].update(
            state=0, start_time=start - 30 * 86400, stop_time=start - 86400)


def _weekly_expedition_schedule(now: int, result: dict[int, dict]) -> None:
    """普通与 SP 远征按北京时间周一 05:00 常驻并同期刷新."""
    from .guild_expedition import _week_window

    start, stop = _week_window(now)
    for activity in (91001, 91551, 191001, 192301, 192291,
                     211001, 212301, 212291):
        if activity in result:
            result[activity].update(state=1, start_time=start, stop_time=stop)


def _set_branch_window(result: dict, root: int, start: int, stop: int, active: bool) -> None:
    """设置一个活动分支的起止时间, 保证同一容器的旧子页面不泄漏."""
    pending, seen = [root], set()
    while pending:
        activity = pending.pop()
        if activity in seen or activity not in result:
            continue
        seen.add(activity)
        row = result[activity]
        row.update(
            state=int(active),
            start_time=start if active else start - 30 * 86400,
            stop_time=stop if active else start - 86400,
        )
        pending.extend(row.get('sub_activity_id_list') or [])


@lru_cache(maxsize=1)
def _marble_login_activity() -> int:
    """读取客户端登录时用于建立祖玛关卡索引的默认期次."""
    from .gameplay_protocol import read_client_data
    return read_client_data("require('ActivityConst').ACTIVITY_3_11_ZUMA")


@lru_cache(maxsize=1)
def _unavailable_activity_entrances() -> tuple[int, ...]:
    """按当前资源清单筛出缺少首页横幅或主页面的活动入口."""
    from config import STREAMING_ASSETS_DIR
    from .gameplay_protocol import read_client_data

    manifest = json.loads((STREAMING_ASSETS_DIR / 'AssetHash_Info.bytes').read_bytes())
    bundles = {row.split('|')[0].lower().split('@')[0].removesuffix('.ys')
               for row in manifest['assetHashList']}
    entrances = read_client_data('''(function()
        local cfg=require('ActivityEntraceCfg')
        local banner=require('SpritePathCfg').ActivityBannerTextures.path
        local result={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id];local paths={}
            for _,icon in ipairs(row.icon_list) do paths[#paths+1]=banner..icon end
            if row.prefab_path~='' then paths[#paths+1]=row.prefab_path end
            result[#result+1]={id=id,paths=paths}
        end
        return result
    end)()''')
    return tuple(row['id'] for row in entrances
                 if any('/'.join(path.lower().split('/')[:3]) not in bundles
                        for path in row['paths']))


def build_available_activities() -> list[dict]:
    """生成当前排期, 祖玛匹配默认期, 首页入口按客户端资源筛选."""
    now = int(time.time())
    result = {}
    for aid, (theme, template, subs) in RESOURCE_ACTIVITIES.items():
        result[aid] = {"activity_id": aid, "theme": theme, "template": template,
                       "state": 1, "sub_activity_id_list": list(subs)}
    for cfg in chapter_activity_catalog():
        result[cfg['activity_id']] = {**cfg, 'state': 1}
    heat_main, heat_children = _swimsuit_heat_schedule(now)
    result[heat_main['activity_id']] = heat_main
    for row in heat_children:
        result[row['activity_id']] = row
    arena, arena_start, arena_stop = _attribute_arena_schedule(now)
    arena_ids = (212551, 242551, 302551, 3825501)
    for activity in arena_ids:
        _set_branch_window(result, activity, arena_start, arena_stop, activity == arena)
    from .solo_heart_demon import solo_heart_catalog
    heart_ids = [activity for activity in solo_heart_catalog()[0]
                 if activity in result and result[activity].get('template') == 270]
    heart, heart_start, heart_stop = _solo_heart_schedule(now, heart_ids)
    for activity in heart_ids:
        _set_branch_window(result, activity, heart_start, heart_stop, activity == heart)
    marble = _marble_login_activity()
    for activity, row in result.items():
        if row['template'] == 279 and activity != marble:
            _set_branch_window(result, activity, now, now, False)
    for aid in HIDDEN_ACTIVITY_ENTRIES:
        if aid in result:
            result[aid] = {**result[aid], 'state': 0, 'start_time': now - 30 * 86400,
                'stop_time': now - 86400}
    for aid, (theme, template, subs) in RESIDENT_ACTIVITY_MAINS.items():
        result[aid] = {"activity_id": aid, "theme": theme, "template": template,
                       "state": 0, "start_time": now - 30 * 86400, "stop_time": now - 86400,
                       "sub_activity_id_list": list(subs)}
    from .gacha_catalog import draw_activities
    for cfg in draw_activities():
        result[cfg['activity_id']] = cfg
    from .skin_draw_catalog import skin_activities
    for cfg in skin_activities():
        result[cfg['activity_id']] = cfg
    from .activity_periods import (NEURAL_ALL_IDS, PERIOD_ACTIVITIES,
                                   neural_period, period_settings, period_window)
    settings = period_settings()
    for key, ids in PERIOD_ACTIVITIES.items():
        start, end = period_window(key, settings, now)
        for aid in ids:
            result[aid].update(start_time=start, stop_time=end)
    current, _ = neural_period(settings, now)
    visible = {current, current + 100, current + 200}
    for aid in NEURAL_ALL_IDS:
        if aid in result and aid not in visible:
            result[aid] = {**result[aid], 'state': 0,
                           'start_time': now - 30 * 86400, 'stop_time': now - 86400}
    for row in _guild_boss_windows(now):
        result[row['activity_id']] = row
    _summer_water_schedule(now, result)
    _weekly_expedition_schedule(now, result)
    # 入口单独结束, 主线解锁与常驻玩法继续使用各自的子活动排期.
    for aid in _unavailable_activity_entrances():
        if aid in result:
            result[aid].update(state=0, start_time=now - 30 * 86400,
                               stop_time=now - 86400)
    return sorted(result.values(), key=lambda row: str(row["activity_id"]))
