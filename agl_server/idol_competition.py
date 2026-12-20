"""偶像竞赛的报名存档与赛程快照协议."""

from functools import lru_cache

from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def idol_competition_catalog() -> dict:
    """读取偶像竞赛配置中的活动和报名关卡, 避免把客户端编号写死."""
    data = read_client_data("""(function()
        local result={}
        for id,row in pairs(require('ActivityIdolCompetitionCfg')) do
            if type(row)=='table' and row.stage_id_list then
                result[tostring(id)]={stage_id_list=row.stage_id_list}
            end
        end
        return result
    end)()""")
    return {int(key): value for key, value in data.items() if str(key).isdigit()}


def idol_competition_state(user: dict, activity_id: int) -> dict:
    """返回指定活动的独立报名状态, 缺档时建立空状态."""
    catalog = idol_competition_catalog()
    if activity_id not in catalog:
        raise ValueError('偶像竞赛活动不存在')
    root = user.setdefault('idol_competition', {})
    if not isinstance(root, dict):
        raise ValueError('偶像竞赛存档无效')
    state = root.setdefault(str(activity_id), {'phase': 1, 'hero_setting': [], 'phase_record_list': [], 'user_info_list': []})
    if not isinstance(state, dict):
        raise ValueError('偶像竞赛活动存档无效')
    state.setdefault('phase', 1)
    state.setdefault('hero_setting', [])
    state.setdefault('phase_record_list', [])
    state.setdefault('user_info_list', [])
    return state


def idol_competition_pushes(user: dict) -> list[tuple]:
    """只为已有报名存档恢复 65101, 不主动开放在线活动."""
    root = user.get('idol_competition', {})
    if not isinstance(root, dict):
        return []
    pushes = []
    for key, state in root.items():
        if not str(key).isdigit() or not isinstance(state, dict):
            continue
        pushes.append((65101, {
            'activity_id': int(key),
            'phase': int(state.get('phase', 1)),
            'hero_setting_list': list(state.get('hero_setting', [])),
            'refresh_time': state.get('refresh_time', {
                'start_time': 0, 'round1_time': 0, 'round2_time': 0, 'round3_time': 0,
            }),
        }))
    return pushes


def idol_competition_request(user: dict, command: int, request: dict) -> dict:
    """处理报名和赛程查询, 只保存客户端提交的合法报名队伍."""
    activity_id = int(request.get('activity_id', 0))
    state = idol_competition_state(user, activity_id)
    if command == 65102:
        rows = request.get('hero_setting_list', [])
        if not isinstance(rows, list):
            raise ValueError('偶像竞赛报名队伍无效')
        allowed = set(idol_competition_catalog()[activity_id]['stage_id_list'])
        selected = []
        seen = set()
        for row in rows:
            stage_id = int(row.get('stage_id', 0))
            hero_id = int(row.get('hero_id', 0))
            if stage_id not in allowed or stage_id in seen or hero_id < 0:
                raise ValueError('偶像竞赛报名关卡或角色无效')
            seen.add(stage_id)
            selected.append({'stage_id': stage_id, 'hero_id': hero_id})
        state['hero_setting'] = selected
        return {'result': 0}
    if command == 65104:
        return {
            'result': 0,
            'phase_record_list': list(state.get('phase_record_list', [])),
            'user_info_list': list(state.get('user_info_list', [])),
        }
    raise ValueError('偶像竞赛指令无效')
