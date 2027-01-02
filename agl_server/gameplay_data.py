"""本机资源中的大厅任务与常规作战初始化数据。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import encode_message, read_client_data, lua_value
from .challenge_data import challenge_pushes, core_data, mythic_pushes
from .reserve_data import reserve_data
from .battle_progress import stage_progress, hero_teaching
from .daily_progress import daily_pushes
from .mult_heart_demon import mult_heart_demon_pushes
from .passport_progress import passport_rewards
from .regression import active_regression, regression_tasks


_RECALL_TASK_ACTIVITY = 150041


@lru_cache(maxsize=1)
def client_catalog() -> dict:
    """缓存普通和公会任务, 公会资格随账号筛选, 预览任务另由 28023 和 28024 处理."""
    return read_client_data('''(function()
        local result = {tasks={}, resources={}, equip_groups={}, teach={}, hero_teach={}, equip_suit_ids={}}
        local activities={}
        for _,id in ipairs(__ACTIVITY_IDS__) do activities[id]=true end
        local cfg = require('AssignmentCfg')
        for _, id in ipairs(cfg.all) do
            local c = cfg[id] or require('AssignmentCfg2')[id]
            if c.type == 3 or c.type == 5 or c.type == 6 or c.type == 7 or c.type == 8 or c.type == 9
                or c.type == 11 or c.type == 603 or c.type == 604 or c.type == 605 or c.type == 606
                or c.type == 801 or c.type == 802 or c.type == 803 or c.type == 804 or c.type == 3007
                or c.type == 901 or c.type == 902 or c.type == 903
                or (c.activity_id == 282961 and c.type == 3002 and c.condition == 51301)
                or (activities[c.activity_id] and c.type ~= 401 and c.type ~= 402) then
                result.tasks[#result.tasks+1] = {id=id, type=c.type, phase=c.phase, need=c.need,
                    activity_id=c.activity_id, reward=c.reward, condition=c.condition,
                    additional_parameter=c.additional_parameter}
            end
        end
        cfg = require('BattlePassListCfg')
        for _, id in ipairs(cfg.all) do
            if cfg[id].activity_id == 4410001 then result.passport_id = id end
        end
        cfg = require('BattleDailyStageCfg')
        for _, id in ipairs(cfg.all) do result.resources[#result.resources+1] = id end
        cfg = require('StageGroupCfg')
        for _, id in ipairs(cfg.all) do
            if require('BattleEquipStageCfg')[cfg[id].stage_list[1]] then
                result.equip_groups[#result.equip_groups+1] = id
            end
        end
        cfg = require('BattleBaseTeachStageCfg')
        for _, id in ipairs(cfg.all) do result.teach[#result.teach+1] = id end
        cfg = require('BattleHeroTeachStageCfg')
        for _, id in ipairs(cfg.all) do result.hero_teach[#result.hero_teach+1] = id end
        result.equip_suit_ids = require('EquipSuitCfg').all
        return result
    end)()'''.replace('__ACTIVITY_IDS__', lua_value(
        [cfg['activity_id'] for cfg in build_available_activities() if cfg['state'] == 1] + [_RECALL_TASK_ACTIVITY])))


def passport_data(user: dict) -> dict:
    """初始化本机主题的对策协议，默认已购买付费档并保留未领取奖励。"""
    if not user.get('passport_pay_level'):
        user['passport_pay_level'] = 1
    now = int(time.time())
    return {"battlepass_list_id": client_catalog()["passport_id"], "pay_level": user.get('passport_pay_level', 0), "is_start": 1,
            "next_refresh_timestamp": now + 7 * 86400, "weekly_gain_exp": user.get('passport_weekly_exp', 0),
            "start_timestamp": now - 86400, "end_timestamp": now + 365 * 86400,
            "receive_info": passport_rewards(user)}


def story_phase(user: dict) -> int:
    """从配置确认的存档阶段起检查汇总奖励, 缺少更早的领取历史时不重开旧阶段."""
    catalog = client_catalog()['tasks']
    saved = user.get('tasks', {})
    phases = sorted({cfg['phase'] for cfg in catalog if cfg['type'] == 3})
    floor = user.get('assignment_phase')
    if type(floor) is not int or floor not in phases:
        floor = 0
    for phase in phases:
        if phase < floor:
            continue
        box = next((cfg for cfg in catalog if cfg['type'] == 3 and cfg['phase'] == phase
                    and cfg['condition'] == 500), None)
        if box and not saved.get(str(box['id']), {}).get('complete_flag'):
            return phase
    return phases[-1] if phases else 1


def task_data(user: dict) -> dict:
    """同步春节盖章和年兽进度, 按排期、资格、剧情阶段和有效期筛选任务."""
    from .local_guild import _guild
    in_guild = _guild(user) is not None
    if 'resident_rogue' in user:
        from .resident_tasks import update_rogue_tasks
        update_rogue_tasks(user)
    if 'resident' in user:
        from .resident_tasks import update_resident_tasks
        update_resident_tasks(user)
    if 'resident_board' in user:
        from .resident_tasks import update_board_tasks
        update_board_tasks(user)
    if 'backhome' in user:
        from .backhome_tasks import update_backhome_tasks
        update_backhome_tasks(user)
    from .chapter_maps import update_chapter_tasks
    update_chapter_tasks(user)
    if isinstance(user.get('battle_progress'), dict) and any(
            isinstance(key, str) and key.startswith('81:') for key in user['battle_progress']):
        from .dodge_barrage import update_dodge_barrage_tasks
        update_dodge_barrage_tasks(user)
    if 'mult_heart_demon' in user:
        from .mult_heart_demon import update_demon_tasks
        update_demon_tasks(user)
    now = int(time.time())
    phase = story_phase(user)
    tasks = []
    schedule = build_available_activities()
    activities = {cfg['activity_id'] for cfg in schedule if cfg['state'] == 1}
    if 313611 in activities:
        from .spring_stamp import update_stamp_tasks
        update_stamp_tasks(user, schedule)
    if 222721 in activities:
        from .india_nian import update_india_nian_tasks
        if not update_india_nian_tasks(user, schedule):
            activities.remove(222721)
    saved = user.get("tasks", {})
    if activities.intersection((242841, 240045, 240046)):
        from .sp_hero_challenge import sp_task_activities
        activities.difference_update((242841, 240045, 240046))
        activities.update(sp_task_activities(schedule, now))
    if _RECALL_TASK_ACTIVITY in activities:
        from .activity_recall import recall_tasks_open
        if 152051 not in activities or not recall_tasks_open(user):
            activities.remove(_RECALL_TASK_ACTIVITY)
    for cfg in client_catalog()["tasks"]:
        if cfg['type'] == 11 and not in_guild:
            continue
        if cfg["activity_id"] and cfg["activity_id"] not in activities:
            continue
        if cfg["type"] == 3 and cfg["phase"] != phase:
            continue
        entry = saved.get(str(cfg["id"]), {})
        expires = int(entry.get("expired_timestamp", 0))
        if 0 < expires <= now:
            continue
        tasks.append({"id": cfg["id"], "progress": entry.get("progress", 0),
                      "complete_flag": entry.get("complete_flag", 0), "expired_timestamp": expires})
    regression = active_regression(user, now)
    if regression:
        for cfg in regression_tasks(regression['return_vs_id']):
            entry = saved.get(str(cfg['id']), {})
            tasks.append({'id': cfg['id'], 'progress': entry.get('progress', 0),
                          'complete_flag': entry.get('complete_flag', 0),
                          'expired_timestamp': regression['end_timestamps']})
    return {"send_type": 0, "newbie_phase": user.get("newbie_phase", 1),
            "assignment_phase": phase, "assignment_list": tasks}


def task_points(user: dict) -> dict:
    """补齐日、周和新手活跃度，防止任务奖励控件索引空数据。"""
    saved = user.get("task_points", {})
    return {"pt_list": [{"activity_pt_id": id, "active_point": saved.get(str(id), {}).get("point", 0),
                         "get_id_list": saved.get(str(id), {}).get("claimed", [])} for id in (1, 2, 3)]}


def _equip_number(value) -> int | None:
    """兼容旧档中的整值小数, 只下发协议可表示的无符号整数."""
    if type(value) in (int, float) and 0 <= value < 1 << 32 and value == int(value):
        return int(value)
    return None


def equip_battle_data(user: dict) -> dict:
    """优先恢复已有刻印关卡和套装, 新账号和缺少保底记录的难度从零开始."""
    stored = user.get('equip_battle')
    if not isinstance(stored, dict):
        stored = {}
    groups = client_catalog()['equip_groups']
    group = _equip_number(stored.get('stage_base_id'))
    suits = equip_suit_ids()
    suit = _equip_number(stored.get('equip_suit_id'))
    if suit not in suits:
        suit = _equip_number(user.get('equip_up_suit'))
    refresh = _equip_number(stored.get('next_refresh_time'))
    counts = [0] * 7
    rows = stored.get('insure_list')
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            difficulty = _equip_number(row.get('difficulty'))
            count = _equip_number(row.get('insure_times'))
            if difficulty in range(1, 7) and count is not None:
                counts[difficulty] = count
    return dict(stage_base_id=group if group in groups else groups[0],
                equip_suit_id=suit if suit in suits else suits[0],
                next_refresh_time=refresh if refresh is not None else int(time.time()) + 86400,
                insure_list=[dict(difficulty=i, insure_times=counts[i]) for i in range(1, 7)])


def equip_suit_ids() -> list[int]:
    """读取客户端有效刻印套装 ID，用于校验 GM 存档中的旧值。"""
    return client_catalog()["equip_suit_ids"]


def build_gameplay_pushes(user: dict) -> list[tuple]:
    """在进入大厅前初始化入口与作战页面依赖的数据。"""
    from .activity_pt_scroll import activity_pt_scroll_pushes
    from .historical_pt import historical_pt_pushes
    from .historical_challenges import historical_challenge_pushes
    from .dodge_barrage import dodge_barrage_pushes
    from .artifact_battle import artifact_battle_pushes
    from .swimsuit_battle import swimsuit_battle_pushes
    from .resident_data import resident_pushes
    from .hero_training_progress import training_initial_pushes
    from .backhome_requests import backhome_initial_pushes
    from .admin_cat_explore import explore_data
    from .neural_matrix import neural_data
    from .rogue_team import rogue_pushes
    from .big_month_card import big_month_card_pushes
    from .monthly_card import monthly_card_pushes
    now = int(time.time())
    catalog = client_catalog()
    data = [
        (34031, passport_data(user)),
        (67001, explore_data(user)),
        (89801, neural_data(user)),
        *daily_pushes(user),
        *big_month_card_pushes(user),
        *monthly_card_pushes(user),
        (28001, task_data(user)),
        (28019, task_points(user)),
        (25009, {"daily_battle_list": [{"id": v['id'], "clear_times": v['clear_times']}
                                      for v in stage_progress(user, 2, catalog["resources"], user.get('account_template') != 'normal')]}),
        (43001, equip_battle_data(user)),
        (47001, {"base_stage_list": [{"id": v['id'], "clear_times": v['clear_times']}
                                     for v in stage_progress(user, 12, catalog["teach"])]}),
        (47003, hero_teaching(user)),
        (63005, reserve_data(user)),
        *challenge_pushes(user),
        *rogue_pushes(user),
        *activity_pt_scroll_pushes(user),
        *historical_pt_pushes(user, build_available_activities()),
        *historical_challenge_pushes(user, build_available_activities()),
        *dodge_barrage_pushes(user, build_available_activities()),
        *artifact_battle_pushes(user, build_available_activities()),
        *swimsuit_battle_pushes(user, build_available_activities()),
        *mult_heart_demon_pushes(user),
        *resident_pushes(user),
        *training_initial_pushes(user),
        *backhome_initial_pushes(user),
    ]
    return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]


def battle_progress_pushes(user: dict, stage_type: int) -> list[tuple]:
    """同步航程、锁队、通关历史和春节音游目标, 已发送的擂台与分区页面不重复推送."""
    from .battle_progress import story_progress
    from .equip_exploration import exploration_pushes
    from .hero_oath import assignment_pushes
    from .hero_training_progress import training_battle_pushes
    if stage_type == 81:
        data = training_battle_pushes(user) + assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    if stage_type == 25:
        from .artifact_battle import artifact_battle_pushes
        data = artifact_battle_pushes(user, build_available_activities())
        data += training_battle_pushes(user) + assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    if stage_type in (26, 38):
        from .historical_challenges import historical_challenge_pushes
        data = historical_challenge_pushes(user, build_available_activities(), stage_type)
        data += training_battle_pushes(user) + assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    if stage_type in (30, 49, 50, 51):
        from .historical_pt import historical_pt_pushes
        data = historical_pt_pushes(user, build_available_activities(), stage_type)
        data += training_battle_pushes(user) + assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    if stage_type == 1003:
        from .abyss import abyss_data
        data = [(55001, abyss_data(user)), (63005, reserve_data(user))]
        data += training_battle_pushes(user) + assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    if stage_type == 78:
        from .rogue_team import rogue_pushes
        return [(cmd, encode_message(cmd, values), 0, 0.0)
                for cmd, values in rogue_pushes(user, battle_result=True)]
    if stage_type == 61:
        from .activity_pt_scroll import activity_pt_scroll_pushes
        data = activity_pt_scroll_pushes(user)
        data += training_battle_pushes(user)
        data += assignment_pushes(user)
        return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
    catalog = client_catalog()
    if stage_type in (1, 601):
        from .chapter_maps import chapter_map_pushes
        data = [(24009, story_progress(user))] + [(c, v) for c, v in chapter_map_pushes(user) if c in (24029, 24061)]
    elif stage_type == 18:
        from .demon_challenge import demon_challenge_pushes
        data = demon_challenge_pushes(user, build_available_activities())
    elif stage_type == 22:
        from .slayer import slayer_pushes
        data = slayer_pushes(user, build_available_activities())
    elif stage_type == 23:
        from .first_pass import first_pass_pushes
        data = first_pass_pushes(user, build_available_activities())
    elif stage_type == 56:
        from .sail_game import sail_battle_pushes
        data = sail_battle_pushes(user)
    elif stage_type == 57:
        from .solo_heart_demon import solo_heart_pushes
        data = solo_heart_pushes(user, build_available_activities())
    elif stage_type == 60:
        from .destroy_box import destroy_box_pushes
        data = destroy_box_pushes(user, build_available_activities())
    elif stage_type == 83:
        from .week_boss import week_boss_pushes
        data = week_boss_pushes(user, build_available_activities())
    elif stage_type == 79:
        from .kali import kali_pushes
        data = kali_pushes(user, build_available_activities())
    elif stage_type == 68:
        from .hero_enhance import hero_enhance_pushes
        data = hero_enhance_pushes(user, build_available_activities())
    elif stage_type == 69:
        from .reforge import reforge_pushes
        data = reforge_pushes(user, build_available_activities())
    elif stage_type in (28, 29):
        from .summer_missions import summer_mission_pushes
        data = summer_mission_pushes(user, build_available_activities(), stage_type)
    elif stage_type == 39:
        from .survive_solo import survive_solo_pushes
        data = survive_solo_pushes(user, build_available_activities())
    elif stage_type == 24:
        from .parkour import parkour_pushes
        data = parkour_pushes(user, build_available_activities())
    elif stage_type == 27:
        from .solo_challenge import solo_challenge_pushes
        data = solo_challenge_pushes(user, build_available_activities())
    elif stage_type == 1009:
        from .affix_select import advance_monster_pushes
        data = advance_monster_pushes(user, build_available_activities())
    elif stage_type in (19, 45):
        from .affix_select import affix_select_pushes
        data = affix_select_pushes(user, build_available_activities(), stage_type)
    elif stage_type == 82:
        data = [(75025, {'score': user.get('mult_heart_demon_score', 0)})]
    elif stage_type in (88, 90, 91):
        from .core_challenge import core_challenge_pushes
        data = core_challenge_pushes(user, build_available_activities(), stage_type)
    elif stage_type == 93:
        from .neural_matrix import neural_data, neural_state
        data = [(89801, neural_data(user)), (89811, {'score': neural_state(user)['last_score']})]
    elif stage_type == 53:
        from .challenge_data import seizure_data
        data = [(35011, seizure_data(user))]
    elif stage_type == 67:
        data = [(75009, core_data(user))]
    elif stage_type in (11, 35):
        command = 44009 if stage_type == 11 else 44023
        data = [(cmd, value) for cmd, value in mythic_pushes(user) if cmd == command]
    elif stage_type == 8:
        from .challenge_data import enchantment_data
        data = [(24009, story_progress(user)), (42001, enchantment_data(user))]
    elif stage_type == 2:
        data = [(25009, {'daily_battle_list': [{'id': v['id'], 'clear_times': v['clear_times']}
                 for v in stage_progress(user, 2, catalog['resources'], True)]})]
    elif stage_type == 12:
        data = [(47001, {'base_stage_list': [{'id': v['id'], 'clear_times': v['clear_times']}
                 for v in stage_progress(user, 12, catalog['teach'])]})]
    elif stage_type in (13, 76):
        data = [(47003, hero_teaching(user))]
    elif stage_type in (20, 21):
        from .hero_trial import trial_pushes
        data = [(47003, hero_teaching(user))] if stage_type == 20 else []
        data += trial_pushes(user, build_available_activities(), stage_type)
    elif stage_type in (41, 62, 80):
        data = []
    elif stage_type == 40:
        data = exploration_pushes(user)
    elif stage_type == 65:
        from .push_box import push_box_pushes
        data = [(code, page) for code, page in push_box_pushes(user, build_available_activities()) if code == 11091]
    elif stage_type == 72:
        from .resident_monster import monster_data
        data = [(83401, monster_data(user))]
    elif stage_type == 71:
        from .swimsuit_battle import swimsuit_battle_pushes
        data = swimsuit_battle_pushes(user, build_available_activities())
    elif stage_type in (602, 603, 70, 73, 74, 84, 85, 86, 87, 89, 92, 75):
        from .resident_data import resident_pushes
        commands = {602: {24051}, 603: {89401}, 74: {83125}, 84: set(), 85: set(), 86: {68171}, 87: {89011},
                    89: {68181}, 92: {89421}, 70: set(), 73: set(), 75: set()}[stage_type]
        data = [(c, v) for c, v in resident_pushes(user) if c in commands]
        if stage_type == 74:
            resident = user.setdefault('resident', {})
            state = resident.setdefault('music', {})
            stage_id = resident.get('music_last_stage', 0)
            row = next((r for r in state.get('challenge_info', []) if r['id'] == stage_id), None)
            if row:
                data.append((83125, {'rhythm_stage_info': {'id': row['id'],
                    'star_id_list': [1] if row.get('sign') else [], 'use_seconds': row.get('seconds', 0)}}))
            if stage_id == 62:
                from .resident_world import spring_world_pushes
                data.extend(spring_world_pushes(user, 10114))
        if stage_type in (84, 85):
            from .resident_world import world_data, world_sea_data
            data.append((28803, world_data(user)))
            data.append((86035, world_sea_data(user)))
        if stage_type in (86, 89):
            from .currency_data import build_currency_balances
            from .resident_combat import combat_point_data
            from .resident_points import point_reward_history
            state = user['resident']
            key = 'osiris' if stage_type == 86 else 'ash'
            current = state.get(key+'_current') or next((r for r in state[key]['pass_stages'] if r['stage_id'] == state.get(key+'_last_stage')), None)
            if current:
                data.append((68177 if stage_type == 86 else 68183, {'pass_stage': current}))
            history, _ = point_reward_history(state['point_rewards'])
            activity = 323801 if stage_type == 86 else 3639701
            data.append((60201, combat_point_data(state, activity, build_currency_balances(user), history)))
    else:
        commands = {7: {41001}, 10: {45001}, 100: {45101, 45201}}.get(stage_type, set())
        data = [(cmd, value) for cmd, value in challenge_pushes(user) if cmd in commands]
    data += training_battle_pushes(user)
    # 战斗胜利会增加角色熟练度与出战次数，誓约任务面板需要同步最新进度。
    data += assignment_pushes(user)
    return [(cmd, encode_message(cmd, values), 0, 0.0) for cmd, values in data]
