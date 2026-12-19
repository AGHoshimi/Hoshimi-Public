"""怪物扮演的关卡资格、技能选择及进度恢复。"""

from functools import lru_cache

from .battle_progress import progress
from .gameplay_protocol import read_client_data

MONSTER_ACTIVITY = 282991


@lru_cache(maxsize=1)
def monster_catalog() -> list:
    """按客户端顺序只提取本玩法引用的关卡和技能条件。"""
    return read_client_data('''(function()
        local monsters=require('ActivityMonsterCosplayCfg')
        local stages=require('BattleActivityMonsterCosplayCfg')
        local talents=require('TalentTreeCfg')
        local conditions=require('ConditionCfg')
        local function target(row,kind)
            assert(#row.unlock_condition==1)
            local c=conditions[row.unlock_condition[1]]
            assert(c.type==kind and #c.params==1)
            return c.params[1]
        end
        local result={}
        for _,id in ipairs(monsters.all) do
            local m=monsters[id]
            local row={id=id,stages={},enhance=m.skill_stage,normal={},cores={}}
            for _,sid in ipairs(m.stage_list) do
                local s=stages[sid]
                local previous=s.pre_need_unlock_id_list
                if previous=='' then previous=setmetatable({},{json_array=true}) end
                table.insert(row.stages,{id=sid,chapter=target(s,11501),previous=previous})
            end
            for _,aid in ipairs(m.affix_list) do
                local t=talents[aid]
                if t.type==2 then table.insert(row.normal,aid)
                elseif t.type==1 then table.insert(row.cores,{id=aid,stage=target(t,11502)}) end
            end
            table.insert(result,row)
        end
        return result
    end)()''')


def _cleared(user: dict, stage: int) -> bool:
    """沿用战斗结算的胜利记录，重复过关只算一次。"""
    return progress(user, 72, stage).get('clear_times', 0) > 0


def validate_monster_battle(user: dict, common: dict, stage_id: int) -> None:
    """棋盘机会战沿用棋盘流程，独立关卡须通过章节和前置关校验。"""
    if stage_id in (5190740, 5190741):
        return
    if common.get('activity_id') != MONSTER_ACTIVITY or (common.get('battle_times') or 1) != 1:
        raise ValueError('怪物扮演活动或倍率无效')
    stage = next((s for m in monster_catalog() for s in m['stages'] if s['id'] == stage_id), None)
    if not stage or stage['chapter'] not in user.get('resident_board', {}).get('cleared', []):
        raise ValueError('怪物扮演关卡尚未解锁')
    if not all(_cleared(user, sid) for sid in stage['previous']):
        raise ValueError('请先通过怪物扮演前置关卡')


def _available_stages(user: dict, monster: dict, selected: list) -> list:
    """每个已通过的强化关只能绑定一次普通技能。"""
    used = {row['stage_id'] for row in selected}
    return [sid for sid in monster['enhance'] if sid not in used and _cleared(user, sid)]


def monster_data(user: dict) -> dict:
    """从战斗记录和技能选择恢复两只怪物，积分仅使用已保存的成绩。"""
    states = user.get('resident_monster', {})
    rows = []
    for monster in monster_catalog():
        state = states.get(str(monster['id']), {})
        selected = state.get('affix_list', [])
        finished = [s['id'] for s in monster['stages'] if _cleared(user, s['id'])]
        rows.append({'id': monster['id'], 'affix_list': selected, 'finished_stage': finished,
                     'finished_point_stage': state.get('finished_point_stage', []),
                     'skill_enhance_times': len(_available_stages(user, monster, selected))})
    return {'activity_id': MONSTER_ACTIVITY, 'monster_list': rows}


def monster_skill_request(user: dict, command: int, request: dict) -> tuple[dict, dict | None]:
    """只为有效变更生成新账号快照，查询和重复查看核心技能无需写盘。"""
    monster = next((m for m in monster_catalog() if m['id'] == request['monster_id']), None)
    if request['activity_id'] != MONSTER_ACTIVITY or not monster:
        raise ValueError('怪物扮演活动或角色无效')
    key = str(monster['id'])
    states = user.get('resident_monster', {})
    state = states.get(key, {})
    affix = request['affix_id']
    if command == 83402:
        selected = state.get('affix_list', [])
        if affix not in monster['normal'] or any(row['affix_id'] == affix for row in selected):
            raise ValueError('怪物技能无效或已强化')
        available = _available_stages(user, monster, selected)
        if not available:
            raise ValueError('怪物技能强化次数不足')
        binding = {'affix_id': affix, 'stage_id': available[0]}
        state = dict(state, affix_list=[*selected, binding])
        result = {'result': 0, 'affix_list': [binding]}
    else:
        active = state.get('active_core', [])
        changed = affix != 0 and affix not in active
        if changed:
            core = next((c for c in monster['cores'] if c['id'] == affix), None)
            if not core or not _cleared(user, core['stage']):
                raise ValueError('怪物核心技能无效或尚未解锁')
            active = [*active, affix]
            state = dict(state, active_core=active)
        rows = [{'affix_id': c['id'], 'is_activate': int(c['id'] in active)} for c in monster['cores']]
        result = {'result': 0, 'kernel_affix_list': rows}
        if not changed:
            return result, None
    return result, dict(user, resident_monster={**states, key: state})
