"""迭代校验挑战模式一至三. 只使用已开放的主活动和关卡子活动, 不生成排名奖励."""

import time
from functools import lru_cache

from .activity_battle import activity_battle_records
from .activity_data import build_available_activities
from .battle_rewards import grant_rewards, inventory_pushes
from .gameplay_protocol import read_client_data
from .neural_matrix import report_hero

# 每种模式依次为主模板, 战斗类型, 页面, 全重置, 领奖, 单关重置, 提示已读.
_MODES = ((393, 88, 89013, 89016, 89018, 89022, 89036),
          (403, 90, 89025, 89028, 89030, 89034, 89038),
          (417, 91, 89431, 89432, 89434, 89436, 89438))


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取关卡、任务和徽章条件, 将模式一普通关的两组词缀按配置顺序对应到战报 101 至 104."""
    rows = read_client_data("""(function()
    local activities=require('ActivityCfg')
    local pool=require('ActivityAffixPoolCfg')
    local affixTypes=require('AffixTypeCfg')
    local rewards=require('CoreVerificationClRewardCfg')
    local badges=require('CoreVerificationClBadgeCfg')
    local conditions=require('ConditionCfg')
    local settings=require('GameSetting')
    local function condition(id,key)
        local cfg=conditions[key]
        local p=cfg.params
        if cfg.type==11306 then return {id=id,kind=cfg.type,stage=p[2],required=p[1]} end
        return {id=id,kind=cfg.type,stage=p[1],target=p[2] or 0}
    end
    local result={}
    for mode,template in ipairs({393,403,417}) do
        local stages=require('CoreVerificationClMode'..mode..'Cfg')
        for _,id in ipairs(activities.get_id_list_by_activity_template[template]) do
            local child=activities[id].sub_activity_list[2]
            local rules={id=id,child=child,mode=mode,stages={},tasks={},badges={},
                budget=settings.core_verification_cl_cost.value[1]}
            for _,key in ipairs(stages.all) do
                local row=stages[key]
                if row.activity_id==child then
                    local stage={id=row.stage_id,challenge=row.stage_type==2,bonus=row.cost_limit_up or 0}
                    if mode==1 then
                        stage.affixes={}
                        for kind,group in ipairs({row.stage_buff,row.stage_debuff}) do
                            for index,pair in ipairs(group) do
                                local affix=pool[pair[1]].affix
                                local record=0
                                if not stage.challenge and index<=2 then record=100+(kind-1)*2+index end
                                table.insert(stage.affixes,{id=pair[1],kind=kind,cost=0,rate=pair[2],
                                    record=record,limit=affixTypes[affix[1]].max_level})
                            end
                        end
                    elseif mode==2 and stage.challenge then
                        stage.affixes={}
                        for kind,group in ipairs({row.stage_affix_buff,row.stage_affix_debuff}) do
                            for _,affix in ipairs(group) do
                                local cost=pool[affix].point
                                table.insert(stage.affixes,{id=affix,kind=kind,cost=cost,rate=kind==2 and cost*10 or 0})
                            end
                        end
                    end
                    table.insert(rules.stages,stage)
                end
            end
            for _,key in ipairs(rewards.all) do
                local row=rewards[key]
                if row.activity_id==child and row.reward_type==1 then
                    local task=condition(row.task_id,row.condition)
                    task.items=row.reward
                    table.insert(rules.tasks,task)
                end
            end
            for _,key in ipairs(badges.all) do
                local row=badges[key]
                if row.activity_id==id then table.insert(rules.badges,condition(row.id,row.unlock_condition)) end
            end
            table.insert(result,rules)
        end
    end
    return result
end)()""")
    return {row['id']: row for row in rows}


def _opened(activities: list, kind: int = 0) -> list:
    """同模板取客户端按结束时间和编号排序后最后写入缓存的主活动."""
    now = int(time.time())
    active = {r['activity_id']: r for r in activities if r['template'] in (393, 395, 403, 405, 417, 419)
              and r['state'] == 1 and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}
    result = []
    for mode, (template, battle, *_) in enumerate(_MODES, 1):
        if kind and kind != battle:
            continue
        main = max((r for r in active.values() if r['template'] == template),
                   key=lambda r: (r.get('stop_time', now + 5 * 365 * 86400), r['activity_id']), default=None)
        if not main:
            continue
        cfg = _catalog().get(main['activity_id'])
        if not cfg or cfg['mode'] != mode or active.get(cfg['child'], {}).get('template') != template + 2:
            continue
        result.append((cfg, main.get('start_time', 0), active[cfg['child']].get('start_time', 0)))
    return result


def _state(user: dict, edition: tuple) -> dict:
    """只读页面不初始化存档, 主活动或关卡重新开期时废弃旧进度."""
    cfg, start, child_start = edition
    state = user.get('core_challenge', {}).get(str(cfg['id']), {})
    if state.get('start') != start or state.get('child_start') != child_start:
        return dict(start=start, child_start=child_start, serial=0, read=False, stages={}, selected=[],
                    available=[], claimed=[], max_point=0)
    return state


def _save(user: dict, cfg: dict, state: dict) -> None:
    """按主活动独立保存, 保留其他期次和跨期图鉴."""
    user.setdefault('core_challenge', {})[str(cfg['id'])] = state


def _cleared(state: dict, stage: int) -> bool:
    """重置后历史最佳成绩不构成本轮通关."""
    return bool(state['stages'].get(str(stage), {}).get('heroes'))


def _affixes(cfg: dict, state: dict) -> dict:
    """第一模式从本轮普通关恢复已解锁等级, 旧档默认一级, 第二模式使用本期挑战池."""
    pool = {}
    for stage in cfg['stages']:
        if cfg['mode'] == 2 and stage['challenge']:
            pool.update((affix['id'], affix) for affix in stage['affixes'])
        if cfg['mode'] != 1 or stage['challenge'] or not _cleared(state, stage['id']):
            continue
        levels = state['stages'][str(stage['id'])].get('levels', {})
        for affix in stage['affixes']:
            level = levels.get(str(affix['id'])) if isinstance(levels, dict) else None
            if type(level) is not int or level == 50 or not 1 <= level <= affix['limit']:
                level = 1
            pool[affix['id']] = dict(affix, level=level)
    return pool


def _battle_levels(stage: dict, info: dict) -> dict[str, int]:
    """只保存本场普通关战报明确给出的升级, 客户端把 0 和 50 显示为一级."""
    records = activity_battle_records(info)
    levels = {}
    for affix in stage['affixes']:
        if not affix['record']:
            continue
        level = records.get(affix['record'], 1)
        if level > affix['limit']:
            raise ValueError('挑战战报词缀等级超出上限')
        if level > 1 and level != 50:
            levels[str(affix['id'])] = level
    return levels


def _rate(cfg: dict, state: dict, ids: list) -> int:
    """核对词缀归属, 数量和突触上限, 返回本场积分百分比."""
    pool = _affixes(cfg, state)
    budget = cfg['budget'] + sum(s['bonus'] for s in cfg['stages'] if _cleared(state, s['id']))
    if (len(set(ids)) != len(ids) or cfg['mode'] == 1 and len(ids) > 6
            or any(i not in pool for i in ids) or sum(pool[i]['cost'] for i in ids) > budget):
        raise ValueError('迭代校验词缀未解锁, 重复或超出上限')
    return 100 + sum(pool[i]['rate'] for i in ids)


def _total(state: dict) -> int:
    """只累计当前仍有锁队记录的成绩."""
    return sum(row['score'] for row in state['stages'].values() if row['heroes'])


def _page(cfg: dict, state: dict) -> tuple:
    """未通关挑战关使用零编号, 普通关只列本轮锁队与词缀等级, 任务保留已领标记."""
    mode = cfg['mode']
    page = dict(first_enter=not state['read'], common_stage=[], finish_assignment_list=[
        dict(assignment_id=t['id'], state=2 if t['id'] in state['claimed'] else int(t['id'] in state['available']))
        for t in cfg['tasks']])
    for stage in cfg['stages']:
        key = stage['id']
        row = state['stages'].get(str(key), {})
        heroes = row.get('heroes', [])
        if stage['challenge']:
            item = dict(stage_id=key if heroes else 0, challenge_lock=heroes,
                        max_challenge_value=row.get('best', 0), recently_challenge_value=row.get('score', 0))
            if mode == 3:
                item.update(min_seconds=row.get('seconds', 0), reset_challenge_value=row.get('previous', 0))
            else:
                item['challenge_buff'] = state['selected']
            page['challenge_stage'] = item
        elif heroes:
            item = dict(stage_id=key, common_lock_id=heroes)
            if mode == 3:
                item.update(max_value=row['best'], min_seconds=row['seconds'],
                            recently_normal_value=row['score'], reset_normal_value=row['previous'])
            page['common_stage'].append(item)
    if mode == 1:
        page['buff_list'] = [dict(buff_id=key, level=affix['level'], type=affix['kind'])
                             for key, affix in _affixes(cfg, state).items()]
    if mode == 3:
        page.update(cur_point=_total(state), max_point=state['max_point'])
    return _MODES[mode-1][2], page


def core_challenge_pushes(user: dict, activities: list, kind: int = 0) -> list:
    """登录和结算按模式发送页面, 已获图鉴跨期保留."""
    pages = [_page(e[0], _state(user, e)) for e in _opened(activities, kind)]
    badges = user.get('core_challenge_badges', {})
    if pages or badges:
        pages.append((89021, {'illustrated': [dict(illustrated_id=int(i), time=badges[i])
                                             for i in sorted(badges, key=int)]}))
    return pages


def _edition(activity: int, kind: int = 0) -> tuple:
    """拒绝未开放, 错误战斗类型或已被同期页面替代的活动."""
    for edition in _opened(build_available_activities(), kind):
        if edition[0]['id'] == activity:
            return edition
    raise ValueError('迭代校验挑战活动未开放')


def core_challenge_request(user: dict, cmd: int, req: dict) -> tuple:
    """按本轮已解锁等级校验词缀, 重置对应关卡时一并清除等级, 领奖由分发器统一提交."""
    edition = _edition(req['activity_id'])
    cfg, state = edition[0], _state(user, edition)
    mode = cfg['mode']
    _, _, _, reset, claim, single, read = _MODES[mode-1]
    response, before, after = {'result': 0}, [], []
    if cmd == read:
        state['read'] = True
    elif cmd == claim:
        ids = req['assignment_id']
        tasks = {r['id']: r for r in cfg['tasks']}
        if (not ids or len(ids) != len(set(ids)) or any(
                i not in tasks or i not in state['available'] or i in state['claimed'] for i in ids)):
            raise ValueError('挑战任务不属于本期, 未完成或已领取')
        gains = [dict(id=item, num=count) for i in ids for item, count in tasks[i]['items']]
        grant_rewards(user, gains)
        state['claimed'].extend(ids)
        response['reward_list'] = gains
        after = inventory_pushes(user)
    elif cmd in (reset, single):
        complete = all(_cleared(state, s['id']) for s in cfg['stages'])
        target = req['stage_id'] if cmd == single else 0
        if (not complete and (cmd == single or state['claimed'])
                or cmd == single and target not in {s['id'] for s in cfg['stages']}):
            raise ValueError('当前不可重置该挑战')
        for stage, row in state['stages'].items():
            if not target or int(stage) == target:
                row.update(heroes=[], previous=row['score'], score=0)
                row.pop('levels', None)
        state['selected'] = []
        state['serial'] += 1
        before = [_page(cfg, state)]
    elif (cmd, mode) in ((89014, 1), (89026, 2)):
        ids = req['buff_list']
        if mode == 1:
            pool = _affixes(cfg, state)
            for entry in ids:
                affix = pool.get(entry['buff_id'])
                if not affix or entry['level'] != affix['level'] or entry['type'] != affix['kind']:
                    raise ValueError('挑战词缀类型或等级无效')
            ids = [r['buff_id'] for r in ids]
        _rate(cfg, state, ids)
        state['selected'] = ids
    else:
        raise ValueError('挑战请求与活动模式不匹配')
    _save(user, cfg, state)
    return response, before, after


def prepare_core_challenge(user: dict, common: dict) -> dict:
    """锁定开战期次, 队员和选择, 仅挑战关可用所选词缀计分."""
    edition = _edition(common['activity_id'], common['type'])
    cfg, state = edition[0], _state(user, edition)
    stage = next((s for s in cfg['stages'] if s['id'] == common['dest']), None)
    opts = {r['key']: r['value'] for r in common.get('opts', [])}
    if (not stage or common.get('battle_times', 1) != 1 or len(opts) != len(common.get('opts', []))
            or opts.keys() != {1, 2} or opts[2] != [0] or opts[1] != state['selected']):
        raise ValueError('挑战关卡, 倍率或战斗选项无效')
    rows = [r for r in common['hero_list'] if r['hero_id']]
    heroes = [r['hero_id'] for r in rows]
    locked = {i for k, r in state['stages'].items() if int(k) != stage['id'] for i in r['heroes']}
    if (len(common['hero_list']) > 3 or not heroes or len(set(heroes)) != len(heroes)
            or any(r['hero_type'] != 1 for r in rows) or locked.intersection(heroes)
            or not set(heroes) <= {r['id'] for r in user.get('heroes', [])}):
        raise ValueError('出战队伍无效或角色已被其他关卡锁定')
    selected = opts[1] if stage['challenge'] else []
    return dict(start=edition[1], child_start=edition[2], serial=state['serial'], selected=selected,
                rate=_rate(cfg, state, selected), heroes=heroes, challenge=stage['challenge'])


def validate_core_challenge(user: dict, battle: dict) -> tuple:
    """在结算缓存命中前检查活动窗口和重置序号."""
    common = battle['common']
    edition = _edition(common['activity_id'], common['type'])
    state = _state(user, edition)
    snapshot = battle.get('core_challenge', {})
    if (battle['config']['id'] != common['dest'] or not snapshot
            or any(snapshot.get(k) != state[k] for k in ('start', 'child_start', 'serial'))):
        raise ValueError('挑战已重置或期次已变化')
    return edition[0], state


def _score(mode: int, challenge: bool, seconds: int, rate: int) -> int:
    """本地计分. 前两模式以450秒线性衰减, 第三模式按配置二次衰减."""
    if mode == 3:
        if challenge:
            return max(4000, 15000 - (4 * seconds * seconds + 4) // 5)
        return max(4000, 5060 - (seconds * seconds + 19) // 20)
    if not challenge:
        return 0
    return max(5000, 15000 * (450 - seconds) // 450) * rate // 100


def _achieved(rule: dict, stage: int, score: int, total: int, selected: list) -> bool:
    """指定词缀必须在本次挑战实际携带, 单关分与全局分分别判断."""
    kind = rule['kind']
    return rule['stage'] == stage and (
        kind == 11304 or kind == 11305 and score >= rule['target']
        or kind == 11306 and set(rule['required']) <= set(selected)
        or kind == 11307 and total >= rule['target'])


def finish_core_challenge(user: dict, battle: dict, context: tuple) -> None:
    """胜利后记录锁队和普通关词缀等级, 挑战分只取开战倍率, 本轮总分用于任务和徽章."""
    cfg, state = context
    snapshot, report = battle['core_challenge'], battle['reported']
    info = report['info']
    rows = [r for r in info.get('characters', []) if r.get('1') or r.get('3')]
    if (report['result'] not in (1, 2, 3) or not 0 <= info.get('2', -1) < 1 << 31
            or len(rows) != len(snapshot['heroes']) or any(r.get('3', 0) <= 0 for r in rows)
            or {report_hero(r.get('1', 0)) for r in rows} != set(snapshot['heroes'])):
        raise ValueError('挑战战报无效或队伍不一致')
    if report['result'] != 1:
        return
    stage, seconds = battle['common']['dest'], info['2'] // 1000
    score = _score(cfg['mode'], snapshot['challenge'], seconds, snapshot['rate'])
    old = state['stages'].get(str(stage), {})
    completed = dict(heroes=snapshot['heroes'], score=score, previous=old.get('score') or old.get('previous', 0),
                     best=max(old.get('best', 0), score), seconds=min(old.get('seconds', seconds), seconds))
    if cfg['mode'] == 1 and not snapshot['challenge']:
        rule = next(row for row in cfg['stages'] if row['id'] == stage)
        if levels := _battle_levels(rule, info):
            completed['levels'] = levels
    state['stages'][str(stage)] = completed
    total = _total(state)
    snapshot['total'] = total
    state['max_point'] = max(state['max_point'], total)
    for task in cfg['tasks']:
        if task['id'] not in state['available'] and _achieved(task, stage, score, total, snapshot['selected']):
            state['available'].append(task['id'])
    for badge in cfg['badges']:
        if _achieved(badge, stage, score, total, snapshot['selected']):
            user.setdefault('core_challenge_badges', {}).setdefault(str(badge['id']), int(time.time()))
    _save(user, cfg, state)
