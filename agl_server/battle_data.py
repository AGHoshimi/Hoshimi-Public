"""单人战斗队伍、会话和结算数据。"""

import random
import time
from copy import deepcopy
from functools import lru_cache
from itertools import count

from .gameplay_protocol import decode_message, read_client_data
from .proto_bridge import get_bridge
from .currency_data import STAMINA_CURRENCY_ID
from .battle_rewards import drop_config, roll_drops, grant_rewards
from .hero_preferences import hero_info_data
from .battle_rewards import equipment_data
from .battle_rewards import spend_items
from .task_progress import update_task_progress
from .battle_heroes import owned_battle_hero, trial_battle_hero
from .battle_progress import progress_catalog
from .loadout_storage import servant_data
from .resident_battle import RESIDENT_STAGE_CONFIGS, complete_resident_battle

_BATTLE_IDS = count(int(time.time()))

_DYNAMIC_ATTRIBUTE_HERO = 1085
_NORMAL_ATTACK_ATTRIBUTES = frozenset((0, 2, 4, 6, 8, 10, 12, 14))


@lru_cache(maxsize=256)
def _hero_attack_attribute(hero_id: int) -> int:
    """读取角色基础攻击属性，动态属性由战斗队伍另行解析。"""
    if hero_id <= 0:
        return -1
    value = read_client_data(
        f"(function() local h=require('HeroCfg')[{int(hero_id)}]; local a=h and h.ATK_attribute; "
        "return type(a)=='table' and tonumber(a[1]) or -1 end)()"
    )
    return int(value)


def _resolve_battle_hero_id(selected_id: int, hero_type: int) -> int:
    """把试用模板编号解析为 HeroCfg 中的实际角色编号。"""
    if hero_type != 2:
        return int(selected_id)
    value = read_client_data(
        f"((require('HeroStandardSystemCfg')[{int(selected_id)}] or {{}}).hero_id or 0)"
    )
    return int(value)


def _apply_dynamic_main_damage_type(team: list[dict], hero_ids: list[int]) -> None:
    """按两名队友的属性等概率选择诗寇蒂的主伤害属性。"""
    if len(hero_ids) != 3 or hero_ids.count(_DYNAMIC_ATTRIBUTE_HERO) != 1:
        return
    teammate_attributes = [
        _hero_attack_attribute(hero_id)
        for hero_id in hero_ids
        if hero_id != _DYNAMIC_ATTRIBUTE_HERO
    ]
    if len(teammate_attributes) != 2 or any(
            attribute not in _NORMAL_ATTACK_ATTRIBUTES for attribute in teammate_attributes):
        return
    dynamic_attribute = random.choice(teammate_attributes)
    for member, hero_id in zip(team, hero_ids):
        if hero_id == _DYNAMIC_ATTRIBUTE_HERO:
            member['main_damage_type'] = dynamic_attribute


STAGE_CONFIGS = {
    **RESIDENT_STAGE_CONFIGS,
    1: 'BattleChapterStageCfg', 601: 'BattleActivityStoryStageCfg', 2: 'BattleDailyStageCfg',
    7: 'BattleTowerStageCfg', 8: 'BattleEnchantmentStageCfg', 9: 'BattleEquipStageCfg',
    10: 'BattleBossStageCfg', 100: 'BattleBossStageCfg', 11: 'BattleMythicStageCfg',
    12: 'BattleBaseTeachStageCfg', 13: 'BattleHeroTeachStageCfg',
    20: 'BattleHeroTrialStageCfg', 76: 'BattleResidentHeroTrialStageCfg', 60: 'BattleDestroyBoxGameCfg',
    21: 'BattleSkinTrialStageCfg', 23: 'BattleShotStageCfg',
    35: 'BattleMythicFinalCfg', 53: 'BattleEquipSeizureStageCfg',
    18: 'BattleHeartDemonStageCfg', 19: 'BattleRaceTrialStageCfg', 45: 'BattleActivityAffixSelectCfg',
    22: 'BattleSlayerStageCfg', 24: 'BattleParkourStageCfg',
    79: 'BattleCoreKaliCfg',
    80: 'BattleAreaBattleCfg',
    62: 'BattleAttributeArenaCfg',
    63: 'BattlePushSnowBallSingleStageCfg',
    64: 'BattleIndiaNianCfg',
    66: 'BattleVerthandiExclusiveCfg',
    27: 'BattleSoloChallengeStageCfg',
    32: 'BattleClubBossPreposeCfg', 33: 'BattleClubBossCfg',
    37: 'BattleClubActivityCfg', 46: 'BattleClubActivitySPCfg',
    34: 'BattleActivityRaceStageCfg',
    58: 'BattleKagutsuchiStageCfg',
    59: 'BattleNewWarChessStageCfg',
    83: 'BattleGodEaterDailyMonsterCfg',
    28: 'BattleLeviathanGamesCfg', 29: 'BattleCrosswaveCfg',
    39: 'BattleSoloSlayerCfg',
    41: 'BattleSequentialBattleStageCfg',
    43: 'BattleTowerGameCfg', 44: 'BattleActivityWorldBossCfg',
    40: 'BattleEquipBreakThroughMaterialStageCfg', 1003: 'BattleAbyssCfg',
    1006: 'BattleAdvanceTestStageCfg', 52: 'BattlePolyhedronStageCfg',
    78: 'BattleRogueTeamStageCfg', 56: 'BattleSailGameStageCfg', 57: 'BattleSoloHeartDemonCfg',
    1002: 'BattleDamageTestCfg', 67: 'BattleCoreVerificationCfg',
    68: 'BattleHeroEnhanceCfg',
    14: 'BattleMatrixStageCfg',
    31: 'BattleActivityMatrixCfg',
    36: 'BattleStrategyMatrixCfg',
    15: 'BattleChessStageCfg',
    1009: 'BattleActivityAdvanceMonsterTestCfg',
    82: 'BattleMultiHeartDemonCfg',
    88: 'BattleCoreVerificationClCfg',
    90: 'BattleCoreVerificationCl2Cfg',
    91: 'BattleCoreVerificationCl3Cfg',
    93: 'BattleCoreVerificationCl4Cfg',
    61: 'BattleActivityRouletteCfg',
    65: 'BattleActivityCelebrationCfg',
    69: 'BattleActivityReforgeCfg',
    30: 'BattleActivityPtStageCfg',
    49: 'BattleActivityPtStageV2NormalCfg',
    50: 'BattleActivityPtStageV2ChallengeCfg',
    51: 'BattleActivityPtStageV2HardCfg',
    26: 'BattleLimitedCalculationStageCfg',
    38: 'BattleQuickTrainingCfg',
    81: 'BattleDodgeBarrageCfg',
    25: 'BattleArtifactCfg',
    71: 'BattleSwimsuitCfg',
    77: 'BattleActivityWaterGunnerCfg',
}


def battle_cost(config: dict) -> dict:
    """把关卡整数成本或物品列表成本统一为物品 ID 与数量。"""
    cost = config.get('cost', 0) or 0
    if isinstance(cost, int):
        return {'id': 4, 'num': cost}
    if isinstance(cost, (list, tuple)) and len(cost) >= 2:
        return {'id': int(cost[0]), 'num': int(cost[1])}
    raise ValueError('关卡成本配置无效')


def chapter_stage_cleared(user: dict, stage_id: int) -> bool:
    """判断主线剧情关卡是否已有真实通关记录。"""
    return int(user.get('battle_progress', {}).get(f'1:{stage_id}', {}).get('clear_times', 0)) > 0


def battle_cost_for(user: dict, stage_type: int, stage_id: int, config: dict) -> dict:
    """按玩法计算本次消耗；主线剧情关卡首通前消耗配置体力，通关后为 0。"""
    cost = battle_cost(config)
    if stage_type == 1 and (user.get('account_template') != 'normal' or chapter_stage_cleared(user, stage_id)):
        return {'id': cost['id'], 'num': 0}
    return cost


def battle_exp_reward(config: dict, cost: dict, times: int) -> int:
    """管理员经验优先取关卡配置 user_exp，缺失时按本次实际消耗的体力等量折算；未付费进入不给经验。"""
    if cost['num'] <= 0:
        return 0
    configured = int(config.get('user_exp') or 0)
    if configured > 0:
        return configured * times
    return cost['num'] * times if cost['id'] == STAMINA_CURRENCY_ID else 0


@lru_cache(maxsize=512)
def stage_config(stage_type: int, stage_id: int) -> dict:
    """按实际玩法校验关卡配置，拒绝不存在的关卡。"""
    name = STAGE_CONFIGS.get(stage_type)
    if name is None:
        return {}
    if stage_type == 25:
        from .artifact_battle import artifact_battle_stage_id
        stage_id = artifact_battle_stage_id(stage_id)
    if stage_type == 26:
        from .historical_challenges import historical_challenge_stage_id
        stage_id = historical_challenge_stage_id(stage_id)
    if stage_type in (30, 49, 50, 51):
        from .historical_pt import historical_pt_stage_id
        stage_id = historical_pt_stage_id(stage_type, stage_id)
    if stage_type in (602, 87, 84, 70):
        from .resident_battle import resident_stage_id
        stage_id = resident_stage_id(stage_type, stage_id)
    if stage_type == 11:
        from .challenge_data import challenge_catalog, mythic_partition_stage
        catalog = challenge_catalog()
        for difficulty in catalog['mythic']:
            partitions = [difficulty['main_partition']] + difficulty['sub_partition_list']
            if stage_id in partitions:
                actual = mythic_partition_stage(stage_id)
                return read_client_data(f"require('{name}')[{actual}]")
        return {}
    if stage_type in (67, 1006):
        info = 'CoreVerificationInfoCfg' if stage_type == 67 else 'AdvanceTestCfg'
        return read_client_data(f"(function() local c=require('{info}')[{int(stage_id)}]; "
                                f"return c and require('{name}')[c.stage_id] or {{}} end)()")
    return read_client_data(f"require('{name}')[{int(stage_id)}] or {{}}")


def start_battle(user: dict, request: dict, max_times: int = 5) -> tuple[dict, dict]:
    """校验关卡和队伍, 核销年兽卦印, 固定黑区阵容、增幅配装、玩法阶段及活动期次."""
    common = deepcopy(request['common_info'])
    if common['type'] in (11, 35):
        from .mythic_advance import prepare_mythic_battle
        mythic = prepare_mythic_battle(user, common)
    if common['type'] == 100:
        from .dream_advance import prepare_battle
        dream = prepare_battle(user, common)
    if common['type'] == 53:
        from .equip_seizure import prepare_battle
        seizure = prepare_battle(user, common)
    if common['type'] == 1003:
        from .abyss import prepare_abyss_battle
        abyss = prepare_abyss_battle(user, common)
    if common['type'] == 8:
        from .challenge_data import validate_enchant_stage
        validate_enchant_stage(user, common['dest'])
    if common['type'] == 35:
        from .challenge_data import challenge_catalog, mythic_final_teams
        difficulty = user.get('mythic_final_difficulty', 1)
        final = next((c for c in challenge_catalog()['final'] if c['id'] == difficulty), None)
        teams = mythic_final_teams(final, mythic['cycle']) if final else []
        index = common['dest']
        # 1-19 级为单队直达选人，客户端可能下发 0、难度号或关卡号而不是队伍 1。
        if len(teams) == 1 and index in (0, difficulty, teams[0][0]):
            index = 1
        if final is None or not 1 <= index <= len(teams):
            raise ValueError('终末黑区队伍序号无效')
        stages = teams[index-1]
        cleared = user.get('mythic_final_runs', {}).get(str(difficulty), {}).get(str(index), {}).get('stages', [])
        stage_id = next((s for s in stages if s not in cleared), None)
        if stage_id is None:
            raise ValueError('该队伍路线已通关，请重置后重试')
        cfg = stage_config(35, stage_id)
    else:
        actual_dest = common['dest']
        if common['type'] in (32, 33, 37, 46):
            from .guild_battle import prepare_guild_battle
            guild_context = prepare_guild_battle(user, common)
            actual_dest = guild_context['stage']
        if common['type'] == 56:
            from .sail_game import sail_battle
            actual_dest, sail_serial = sail_battle(user, common)
        if common['type'] == 57:
            from .solo_heart_demon import check_solo_heart_battle
            check_solo_heart_battle(user, common, actual_dest)
            common['activity_id'] = user['solo_heart_demon']['open_edition']
        if common['type'] == 18:
            from .demon_challenge import prepare_demon_challenge
            actual_dest = prepare_demon_challenge(user, common)
        if common['type'] == 22:
            from .slayer import prepare_slayer_battle
            actual_dest = prepare_slayer_battle(user, common)
        if common['type'] == 23:
            from .first_pass import prepare_first_pass_battle
            actual_dest = prepare_first_pass_battle(user, common)['stage']
        if common['type'] == 69:
            from .reforge import prepare_reforge_battle
            actual_dest = prepare_reforge_battle(user, common)['stage']
        if common['type'] == 34:
            from .activity_race import prepare_activity_race
            actual_dest = prepare_activity_race(user, common)
        if common['type'] == 60:
            from .destroy_box import prepare_destroy_box_battle
            actual_dest = prepare_destroy_box_battle(user, common)['stage_id']
        if common['type'] in (28, 29):
            from .summer_missions import prepare_summer_mission
            actual_dest = prepare_summer_mission(user, common)
        if common['type'] == 39:
            from .survive_solo import prepare_survive_solo
            actual_dest = prepare_survive_solo(user, common)
        if common['type'] == 24:
            from .parkour import prepare_parkour_battle
            actual_dest = prepare_parkour_battle(user, common)
        if common['type'] == 41:
            from .sequential_battle import prepare_sequential_battle
            sequential_revision = prepare_sequential_battle(user, common)
        if common['type'] == 43:
            from .tower_game import prepare_tower_game_battle
            tower_game = prepare_tower_game_battle(user, common)
            actual_dest = tower_game['stage']
        if common['type'] == 44:
            from .world_boss import prepare_world_boss_battle
            world_boss, _ = prepare_world_boss_battle(user, common)
            actual_dest = world_boss['stage']
        if common['type'] == 27:
            from .solo_challenge import prepare_solo_challenge
            solo = prepare_solo_challenge(user, common)
            actual_dest = solo['member']['stage_id']
        if common['type'] in (19, 45, 1009):
            from .affix_select import prepare_affix_select_battle
            affix_select = prepare_affix_select_battle(user, common)
            actual_dest = affix_select['stage_id']
        if common['type'] in (20, 21):
            from .hero_trial import activity_trial
            actual_dest = activity_trial(common['type'], common['dest'], common.get('activity_id', 0))['stage']
        if common['type'] == 65:
            from .push_box import prepare_push_box_battle
            actual_dest, push_box_revision = prepare_push_box_battle(user, common)
        if common['type'] == 78:
            from .rogue_team import prepare_rogue_battle
            actual_dest = prepare_rogue_battle(user, common)
        if common['type'] == 79:
            from .kali import check_kali_battle
            check_kali_battle(user, common, actual_dest)
        if common['type'] == 80:
            from .area_battle import prepare_area_battle
            area_revision = prepare_area_battle(user, common)
        if common['type'] == 62:
            from .attribute_arena import prepare_attribute_arena
            actual_dest, arena_round, arena_revision = prepare_attribute_arena(user, common)
        if common['type'] == 63:
            from .push_snowball import prepare_snowball_battle
            snowball = prepare_snowball_battle(user, common)
        if common['type'] == 64:
            from .india_nian import prepare_india_nian_battle
            actual_dest, india_nian_period = prepare_india_nian_battle(user, common)
        if common['type'] == 66:
            from .sp_hero_challenge import prepare_sp_challenge_battle
            sp_day, sp_slot = prepare_sp_challenge_battle(user, common)
        if common['type'] == 74 and actual_dest == 0:
            from .resident_board_data import board_run, board_entity
            from .resident_catalog import resident_config
            chance = board_entity(board_run(user))['chance']
            if not chance['chance_id'] or not chance['is_unlock']:
                raise ValueError('节奏棋盘机会尚未开启')
            c = resident_config('ChessBoardChanceCfg', chance['chance_id'])
            if c['type'] != 8:
                raise ValueError('当前机会不是节奏玩法')
            actual_dest = c['params'][0]
        if common['type'] == 81:
            from .dodge_barrage import prepare_dodge_barrage
            prepare_dodge_barrage(user, common)
        if common['type'] == 25:
            from .artifact_battle import prepare_artifact_battle
            prepare_artifact_battle(user, common)
        if common['type'] == 71:
            from .swimsuit_battle import prepare_swimsuit_battle
            prepare_swimsuit_battle(user, common)
        if common['type'] == 77:
            from .summer_water import prepare_summer_water_battle
            summer_water = prepare_summer_water_battle(user, common)
        if common['type'] in (26, 38):
            from .historical_challenges import prepare_historical_challenge
            challenge_entry = prepare_historical_challenge(user, common)
            if common['type'] == 38:
                actual_dest = challenge_entry['stage']
        if common['type'] == 61:
            from .activity_pt_scroll import validate_activity_pt_scroll_stage
            activity_stage = validate_activity_pt_scroll_stage(user, common)
            cfg = deepcopy(stage_config(common['type'], actual_dest))
            cfg['cost'] = deepcopy(activity_stage['cost'])
        else:
            cfg = stage_config(common['type'], actual_dest)
    if not cfg:
        raise ValueError('关卡不存在或尚未实现对应玩法')
    if common['type'] in (30, 49, 50, 51):
        from .historical_pt import historical_pt_config
        cfg = historical_pt_config(user, common, cfg)
    if common['type'] == 59:
        from .new_warchess import prepare_new_chess_battle
        prepare_new_chess_battle(user, common)
    if common['type'] == 58:
        from .kagutsuchi import prepare_kagutsuchi_battle
        cfg = {**cfg, **prepare_kagutsuchi_battle(user, common)}
    if common['type'] == 83:
        from .week_boss import check_week_boss
        check_week_boss(user, common, cfg['id'])
    if common['type'] == 68:
        from .hero_enhance import check_hero_enhance_battle
        check_hero_enhance_battle(user, common, cfg['id'])
    times = common.get('battle_times') or 1
    if not 1 <= times <= max_times:
        raise ValueError('战斗倍率无效')
    cost = battle_cost_for(user, common['type'], common['dest'], cfg)
    amount = cost['num'] * times
    if amount:
        from .currency_data import build_currency_balances
        balances = build_currency_balances(user)
        available = balances.get(cost['id'], user.get('materials', {}).get(str(cost['id']), 0))
        if available < amount:
            raise ValueError('体力或轮盘票不足')
    if common['type'] == 40:
        from .equip_exploration import available_node
        available_node(user, common.get('index', 0))
        choices = user['equip_exploration']['map']['choice_stage_list']
        if not any(n['id'] == common['index'] and n['stage'] == common['dest'] for n in choices):
            raise ValueError('神域解析关卡不属于当前节点')
    if common['type'] == 52:
        from .polyhedron_heroes import prepare_battle
        polyhedron_team = prepare_battle(user, common)
    if common['type'] == 82:
        from .mult_heart_demon import validate_demon_battle
        validate_demon_battle(user, common)
    if common['type'] in (88, 90, 91):
        from .core_challenge import prepare_core_challenge
        core_challenge = prepare_core_challenge(user, common)
    if common['type'] == 93:
        from .neural_matrix import prepare_neural_battle
        neural = prepare_neural_battle(user, request)
    if common['type'] == 72:
        from .resident_monster import validate_monster_battle
        validate_monster_battle(user, common, cfg['id'])
    if common['type'] == 87:
        from .resident_pub import validate_pub_stage
        validate_pub_stage(user, cfg['id'])
    if common['type'] in (86, 89):
        from .resident_combat import validate_combat_stage
        validate_combat_stage(user, common, cfg['id'])
    if common['type'] == 92:
        from .resident_hodur_battle import prepare_hodur_battle
        hodur = prepare_hodur_battle(user, request, cfg['id'])
    if common['type'] == 603:
        from .resident_pinball import validate_pinball_battle
        validate_pinball_battle(user, common, cfg['id'])
    if common['type'] == 84:
        from .resident_sea import validate_sea_battle
        validate_sea_battle(user, common, cfg['id'])
    if common['type'] == 602:
        from .resident_skuld import validate_skuld_stage
        validate_skuld_stage(user, cfg['id'])
        if cfg.get('tag') == 2:
            raise ValueError('溯梦剧情必须使用剧情观看协议')
    if common['type'] == 1:
        from .chapter_maps import validate_chapter_stage
        validate_chapter_stage(user, common['dest'])
    if common['type'] in (20, 21, 24, 76):
        from .hero_trial import prepare_hero_trial_battle
        prepare_hero_trial_battle(common, cfg)
    bridge = get_bridge()
    heroes = hero_info_data(user)['hero_info_list']
    equipment = equipment_data(user)['equip_list']
    by_id = {h['hero_base_info']['id']: h for h in heroes}
    servants = servant_data(user)['servant_list']
    team = polyhedron_team if common['type'] == 52 else []
    for selection in ([] if common['type'] == 52 else common['hero_list']):
        hero_id = selection['hero_id']
        if not hero_id:
            continue
        hero_type = selection['hero_type']
        if hero_type == 2:
            member = trial_battle_hero(hero_id)
            if not member:
                raise ValueError('试用角色不存在')
        elif hero_type == 3 and common['type'] in (32, 33):
            from .user_storage import get_user_manager
            provider = get_user_manager().read_social_user(guild_context['assist']['uid'])
            if not provider:
                raise ValueError('助战成员不存在')
            source = next((row for row in hero_info_data(provider)['hero_info_list']
                           if row['hero_base_info']['id'] == hero_id), None)
            if not source:
                raise ValueError('助战角色资料缺失')
            member = owned_battle_hero(source, equipment_data(provider)['equip_list'], servant_data(provider)['servant_list'])
            member['hero_type'] = 3
        elif hero_type == 1 and hero_id in by_id:
            member = owned_battle_hero(by_id[hero_id], equipment, servants)
        elif common['type'] in (70, 72, 73, 74, 75) and hero_type == 1 and hero_id in {
                h[1] for h in cfg.get('hero_list', []) if h[0]}:
            member = trial_battle_hero(hero_id)
            if not member:
                raise ValueError('玩法试用模板不存在')
        else:
            raise ValueError('角色未拥有')
        team.append(member)
    if not team:
        raise ValueError('战斗队伍为空')
    if common['type'] == 67:
        from .challenge_data import check_core_team
        check_core_team(user, common, victory=False)
    if common['type'] == 1006:
        from .advance_trial import prepare_advance_trial
        advance_trial = prepare_advance_trial(user, common, cfg['id'], team)
    if len(team) == 3:
        hero_ids = [_resolve_battle_hero_id(member['hero_base_info']['id'], member['hero_type'])
                    for member in team]
        _apply_dynamic_main_damage_type(team, hero_ids)
    now = int(time.time())
    battle_id = max(next(_BATTLE_IDS), user.get('last_battle_id', 0)+1)
    user['last_battle_id'] = battle_id
    battle = {'id': battle_id, 'started': now, 'common': common, 'config': cfg,
              'reported': None, 'settlement': None, 'max_times': max_times}
    if common['type'] in (32, 33, 37, 46):
        battle['guild_battle'] = guild_context
    if common['type'] == 69:
        battle['reforge_revision'] = user['reforge'].get('revision', 0)
    if common['type'] == 14:
        from .legacy_matrix import bind_legacy_matrix_battle
        bind_legacy_matrix_battle(user, battle)
    if common['type'] in (31, 36):
        from .matrix_adventure import bind_adventure_battle
        bind_adventure_battle(user, battle)
    if common['type'] == 15:
        from .legacy_warchess import bind_chess_battle
        bind_chess_battle(user, battle)
    if common['type'] == 59:
        from .new_warchess import bind_new_chess_battle
        bind_new_chess_battle(user, battle)
    if common['type'] == 56:
        battle['sail_serial'] = sail_serial
    if common['type'] in (19, 45, 1009):
        battle['affix_select'] = affix_select
    if common['type'] == 1006:
        battle['advance_trial'] = advance_trial
    if common['type'] == 41:
        battle['sequential_revision'] = sequential_revision
    if common['type'] == 43:
        battle['tower_game'] = tower_game
    if common['type'] == 44:
        battle['world_boss'] = world_boss
    if common['type'] == 64:
        battle['india_nian_period'] = india_nian_period
    if common['type'] == 27:
        battle['solo_challenge'] = solo
    if common['type'] in (11, 35):
        battle['mythic'] = mythic
    if common['type'] == 100:
        battle['dream'] = dream
    if common['type'] == 53:
        battle['seizure'] = seizure
    if common['type'] == 52:
        from .polyhedron_game import battle_context, polyhedron_data
        battle['polyhedron'] = battle_context(user, polyhedron_data(user))
    if common['type'] == 1003:
        battle['abyss'] = abyss
    if common['type'] == 78:
        battle['rogue_serial'] = user['rogue_team']['run']['serial']
    if common['type'] == 92:
        battle['hodur'] = hodur
    if common['type'] in (88, 90, 91):
        battle['core_challenge'] = core_challenge
    if common['type'] == 93:
        battle['neural'] = neural
    if common['type'] == 35:
        from .mythic_advance import mythic_final_formation
        mythic['formation'] = mythic_final_formation(team)
        battle['final_difficulty'] = difficulty
        battle['final_team_index'] = index
        battle['final_reset'] = user.get('mythic_final_resets', {}).get(str(difficulty), 0)
    if common['type'] == 82:
        run = validate_demon_battle(user, common)
        battle['demon_serial'] = run['serial']
        run['battle_id'] = battle_id
        run['pending'] = None
    if common['type'] == 65:
        battle['push_box_revision'] = push_box_revision
    if common['type'] == 80:
        battle['area_revision'] = area_revision
    if common['type'] == 62:
        battle.update(arena_round=arena_round, arena_revision=arena_revision)
    if common['type'] == 63:
        battle['push_snowball'] = snowball
    if common['type'] == 66:
        battle.update(sp_day=sp_day, sp_slot=sp_slot)
    if common['type'] == 77:
        battle['summer_water'] = summer_water
    player = {'player_id': user['uid'], 'player_battle_info': {
        'channel': 1, 'server': 1, 'hero_list': team, 'nick': user.get('nick', 'Developer'),
        'level': user.get('level', 80), 'icon': user.get('icon', 1084), 'frame': user.get('icon_frame', 2001)},
        'player_room_info': {'is_master': 1, 'is_ready': 1}}
    return battle, {'player_info': player}


def start_story(request: dict, user: dict | None = None) -> dict:
    """无活动编号时优先匹配主线，再按章节识别常驻支线，始终校验剧情标记。"""
    kind = 601 if request.get('activity_id') else 1
    cfg = stage_config(kind, request['stage_id'])
    if not cfg and kind == 1 and request['stage_id'] in progress_catalog()['standalone_subplots']:
        kind = 601
        cfg = stage_config(kind, request['stage_id'])
    if not cfg:
        for candidate in RESIDENT_STAGE_CONFIGS:
            cfg = stage_config(candidate, request['stage_id'])
            if cfg:
                kind = candidate
                break
    if not cfg or cfg.get('tag') != 2:
        raise ValueError('请求的关卡不是剧情节点')
    if user is not None and kind == 1:
        from .chapter_maps import validate_chapter_stage
        from .skuld_travel import validate_travel_story
        validate_chapter_stage(user, request['stage_id'])
        validate_travel_story(user, request['stage_id'])
    if user is not None and kind == 87:
        from .resident_pub import validate_pub_stage
        validate_pub_stage(user, cfg['id'])
    if user is not None and kind == 602:
        from .resident_skuld import validate_skuld_stage
        validate_skuld_stage(user, cfg['id'])
    return {'id': next(_BATTLE_IDS), 'started': int(time.time()),
            'common': {'type': kind, 'dest': request['stage_id'], 'activity_id': request.get('activity_id', 0),
                       'hero_list': [], 'battle_times': 1}, 'config': cfg,
            'reported': {'result': 1, 'info': {}}, 'settlement': None}


def settle_battle(user: dict, battle: dict, battle_id: int, before: list | None = None) -> dict:
    """校验期次和日程, 归档本轮黑区各队成绩, 先推玩法进度, 首通和掉落只结算一次."""
    if not battle or battle['id'] != battle_id:
        raise ValueError('战斗 ID 不匹配')
    if battle.get('period_expired'):
        raise ValueError('玩法周期已刷新，请重新进入战斗')
    if battle['common']['type'] == 59:
        from .new_warchess import validate_new_chess_battle
        validate_new_chess_battle(user, battle)
    if battle['common']['type'] == 18:
        from .demon_challenge import validate_demon_challenge
        validate_demon_challenge(user, battle)
    if battle['common']['type'] == 22:
        from .slayer import validate_slayer_battle
        validate_slayer_battle(user, battle)
    if battle['common']['type'] == 23:
        from .first_pass import validate_first_pass_battle
        validate_first_pass_battle(user, battle)
    if battle['common']['type'] == 69:
        from .reforge import validate_reforge_battle
        validate_reforge_battle(user, battle)
    if battle['common']['type'] == 57:
        from .solo_heart_demon import check_solo_heart_battle
        from .server_clock import business_day
        if max(0, business_day(int(time.time())) - 4) // 14 != max(0, business_day(battle.get('started', 0)) - 4) // 14:
            raise ValueError('单人心象梦魇周期已刷新')
        solo_difficulty = check_solo_heart_battle(user, battle['common'], battle['config']['id'])
    if battle['common']['type'] == 79:
        from .kali import check_kali_battle
        check_kali_battle(user, battle['common'], battle['config']['id'])
    if battle['common']['type'] == 34:
        from .activity_race import prepare_activity_race
        if prepare_activity_race(user, battle['common']) != battle['config']['id']:
            raise ValueError('回廊战斗关卡不匹配')
    if battle['common']['type'] == 58:
        from .kagutsuchi import validate_kagutsuchi_battle
        validate_kagutsuchi_battle(user, battle)
    if battle['common']['type'] == 83:
        from .week_boss import check_week_boss, settle_week_boss
        challenge = check_week_boss(user, battle['common'], battle['config']['id'],
                                    battle['settlement'] is not None, battle['started'])
    if battle['common']['type'] == 60:
        from .destroy_box import validate_destroy_box_battle
        validate_destroy_box_battle(user, battle)
    if battle['common']['type'] == 68:
        from .hero_enhance import check_hero_enhance_battle
        check_hero_enhance_battle(user, battle['common'], battle['config']['id'])
    if battle['common']['type'] in (28, 29):
        from .summer_missions import validate_summer_mission
        validate_summer_mission(user, battle)
    if battle['common']['type'] == 39:
        from .survive_solo import validate_survive_solo
        validate_survive_solo(user, battle)
    if battle['common']['type'] == 24:
        from .parkour import validate_parkour_battle
        validate_parkour_battle(user, battle)
    if battle['common']['type'] == 41:
        from .sequential_battle import validate_sequential_battle
        validate_sequential_battle(user, battle)
    if battle['common']['type'] == 27:
        from .solo_challenge import validate_solo_challenge
        validate_solo_challenge(user, battle)
    if battle['common']['type'] in (19, 45, 1009):
        from .affix_select import validate_affix_select_battle
        validate_affix_select_battle(user, battle)
    if battle['common']['type'] == 1006:
        from .advance_trial import validate_advance_trial
        advance_context = validate_advance_trial(battle)
    if battle['common']['type'] in (11, 35):
        from .mythic_advance import validate_mythic_battle
        validate_mythic_battle(user, battle)
    if battle['common']['type'] == 100:
        from .dream_advance import validate_battle
        validate_battle(user, battle)
    if battle['common']['type'] == 53:
        from .equip_seizure import validate_battle
        validate_battle(user, battle)
    if battle['common']['type'] == 52:
        from .polyhedron_game import validate_battle
        validate_battle(user, battle)
    if battle['common']['type'] == 1003:
        from .abyss import validate_abyss_settlement
        validate_abyss_settlement(user, battle)
    if battle['common']['type'] == 78:
        from .rogue_team import validate_rogue_battle
        validate_rogue_battle(user, battle)
    if battle['common']['type'] in (88, 90, 91):
        from .core_challenge import validate_core_challenge
        challenge_context = validate_core_challenge(user, battle)
    if battle['common']['type'] == 93:
        from .neural_matrix import validate_neural_settlement
        validate_neural_settlement(user, battle)
    if battle['common']['type'] == 35:
        difficulty = str(battle['final_difficulty'])
        if battle.get('final_reset', 0) != user.get('mythic_final_resets', {}).get(difficulty, 0):
            raise ValueError('终末黑区队伍已重置，请重新开战')
    if battle['common']['type'] in (30, 49, 50, 51):
        from .historical_pt import validate_historical_pt
        validate_historical_pt(user, battle)
    if battle['common']['type'] in (26, 38):
        from .historical_challenges import validate_historical_challenge
        validate_historical_challenge(user, battle)
    if battle['common']['type'] == 81:
        from .dodge_barrage import validate_dodge_barrage
        validate_dodge_barrage(user, battle)
    if battle['common']['type'] == 25:
        from .artifact_battle import validate_artifact_battle
        validate_artifact_battle(user, battle)
    if battle['common']['type'] == 71:
        from .swimsuit_battle import validate_swimsuit_battle
        validate_swimsuit_battle(user, battle)
    if battle['common']['type'] == 77:
        from .summer_water import validate_summer_water_battle
        validate_summer_water_battle(user, battle)
    if battle['settlement'] is not None:
        if battle['common']['type'] == 51 and battle['settlement'].get('battle_result', {}).get('result') == 1:
            from .historical_pt import historical_pt_replay_hard_score
            score = historical_pt_replay_hard_score(user, battle)
            if before is not None:
                before.append((64111, {'score': score}))
        if battle['common']['type'] == 81 and before is not None:
            from .dodge_barrage import dodge_barrage_pushes
            from .activity_data import build_available_activities
            before.extend(dodge_barrage_pushes(user, build_available_activities(), battle))
        if battle['common']['type'] == 62:
            from .attribute_arena import settle_attribute_arena
            settle_attribute_arena(user, battle, False, {})
        if battle['common']['type'] == 80:
            from .area_battle import settle_area_battle
            settle_area_battle(user, battle, False, {})
        return battle['settlement']
    report = battle['reported']
    if (report is None and battle['common']['type'] == 52
            and battle['polyhedron']['stage_id'] == 3035199
            and battle['polyhedron']['event_id'] in (9001, 9002)):
        # 1-1 的 3035199 是没有敌人的整备房间，54032 可能不带战斗战果。
        report = {'result': 1, 'info': {}}
        battle['reported'] = report
    if report is None:
        raise ValueError('尚未收到战斗结果')
    if battle['common']['type'] == 52:
        from .polyhedron_game import _validate_polyhedron_report
        _validate_polyhedron_report(report)
    result = min(report['result'], 3)
    info = report['info']
    common = battle['common']
    if common['type'] == 83:
        result = settle_week_boss(user, challenge, result, info)
    if common['type'] in (88, 90, 91):
        from .core_challenge import finish_core_challenge
        finish_core_challenge(user, battle, challenge_context)
    if common['type'] == 93:
        from .neural_matrix import settle_neural_battle
        result = settle_neural_battle(user, battle)
    win = result == 1
    area_first = False
    if common['type'] == 43:
        from .tower_game import settle_tower_game_battle
        pushes = settle_tower_game_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 44:
        from .world_boss import settle_world_boss_battle
        pushes = settle_world_boss_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 1006 and win:
        from .advance_trial import finish_advance_trial
        page = finish_advance_trial(user, advance_context, info)
        if before is not None:
            before.append(page)
    if common['type'] == 63:
        from .push_snowball import settle_snowball_battle
        pushes = settle_snowball_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 64:
        from .india_nian import settle_india_nian_battle
        pushes = settle_india_nian_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 66:
        from .sp_hero_challenge import settle_sp_challenge_battle
        sp_rewards, pushes = settle_sp_challenge_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 62:
        from .attribute_arena import settle_attribute_arena
        pushes = settle_attribute_arena(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 80:
        from .area_battle import settle_area_battle
        area_first, pushes = settle_area_battle(user, battle, win, info)
        if before is not None:
            before.extend(pushes)
    guild_rewards = []
    if common['type'] in (32, 33, 37, 46):
        from .guild_battle import settle_guild_battle
        guild_rewards, pushes = settle_guild_battle(user, battle, result)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 14:
        from .legacy_matrix import settle_legacy_matrix_battle
        pushes = settle_legacy_matrix_battle(user, battle, result, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] in (31, 36):
        from .matrix_adventure import settle_adventure_battle
        pushes = settle_adventure_battle(user, battle, result, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 15 and 'chess_chapter' in battle:
        from .legacy_warchess import settle_chess_battle
        settle_chess_battle(user, battle, result, info)
    if common['type'] == 59:
        from .new_warchess import settle_new_chess_battle
        pushes = settle_new_chess_battle(user, battle, result, info)
        if before is not None:
            before.extend(pushes)
    if common['type'] == 67 and win:
        from .challenge_data import check_core_team
        check_core_team(user, common, victory=True)
    if common['type'] == 8 and win:
        from .challenge_data import validate_enchant_stage
        from .server_clock import business_day
        if business_day(battle['started']) != business_day(int(time.time())):
            raise ValueError('联合特勤任务已跨日，请重新进入战斗')
        validate_enchant_stage(user, common['dest'])
    if common['type'] == 92:
        from .resident_hodur import hodur_serial
        if not battle.get('hodur'):
            raise ValueError('谧光旧战斗缺少路线信息，请重新进入关卡')
        if battle['hodur']['serial'] != hodur_serial(user, battle['hodur']['chapter']):
            raise ValueError('谧光路线已重置，本场战斗不能结算')
    if common['type'] == 56:
        from .sail_game import finish_sail_battle
        finish_sail_battle(user, battle, win)
    if common['type'] == 57:
        from .solo_heart_demon import complete_solo_heart_battle
        score = complete_solo_heart_battle(user, solo_difficulty, result, info)
        if score is not None and before is not None:
            before.append((75005, {'score': score}))
    elapsed = info.get('2')
    if common['type'] == 52 and (type(elapsed) is not int or elapsed < 0):
        elapsed = None
    if common['type'] == 52:
        seconds = elapsed // 1000 if elapsed is not None else max(0, int(time.time()) - battle['started'])
    else:
        seconds = info['2'] // 1000 if '2' in info else max(0, int(time.time()) - battle['started'])
    if common['type'] == 78:
        from .rogue_team import complete_rogue_battle
        complete_rogue_battle(user, battle, seconds)
    if common['type'] == 82:
        from .mult_heart_demon import settle_demon_battle
        settle_demon_battle(user, battle)
    if common['type'] == 53:
        from .challenge_data import settle_equip_seizure
        settle_equip_seizure(user, battle, result, info)
    stars = []
    for index, condition in enumerate(battle['config'].get('three_star_need') or [], 1):
        kind = condition[0]
        need = condition[1] if len(condition) > 1 else 1
        value = 0
        achieved = False
        if kind in (1, 3, 4, 9, 10, 14):
            field = {1: '3', 3: '4', 4: '2', 9: '5', 10: '6', 14: '9'}[kind]
            value = seconds if kind == 4 else info.get(field, 0)
            achieved = value <= need
        elif kind in (2, 13):
            value = int(info.get('3' if kind == 2 else '9', 0) == 0)
            achieved = value == 1
        elif kind == 8:
            value = int(win)
            achieved = win
        elif kind == 11:
            value = info.get('7', 0)
            achieved = value >= need
        elif kind == 12:
            value = int(any(h['hero_id'] == need for h in common['hero_list']))
            need = 1
            achieved = value == 1
        elif kind in (15, 16):
            items = dict(zip(info.get('12', []), info.get('13', [])))
            item_id = condition[2] if kind == 15 else need
            if kind == 16:
                need = 1
            value = items.get(item_id, 0)
            achieved = value >= need
        stars.append({'star_id': index, 'now_progress': value, 'need_progress': need,
                      'is_achieve': int(win and achieved)})
    progress_dest = (battle['config']['id'] if common['type'] in (20, 21, 27, 34, 35, 38, 43, 44, 56, 62, 65) or (common['type'] == 74 and common['dest'] == 0)
                     else common['dest'])
    key = f"{common['type']}:{progress_dest}"
    if common['type'] == 100:
        from .dream_advance import validate_battle
        progress = validate_battle(user, battle)
    else:
        progress = user.setdefault('battle_progress', {}).setdefault(key, {'clear_times': 0, 'stars': []})
    if common['type'] == 39 and result in (1, 2):
        progress['survival_time'] = max(progress.get('survival_time', -1), seconds)
    times = max(1, min(common.get('battle_times') or 1, battle.get('max_times', 5)))
    if common['type'] == 34:
        from .activity_race import complete_activity_race
        complete_activity_race(user, battle, result, info, times)
    if common['type'] in (26, 38):
        from .historical_challenges import complete_historical_challenge
        complete_historical_challenge(user, battle, progress)
    if common['type'] == 81:
        from .dodge_barrage import complete_dodge_barrage
        complete_dodge_barrage(user, battle, progress)
    if win:
        cost = battle_cost_for(user, common['type'], progress_dest, battle['config'])
        exp = battle_exp_reward(battle['config'], cost, times)
        cost['num'] *= times
        if cost['num']:
            spend_items(user, [cost])
        if exp:
            from .account_defaults import add_player_exp
            add_player_exp(user, exp)
        update_task_progress(user, 402, times)
        if common['type'] == 11:
            update_task_progress(user, 453, times)
        elif common['type'] in (10, 100):
            update_task_progress(user, 405, times, 301)
            if common['type'] == 100:
                from .dream_advance import battle_score
                score = battle_score(battle)
                progress['max_point'] = max(int(progress.get('max_point') or 0), score)
                progress['used_heroes'] = sorted(set(progress.get('used_heroes', progress.get('last_heroes', [])))
                                                | {row['hero_id'] for row in common['hero_list'] if row['hero_id']})
                battle['boss_score'] = score
        progress['clear_times'] += times
        if common['type'] == 51:
            from .historical_pt import complete_historical_pt_hard
            score = complete_historical_pt_hard(user, battle, progress)
            battle['hard_score'] = score
            if before is not None:
                before.append((64111, {'score': score}))
        if common['type'] == 18 and info.get('5') == 0:
            progress['hurt_state'] = 1
        if common['type'] == 22:
            from .slayer import complete_slayer_battle
            complete_slayer_battle(progress, info)
        if common['type'] == 23:
            from .first_pass import complete_first_pass_battle
            complete_first_pass_battle(user, battle)
        if common['type'] == 69:
            from .reforge import complete_reforge_battle
            page = complete_reforge_battle(user, battle, seconds)
            if before is not None:
                before.append((84027, page))
        if common['type'] == 60:
            from .destroy_box import complete_destroy_box_battle
            complete_destroy_box_battle(user, battle)
        if common['type'] in (19, 45, 1009):
            from .affix_select import complete_affix_select_battle
            complete_affix_select_battle(user, battle)
        if common['type'] == 41:
            from .sequential_battle import complete_sequential_battle
            complete_sequential_battle(user, battle)
        if common['type'] == 27:
            from .solo_challenge import complete_solo_challenge
            complete_solo_challenge(user, battle)
        if common['type'] == 61:
            from .activity_pt_scroll import complete_activity_pt_scroll
            complete_activity_pt_scroll(user, common, cost['id'], times)
        progress['stars'] = sorted(set(progress['stars']) | {s['star_id'] for s in stars if s['is_achieve']})
        progress['best_time'] = min(progress.get('best_time', seconds), seconds)
        progress['last_heroes'] = [h['hero_id'] for h in common['hero_list'] if h['hero_id']]
        from .hero_training_progress import complete_training_battle
        complete_training_battle(user, battle, times)
        if common['type'] == 1:
            from .chapter_maps import complete_chapter_stage
            complete_chapter_stage(user, common['dest'])
        battle['resident_rewards'] = complete_resident_battle(user, battle, seconds, info)
        battle['resident_rewards'].extend(guild_rewards)
        if common['type'] == 66:
            battle['resident_rewards'].extend(sp_rewards)
        if common['type'] == 58:
            from .kagutsuchi import complete_kagutsuchi_battle
            battle['resident_rewards'].extend(complete_kagutsuchi_battle(user, battle))
        if common['type'] in (20, 21):
            from .hero_trial import complete_activity_trial
            battle['resident_rewards'].extend(complete_activity_trial(progress, common, progress_dest))
        if common['type'] == 65:
            from .push_box import complete_push_box_battle
            battle['resident_rewards'].extend(complete_push_box_battle(
                user, common, battle.get('push_box_revision', -1), progress_dest))
        if common['type'] == 35:
            from .challenge_data import challenge_catalog, mythic_final_teams
            difficulty = battle['final_difficulty']
            final = next(c for c in challenge_catalog()['final'] if c['id'] == difficulty)
            teams = mythic_final_teams(final, battle['mythic']['cycle'])
            team_index = battle.get('final_team_index', common['dest'])
            stage_id = battle['config']['id']
            runs = user.setdefault('mythic_final_runs', {}).setdefault(str(difficulty), {})
            team = runs.setdefault(str(team_index), {'stages': [], 'use_time': 0})
            if stage_id not in team['stages']:
                team['stages'].append(stage_id)
                team['use_time'] += seconds
                team['formation'] = battle['mythic'].get('formation', {})
                team['elapsed_ms'] = info.get('2', 0)
                if all(all(s in runs.get(str(i), {}).get('stages', []) for s in stages)
                       for i, stages in enumerate(teams, 1)):
                    battle['mythic']['completed_teams'] = len(teams)
                    cleared = user.setdefault('mythic_final_cleared', [])
                    if difficulty not in cleared:
                        cleared.append(difficulty)
        if common['type'] == 40:
            from .equip_exploration import complete_node, update_health
            update_health(user, info.get('characters', []))
            complete_node(user, common['index'])
    resident_rewards = battle.get('resident_rewards', [])
    drop_runs = []
    if (win and common['type'] not in (18, 37, 46, 56, 58, 66, 89)
            and (common['type'] != 68 or progress['clear_times'] == 1)
            and (common['type'] != 80 or area_first and progress['clear_times'] == 1)):
        drop_id = battle['config'].get('drop_lib_id', 0)
        if common['type'] == 77:
            drop_id = battle['summer_water']['drop']
        drop_times = times
        if common['type'] == 601 and progress_dest in progress_catalog()['standalone_subplots']:
            drop_ids = battle['config'].get('drop_lib_id_list') or []
            if len(drop_ids) < 2:
                raise ValueError('常驻支线缺少首通掉落配置')
            drop_id = drop_ids[1]
            drop_times = int(progress['clear_times'] == times)
        drop_table = drop_config(drop_id)
        for index in range(drop_times):
            if common['type'] in (25, 30, 34, 49, 50) and drop_table.get('base_drop') and (index or progress['clear_times'] > times):
                drop_table = {**drop_table, 'base_drop': []}
            run = roll_drops(drop_table, 1)
            if common['type'] == 71:
                from .swimsuit_battle import limit_swimsuit_rewards
                run = limit_swimsuit_rewards(user, battle, run)
            if common['type'] == 77:
                from .summer_water import limit_summer_water_rewards
                run = limit_summer_water_rewards(user, battle, run)
            drop_runs.append(run)
    gains = [gain for run in drop_runs for gain in run] + resident_rewards
    if gains:
        grant_rewards(user, gains)
    if resident_rewards:
        if drop_runs:
            drop_runs[0].extend(resident_rewards)
        else:
            drop_runs = [list(resident_rewards)]
    if common['type'] == 77 and win and before is not None:
        from .summer_water import summer_water_result_pushes
        before.extend(summer_water_result_pushes(user, battle))
    if common['type'] == 52:
        from .polyhedron_game import settle_polyhedron
        settle_polyhedron(user, battle)
    if common['type'] == 1003:
        from .abyss import settle_abyss_battle
        settle_abyss_battle(user, battle, seconds)
    if common['type'] == 8 and win:
        from .challenge_data import refresh_enchant_slot
        refresh_enchant_slot(user, common['dest'])
    reported_heroes = [int(row.get('1', 0)) for row in info.get('characters', [])
                       if int(row.get('1', 0) or 0)]
    if common['type'] == 2 and len(reported_heroes) == 3:
        # 类型 2 的三人队伍主控/队长在客户端队伍中间；其它模式保持原顺序，
        # 避免特殊预设队伍（主控不在中间）被误重排。
        reported_heroes = [reported_heroes[1], reported_heroes[0], reported_heroes[2]]
    battle['settlement'] = {'result': 0, 'battle_result': {
        'battle_id': battle_id, 'result': result, 'dest': common['dest'], 'timestamp': int(time.time()),
        'clear_times': times if win else 0, 'target_times': times, 'use_seconds': seconds,
        'star_list': stars,
        'all_drop_list': ([{'battle_times': index, 'gain_list': run}
                           for index, run in enumerate(drop_runs, 1)]
                          if drop_runs else [{'battle_times': times, 'gain_list': []}]),
        'hero_id_list': reported_heroes or [h['hero_id'] for h in common['hero_list'] if h['hero_id']]}}
    if common['type'] == 81:
        from .dodge_barrage import dodge_barrage_pushes, update_dodge_barrage_tasks
        from .activity_data import build_available_activities
        update_dodge_barrage_tasks(user)
        if before is not None:
            before.extend(dodge_barrage_pushes(user, build_available_activities(), battle))
    if common['type'] == 71 and win:
        from .swimsuit_battle import complete_swimsuit_tasks
        complete_swimsuit_tasks(user, battle)
    if common['type'] == 77 and win:
        from .summer_water import complete_summer_water_tasks
        complete_summer_water_tasks(user, battle)
    return battle['settlement']
