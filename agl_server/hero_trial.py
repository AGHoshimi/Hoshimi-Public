"""角色和换装试用的活动排期、关卡、队伍与奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_progress import progress
from .battle_rewards import grant_rewards
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _trial_catalog() -> dict:
    """按试用页的主活动和子活动组织条目，保留配置顺序。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local result={}
        local function add(trials,kind,template)
            for _,id in ipairs(trials.all) do
                local row=trials[id]
                local parents=activities.get_id_list_by_sub_activity_list[row.activity_id]
                local parent=parents and activities[parents[1]]
                if parent and parent.activity_template==template then
                    result[#result+1]={kind=kind,id=id,main=parents[1],sub=row.activity_id,
                        stage=row.stage_id,rewards=row.reward_list or row.reward,auto=row.auto_receive==1}
                end
            end
        end
        add(require('ActivityHeroTrialCfg'),20,107)
        add(require('ActivitySkinTrialCfg'),21,131)
        return result
    end)()""")
    catalog = {}
    for row in rows:
        catalog.setdefault((row['main'], row['sub']), []).append(row)
    return catalog


def _open_trials(activities: list[dict]):
    """仅返回排期中主活动和对应子活动同时开放的试用。"""
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    for main, row in active.items():
        if row['template'] in (107, 131):
            for sub in row['sub_activity_id_list']:
                if sub in active:
                    yield from _trial_catalog().get((main, sub), ())


def activity_trial(kind: int, trial_id: int, activity_id: int | None = None) -> dict:
    """角色开战携带主活动，换装开战携带子活动，换装领奖只携带配置编号。"""
    for row in _open_trials(build_available_activities()):
        if row['kind'] == kind and row['id'] == trial_id:
            expected = row['main'] if kind == 20 else row['sub']
            if activity_id is None or activity_id == expected:
                return row
    raise ValueError('试用未开放或条目不匹配')


def _trial_rewards(row: dict) -> list[dict]:
    """保留试用奖励的配置顺序。"""
    return [{'id': item, 'num': amount} for item, amount in row['rewards']]


def complete_activity_trial(record: dict, common: dict, stage: int) -> list[dict]:
    """首次获胜时记录条目，自动领取的换装奖励并入本次战斗掉落。"""
    row = activity_trial(common['type'], common['dest'], common.get('activity_id', 0))
    if row['stage'] != stage:
        raise ValueError('试用关卡不匹配')
    states = record.setdefault('trial_states', {})
    key = str(row['id'])
    if key in states:
        return []
    states[key] = 2 if row['auto'] else 1
    return _trial_rewards(row) if row['auto'] else []


def trial_pushes(user: dict, activities: list[dict], kind: int | None = None) -> list[tuple]:
    """存档以 1 表示可领、2 表示已领，换装页面的两种状态编号相反。"""
    groups = {}
    for row in _open_trials(activities):
        if kind is not None and row['kind'] != kind:
            continue
        states = progress(user, row['kind'], row['stage']).get('trial_states', {})
        state = states.get(str(row['id']), 0)
        if row['kind'] == 20:
            group = (11035, row['main'])
            info = {'id': row['id'], 'challenge_state': state}
        else:
            group = (11055, row['main'])
            info = {'id': row['id'], 'state': 3 - state if state else 0}
        groups.setdefault(group, []).append(info)
    return [(code, {'activity_id': main, 'activity_info': rows})
            for (code, main), rows in groups.items()]


def claim_trial(user: dict, command: int, request: dict) -> dict:
    """按通关条目一次性发放配置奖励，领取标记随库存一起保存。"""
    if command == 11036:
        row = activity_trial(20, request['id'], request['activity_id'])
    else:
        row = activity_trial(21, request['cfg_id'])
    record = progress(user, row['kind'], row['stage'])
    states = record.get('trial_states', {})
    key = str(row['id'])
    if row['auto'] or record.get('clear_times', 0) <= 0 or states.get(key) != 1:
        raise ValueError('试用未通关或已领取')
    rewards = _trial_rewards(row)
    grant_rewards(user, rewards)
    states[key] = 2
    return {'result': 0, 'item_list': rewards}


def prepare_hero_trial_battle(common: dict, config: dict) -> None:
    """校验关卡指定的全部试用成员，并按请求顺序使用配置模板。"""
    templates = {hero: template for hero, template in (config.get('hero_list') or []) if hero}
    if not templates or any(not template for template in templates.values()):
        raise ValueError('试用关卡未配置有效的试用角色')
    supplied = [hero for hero in common.get('hero_list', []) if hero['hero_id']]
    remaining = templates.copy()
    team = []
    for selection in supplied:
        selected_id = selection['hero_id']
        hero = next((hero for hero, template in remaining.items() if selected_id in (hero, template)), None)
        if hero is None:
            raise ValueError('试用关卡必须使用配置的试用角色')
        team.append({**selection, 'hero_id': remaining.pop(hero), 'hero_type': 2})
    if remaining:
        raise ValueError('试用关卡必须使用配置的试用角色')
    common['hero_list'] = team
