"""舞台竞赛的报名阵容和已有赛程, 不创建线上赛事."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按客户端顺序绑定赛事, 可用练习生和 NPC 资料."""
    return read_client_data("""(function()
        local races=require('ActivityIdolCompetitionCfg')
        local heroes=require('BackHomeHeroCfg')
        local result={races={},player_num={},heroes={},npcs=require('ActivityIdolCompetitionNpcCfg').all}
        for _,id in ipairs(races.all) do
            result.races[tostring(id)]=races[id].stage_id_list
            result.player_num[tostring(id)]=races[id].player_num
        end
        for _,id in ipairs(heroes.all) do
            if heroes[id].idol_usable==1 then table.insert(result.heroes,id) end
        end
        return result
    end)()""")


def _open_races(activities: list[dict], now: int):
    """主活动和所属场次同时开放时按主活动的子项顺序恢复."""
    opened = {row['activity_id']: row for row in activities if row['template'] in (328, 329)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    for parent in opened.values():
        if parent['template'] == 328:
            for child in parent['sub_activity_id_list']:
                if opened.get(child, {}).get('template') == 329 and str(child) in _catalog()['races']:
                    yield child


def _lineup(activity: int, rows: list) -> list[dict]:
    """每关一个不同的可用角色, 以关卡顺序保存并比较重复提交."""
    stages = _catalog()['races'][str(activity)]
    if not isinstance(rows, list) or len(rows) != len(stages):
        raise ValueError('报名阵容不完整')
    selected = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('报名记录无效')
        stage, hero = row.get('stage_id'), row.get('hero_id')
        if (type(stage) is not int or stage not in stages or stage in selected or type(hero) is not int
                or hero not in _catalog()['heroes'] or hero in selected.values()):
            raise ValueError('关卡或练习生无效')
        selected[stage] = hero
    return [{'stage_id': stage, 'hero_id': selected[stage]} for stage in stages]


def _snapshot(activity: int, state: dict) -> dict:
    """只恢复包含完整时间表的场次, 老档缺少时间表时保留原数据."""
    if not isinstance(state, dict) or not isinstance(state.get('refresh_time'), dict):
        raise ValueError('缺少赛事时间表')
    phase = state.get('phase')
    if type(phase) is not int or not 1 <= phase <= 5:
        raise ValueError('赛事阶段无效')
    times = {}
    previous = 0
    for field in ('start_time', 'round1_time', 'round2_time', 'round3_time'):
        stamp = state['refresh_time'].get(field)
        if type(stamp) is not int or not previous < stamp <= 0xffffffff:
            raise ValueError('赛事时间无效')
        times[field] = previous = stamp
    rows = state.get('hero_setting', [])
    return {'activity_id': activity, 'phase': phase, 'refresh_time': times,
            'hero_setting_list': [] if rows == [] else _lineup(activity, rows)}


def idol_competition_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """关闭或损坏的场次不影响其他活动登录, 也不修改原档."""
    root = user.get('idol_competition')
    if not isinstance(root, dict) or not root:
        return []
    pushes = []
    for activity in _open_races(activities, int(time.time())):
        try:
            pushes.append((65101, _snapshot(activity, root.get(str(activity)))))
        except ValueError:
            continue
    return pushes


def _schedule(state: dict, page: dict) -> dict:
    """核对固定参赛人数, 淘汰轮次, 选手引用和关卡归属, 不返回空赛程或超前赛果."""
    phases, players = state.get('phase_record_list'), state.get('user_info_list')
    if (page['phase'] < 2 or not page['hero_setting_list'] or not isinstance(phases, list) or not phases
            or not isinstance(players, list) or not players):
        raise ValueError('暂无赛程')
    player_num = _catalog()['player_num'].get(str(page['activity_id']))
    if type(player_num) is not int or player_num <= 0 or len(players) != player_num:
        raise ValueError('赛程选手数量无效')
    participants = set()
    for player in players:
        uid, npc = player['user_id'], player.get('npc_id', 0)
        if type(uid) is not int or uid <= 0 or uid in participants or type(npc) is not int:
            raise ValueError('赛程选手无效')
        if npc:
            if npc not in _catalog()['npcs']:
                raise ValueError('未知 NPC')
        else:
            base = player['user_base']
            if not isinstance(base['nick'], str) or not _numbers(base, ('icon', 'icon_frame')):
                raise ValueError('选手资料无效')
        participants.add(uid)
    seen = set()
    stages = _catalog()['races'][str(page['activity_id'])]
    for row in phases:
        phase, records = row['phase'], row['record_list']
        if (type(phase) is not int or not 3 <= phase <= min(5, page['phase'] + 1) or phase in seen
                or not isinstance(records, list) or not 1 <= len(records) <= 2 ** (5 - phase)):
            raise ValueError('淘汰轮次无效')
        seen.add(phase)
        for match in records:
            first, second = match['user1_id'], match['user2_id']
            details = match.get('battle_detail_list', [])
            if (first == second or first not in participants or second not in participants
                    or not _numbers(match, ('final_battle_result',)) or not isinstance(details, list)
                    or phase > page['phase'] and (details or match['final_battle_result'])):
                raise ValueError('比赛记录无效')
            for detail in details:
                if not _numbers(detail, ('stage_id', 'battle_result')) or detail['stage_id'] not in stages:
                    raise ValueError('对战关卡无效')
                for field in ('user1_battle_data', 'user2_battle_data'):
                    data = detail[field]
                    if (not _numbers(data, ('hero_id', 'score', 'peculiarity_score', 'skill_add_score', 'skill_decrease_score'))
                            or type(data.get('is_npc_hero', False)) is not bool):
                        raise ValueError('对战分数无效')
    return {'result': 0, 'phase_record_list': phases, 'user_info_list': players}


def _numbers(row: dict, fields: tuple) -> bool:
    """检查快照中的必填 uint32, 避免编码器对损坏数据补零."""
    return all(type(row[field]) is int and 0 <= row[field] <= 0xffffffff for field in fields)


def idol_competition_request(user: dict, command: int, request: dict) -> tuple[dict, dict | None]:
    """查询和重复提交不写盘, 报名只替换当前场次的阵容."""
    activity, now = request['activity_id'], int(time.time())
    root = user.get('idol_competition')
    key = str(activity)
    if not isinstance(root, dict) or key not in root or activity not in _open_races(build_available_activities(), now):
        raise ValueError('赛事未开放')
    state = root[key]
    page = _snapshot(activity, state)
    if command == 65104:
        try:
            return _schedule(state, page), None
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError('赛事记录损坏') from error
    if command != 65102 or page['phase'] != 1 or now >= page['refresh_time']['start_time']:
        raise ValueError('非报名阶段')
    lineup = _lineup(activity, request['hero_setting_list'])
    owned = {hero['id'] for hero in user.get('heroes', []) if hero.get('unlock', 1)}
    if any(row['hero_id'] not in owned for row in lineup):
        raise ValueError('练习生未解锁')
    if page['hero_setting_list'] == lineup:
        return {'result': 0}, None
    updated = {**root, key: {**state, 'hero_setting': lineup}}
    return {'result': 0}, {**user, 'idol_competition': updated}
