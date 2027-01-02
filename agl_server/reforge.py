"""危机预演的章节进度, 局内编队与技能资金账本."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data

_METRICS = ('min_lose_point', 'min_use_gold', 'min_use_seconds')


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """读取主活动, 统计图上限, 章节前置, 队伍费用和技能槽位."""
    cfg = read_client_data("""(function()
    local chapters=require('ActivityReforgeChapterCfg')
    local levels=require('ActivityReforgeLevelCfg')
    local teams=require('ActivityReforgeTeamCfg')
    local skills=require('ActivityReforgeSkillCfg')
    local settings=require('ActivityReforgeGameSettingCfg')
    local main=settings[settings.all[1]]
    local result={parent=main.activity_id,bars=main.bar_num_max,chapters={},levels={},teams={},skills={}}
    for _,id in ipairs(chapters.all) do
        local c=chapters[id]
        table.insert(result.chapters,{id=id,front=c.front_chapter_activity_id,levels=c.level_list,
            reward=c.reward_money,skills=c.get_skill_list})
    end
    for _,id in ipairs(levels.all) do
        local l=levels[id]
        table.insert(result.levels,{id=id,teams=l.team_list,waves=l.wave_list,reward=l.reward_money,
            free=#l.free_skill_list>0 and l.free_skill_list or nil,ban=#l.ban_skill_list>0 and l.ban_skill_list or nil})
    end
    for _,id in ipairs(teams.all) do table.insert(result.teams,{id=id,cost=teams[id].cost,heroes=teams[id].team_info}) end
    for _,id in ipairs(skills.all) do
        local s=skills[id]
        table.insert(result.skills,{id=id,slot=s.slot,cost=s.cost,count=s.count,locked=s.is_lock})
    end
    return result
end)()""")
    for key in ('chapters', 'levels', 'teams', 'skills'):
        cfg[key] = {row['id']: row for row in cfg[key]}
    return cfg


def _progress(user: dict, activities: list) -> tuple:
    """根据已通过关卡重算一次性资金和章节解锁, 不把活动资金计入普通金币."""
    now = int(time.time())
    active = {r['activity_id']: r['template'] for r in activities if r['template'] in (289, 290)
              and r['state'] == 1 and r.get('start_time', 0) <= now < r.get('stop_time', now + 1)}
    if 289 not in active.values() or active.get(_catalog()['parent']) != 289:
        return {}, {}
    cfg = _catalog()
    state = user.get('reforge', {})
    done = {r['stage_id']: r for r in state.get('finished', []) if r.get('times', 0) > 0}
    gold = state.get('initial_gold', 0)
    unlocked, complete, chapters = [], {0}, {}
    for key, chapter in cfg['chapters'].items():
        ready = chapter['front'] in complete
        finished = [done[k] for k in chapter['levels'] if ready and k in done]
        gold += sum(cfg['levels'][r['stage_id']]['reward'] for r in finished)
        if len(finished) == len(chapter['levels']):
            gold += chapter['reward']
            unlocked.extend(chapter['skills'])
            complete.add(key)
        if active.get(key) == 290:
            chapters[key] = dict(chapter_id=key, finish_stage_list=finished, is_reward=int(key in complete),
                                 is_unlock=int(ready), is_being_challenged=0)
    return dict(activity_id=cfg['parent'], gold=gold, skill=unlocked), chapters


def reforge_pushes(user: dict, activities: list) -> list:
    """登录按主活动, 章节的顺序恢复等级, 队伍, 资金和技能."""
    page, chapters = _progress(user, activities)
    if not page:
        return []
    current = user.get('reforge', {}).get('current', {})
    key = current.get('chapter_id')
    if key in chapters and chapters[key]['is_unlock']:
        info = current['save_stage_info']
        if info['stage_id'] in _catalog()['chapters'][key]['levels']:
            chapters[key].update(is_being_challenged=1, save_stage_info=info)
    return [(84001, page), *((84003, row) for row in chapters.values())]


def _team(command: int, req: dict, info: dict) -> None:
    """单支队伍至多出战一次, 仅允许调入空波次, 重置退还已支付升级费."""
    key = req['team_id']
    team = next((t for t in info['team_list'] if t['team_id'] == key), None)
    waves = info['wave_list']
    if not team or any(w['is_pass'] for w in waves):
        raise ValueError('队伍不存在或已进入战斗阶段')
    if command == 84006:
        target = next((w for w in waves if w['wave_id'] == req['wave_id']), None)
        if not target or target['team']:
            raise ValueError('目标波次无效或已被占用')
        for wave in waves:
            if wave['team'] == key:
                wave['team'] = 0
        target['team'] = key
        return
    costs = _catalog()['teams'][key]['cost']
    level = team['level']
    if command == 84008 and 1 <= level <= len(costs) and info['gold'] >= costs[level-1]:
        info['gold'] -= costs[level-1]
        team['level'] += 1
    elif command == 84010 and 1 < level <= len(costs)+1:
        info['gold'] += sum(costs[:level-1])
        team['level'] = 1
    else:
        raise ValueError('队伍等级或局内资金不足')


def _skill(command: int, key: int, info: dict, level: dict, unlocked: list) -> None:
    """区分免费和已购技能, 主动技能按槽替换, 有限次数已用技能不可出售."""
    skill = _catalog()['skills'].get(key)
    if not skill or key in level.get('ban', ()) or skill['locked'] and key not in unlocked:
        raise ValueError('技能未开放')
    free = key in level.get('free', ())
    owned = next((r for r in info['skill_list'] if r['skill_id'] == key), None)
    if command == 84012:
        exhausted = owned and 0 < skill['count'] == owned['use_times']
        if free or (owned and not exhausted) or info['gold'] < skill['cost']:
            raise ValueError('无法购买该技能')
        info['gold'] -= skill['cost']
        if exhausted:
            owned['use_times'] = 0
        else:
            info['skill_list'].append(dict(skill_id=key, use_times=0))
        return
    if not free and (not owned or skill['count'] >= 0 and owned['use_times'] >= skill['count']):
        raise ValueError('没有可用技能')
    active = info['select_active_skill_list']
    passive = info['select_passive_skill_list']
    slot = skill['slot']
    selected = key in passive or any(s['id'] == key for s in active)
    if command == 84014 and not selected:
        if slot:
            active[:] = [s for s in active if s['slot'] != slot]
            active.append(dict(id=key, slot=slot))
        else:
            passive.append(key)
        return
    if command == 84018 and owned and not free and (skill['count'] < 0 or not owned['use_times']):
        info['skill_list'].remove(owned)
        info['gold'] += skill['cost']
    elif command != 84016 or not selected:
        raise ValueError('无法出售或切换技能')
    if selected:
        if slot:
            active[:] = [s for s in active if s['id'] != key]
        else:
            passive.remove(key)


def _best_metrics(account: dict, stage: int) -> tuple | None:
    """每个本机账号只统计一份有效的整关历史, 不按挑战次数加权."""
    state = account.get('reforge')
    if not isinstance(state, dict) or not isinstance(state.get('finished'), list):
        return None
    for row in state['finished']:
        if (not isinstance(row, dict) or type(row.get('stage_id')) is not int or row['stage_id'] != stage
                or type(row.get('times')) is not int or row['times'] <= 0):
            continue
        metrics = tuple(row.get(field) for field in _METRICS)
        if all(type(value) is int and 0 <= value <= 0xffffffff for value in metrics):
            return metrics
    return None


def reforge_statistics(user: dict, request: dict) -> dict:
    """已通关者可查看本机分布, 各指标等宽分组, 零值归入首组."""
    from .resident_hodur_rank import rank_accounts
    chapter, stage = request['chapter_id'], request['stage_id']
    _, chapters = _progress(user, build_available_activities())
    if (not chapters.get(chapter, {}).get('is_unlock') or stage not in _catalog()['chapters'][chapter]['levels']
            or _best_metrics(user, stage) is None):
        raise ValueError('危机预演关卡未开放或未通关')
    bars = _catalog()['bars']
    if not 1 <= bars <= 0xffffffff:
        raise ValueError('危机预演统计配置无效')
    samples = [metrics for account in rank_accounts(user, False) if (metrics := _best_metrics(account, stage))]
    groups = []
    for metric, values in enumerate(zip(*samples), 1):
        step = max(1, (max(values) + bars - 1) // bars)
        counts = {}
        for value in values:
            index = max(1, (value + step - 1) // step)
            counts[index] = counts.get(index, 0) + 1
        groups.append({'id': metric, 'step': step, 'range_value_list': [
            {'index': index, 'value': counts[index]} for index in sorted(counts)]})
    return {'result': 0, 'all_player_stage_info': groups}


def reforge_request(user: dict, command: int, req: dict) -> tuple:
    """先校验开放期和当前局归属, 成功变更在回调前推送整页, 资金只在本局使用."""
    page, chapters = _progress(user, build_available_activities())
    chapter, stage = req['chapter_id'], req['stage_id']
    if not chapters.get(chapter, {}).get('is_unlock') or stage not in _catalog()['chapters'][chapter]['levels']:
        raise ValueError('危机预演章节或关卡未开放')
    state = user.setdefault('reforge', {})
    current = state.get('current', {})
    info = current.get('save_stage_info', {})
    level = _catalog()['levels'][stage]
    if command == 84004:
        info = dict(stage_id=stage, gold=page['gold'], skill_list=[],
                    wave_list=[dict(wave_id=k, team=0, is_pass=0) for k in level['waves']],
                    team_list=[dict(team_id=k, level=1) for k in level['teams']],
                    select_active_skill_list=[], select_passive_skill_list=[])
        state['current'] = dict(chapter_id=chapter, save_stage_info=info)
        state['revision'] = state.get('revision', 0) + 1
        return {'result': 0}, [], []
    if chapter != current.get('chapter_id') or stage != info.get('stage_id'):
        raise ValueError('当前关卡不匹配')
    if command == 84020:
        del state['current']
        state['revision'] = state.get('revision', 0) + 1
        return {'result': 0}, [], []
    if command == 84022:
        if ([row['wave_id'] for row in info['wave_list']] != level['waves']
                or any(row['is_pass'] != 1 or not isinstance(row.get('wave_battle_end_info'), dict)
                       for row in info['wave_list'])):
            raise ValueError('危机预演仍有波次未完成')
        finished = state.setdefault('finished', [])
        previous = next((row for row in finished if row['stage_id'] == stage), None)
        result = dict(stage_id=stage, times=(previous or {}).get('times', 0) + 1,
                      min_lose_point=sum(row['wave_battle_end_info'].get('lose_point', 0)
                                         for row in info['wave_list']),
                      min_use_gold=sum(row['wave_battle_end_info'].get('use_gold', 0)
                                       for row in info['wave_list']),
                      min_use_seconds=sum(row['wave_battle_end_info'].get('use_seconds', 0)
                                          for row in info['wave_list']))
        if any(not 0 <= result[field] <= 0xffffffff for field in _METRICS):
            raise ValueError('危机预演累计成绩无效')
        if previous:
            previous['times'] = result['times']
            for field in _METRICS:
                previous[field] = min(previous.get(field, result[field]), result[field])
        else:
            finished.append(result)
        del state['current']
        state['revision'] = state.get('revision', 0) + 1
        return {'result': 0, 'stage_info': result}, [], []
    if all(row['is_pass'] for row in info['wave_list']):
        raise ValueError('危机预演已完成全部波次')
    if command in (84006, 84008, 84010):
        _team(command, req, info)
    elif command in (84012, 84014, 84016, 84018):
        _skill(command, req['skill_id'], info, level, page['skill'])
    else:
        raise ValueError('未知危机预演请求')
    # 使用请求副本中的局面版本, 拒绝放弃重开或改配后收到的旧战报.
    state['revision'] = state.get('revision', 0) + 1
    return {'result': 0}, [(84027, current)], []


def _battle_wave(info: dict, level: dict, wave: int) -> dict:
    """校验整关编队, 仅允许挑战下一波或按原战斗配置重试最近通过的一波."""
    waves = info['wave_list']
    teams = {item['team'] for item in waves}
    if ([item['wave_id'] for item in waves] != level['waves'] or len(teams) != len(waves)
            or not teams.issubset(level['teams'])):
        raise ValueError('危机预演波次编队不完整')
    previous = None
    for item in waves:
        if not item['is_pass']:
            if item['wave_id'] == wave:
                return item
            break
        previous = item
    if previous and previous['wave_id'] == wave and isinstance(previous.get('wave_battle_end_info'), dict):
        return previous
    raise ValueError('危机预演须按波次依次出战')


def prepare_reforge_battle(user: dict, common: dict) -> dict:
    """校验危机预演当前关卡和波次, 返回客户端战斗配置的地图编号."""
    state = user.get('reforge', {}).get('current', {})
    info = state.get('save_stage_info', {})
    chapter = common.get('activity_id')
    _, chapters = _progress(user, build_available_activities())
    if (state.get('chapter_id') != chapter or not chapters.get(chapter, {}).get('is_unlock')
            or info.get('stage_id') not in _catalog()['chapters'][chapter]['levels']):
        raise ValueError('危机预演章节不匹配')
    wave = common.get('dest')
    level = _catalog()['levels'].get(info.get('stage_id'))
    if not level or (common.get('battle_times') or 1) != 1:
        raise ValueError('危机预演波次不匹配')
    row = _battle_wave(info, level, wave)
    team = next((item for item in info['team_list'] if item['team_id'] == row['team']), None)
    if not team:
        raise ValueError('危机预演波次队伍无效')
    templates = _catalog()['teams'][row['team']]['heroes']
    heroes = [hero for hero in common['hero_list'] if hero['hero_id']]
    if (not 1 <= team['level'] <= len(templates) or any(hero['hero_type'] != 2 for hero in heroes)
            or [hero['hero_id'] for hero in heroes] != templates[team['level'] - 1]):
        raise ValueError('危机预演出战阵容与队伍等级不匹配')
    stage = read_client_data(
        f"(function() local r=require('ActivityReforgeWaveCfg')[{int(wave)}]; "
        "return r and r.map_id or 0 end)()")
    if not stage:
        raise ValueError('危机预演波次地图缺失')
    return {'stage': stage}


def validate_reforge_battle(user: dict, battle: dict) -> None:
    """重放危机预演战斗前再次校验当前波次仍属于开战快照."""
    if battle.get('settlement') is not None:
        return
    if battle.get('reforge_revision', 0) != user.get('reforge', {}).get('revision', 0):
        raise ValueError('危机预演局面已变更')
    prepared = prepare_reforge_battle(user, battle['common'])
    if prepared['stage'] != battle['config']['id']:
        raise ValueError('危机预演战斗地图不匹配')


def _wave_health(battle: dict) -> list:
    """仅保留本波试用模板对应的角色血量, 兼容战报里的模板编号和角色编号."""
    from .battle_data import _resolve_battle_hero_id
    heroes = {}
    for hero in battle['common']['hero_list']:
        template = hero['hero_id']
        if template:
            actual = _resolve_battle_hero_id(template, 2)
            heroes[template] = heroes[actual] = actual
    health = {}
    for row in battle['reported']['info'].get('characters', []):
        uid = heroes.get(row.get('1'))
        left, maximum = row.get('2', 0), row.get('3', 0)
        if uid and type(left) is int and type(maximum) is int and 0 <= left <= maximum <= 0xffffffff and maximum:
            health[uid] = dict(hero_id=uid, left_hp=left, max_hp=maximum)
    return list(health.values())


def _consume_skills(info: dict, level: dict) -> int:
    """免费和无限次技能不计入结算花费, 有限次数耗尽后卸下并允许重购."""
    selected = {row['id'] for row in info['select_active_skill_list']} | set(info['select_passive_skill_list'])
    pending = selected.difference(level.get('free', ()))
    spent, expired = 0, set()
    for row in info['skill_list']:
        key = row['skill_id']
        if key not in pending:
            continue
        pending.remove(key)
        skill = _catalog()['skills'].get(key)
        if not skill or type(row.get('use_times')) is not int or not 0 <= row['use_times'] < 0xffffffff:
            raise ValueError('危机预演技能次数无效')
        if skill['count'] > 0 and not row['use_times']:
            spent += skill['cost']
        row['use_times'] += 1
        if row['use_times'] == skill['count']:
            expired.add(key)
        elif 0 <= skill['count'] < row['use_times']:
            raise ValueError('危机预演技能次数已耗尽')
    if pending:
        raise ValueError('危机预演技能未购买')
    info['select_active_skill_list'] = [s for s in info['select_active_skill_list'] if s['id'] not in expired]
    info['select_passive_skill_list'] = [key for key in info['select_passive_skill_list'] if key not in expired]
    return spent


def complete_reforge_battle(user: dict, battle: dict, seconds: int) -> dict:
    """在同一结算中保存出战技能和角色血量, 扣除次数后推送可继续挑战的局面."""
    current = user['reforge']['current']
    info = current['save_stage_info']
    wave = battle['common']['dest']
    level = _catalog()['levels'][info['stage_id']]
    row = _battle_wave(info, level, wave)
    if row['is_pass']:
        # 重试沿用该波技能和费用, 不消耗休整时为下一波准备的技能.
        row['wave_battle_end_info'].update(use_seconds=seconds, battle_hero_list=_wave_health(battle))
        return current
    team = next(item for item in info['team_list'] if item['team_id'] == row['team'])
    spent = sum(_catalog()['teams'][row['team']]['cost'][:team['level'] - 1])
    active, passive = info['select_active_skill_list'], info['select_passive_skill_list']
    spent += _consume_skills(info, level)
    row['is_pass'] = 1
    row['wave_battle_end_info'] = dict(lose_point=0, use_seconds=seconds, use_gold=spent,
                                       battle_hero_list=_wave_health(battle), select_active_skill_list=active,
                                       select_passive_skill_list=passive, token=0)
    return current
