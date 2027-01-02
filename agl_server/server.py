import asyncio
import json
import os
from pathlib import Path
import ssl
import struct
import sys
import time
import zlib

from config import (
    BASE_DIR,
    CERT_FILE,
    CLIENT_PLATFORM,
    KEY_FILE,
    HOST,
    HTTP_PROXY_PORT,
    HTTPS_DIRECT_PORT,
    ENABLE_HTTPS,
    AUTO_LAUNCH_CLIENT,
    TCP_GATEWAY_PORT,
    SDK_ENVIRONMENT,
    validate_environment,
)
from .hotfix import build_update_response, read_hotfix_file, remote_resource_url, stream_remote_resource
from .cdn_connection import is_resource_cdn, tunnel_resource_cdn
from .proto_bridge import get_bridge
from .auto_responder import generate_response
from .account_queries import QUERY_COMMANDS, account_query
from .online_requests import ONLINE_SERVICE_COMMANDS, online_service_request
from .guild_boss import GUILD_BOSS_COMMANDS, _blocked_this_week, guild_boss_request
from .guild_expedition import EXPEDITION_COMMANDS, expedition_chat, expedition_pushes, expedition_request
from .legacy_activities import LEGACY_ACTIVITY_COMMANDS, legacy_activity_pushes, legacy_activity_request
from .legacy_warchess import LEGACY_CHESS_COMMANDS, legacy_chess_request
from . import protocol_coverage
from .push_data import SHOP_GOODS_NOREFRESH
from .currency_data import build_currency_balances, fatigue_recover_time, materialize_currencies
from .sign_progress import (
    SIGN_COMMANDS, TAROT_SIGN_COMMANDS, sign_operation, sign_pushes, initialize_sign,
)
from .tarot_sign import initialize_tarot
from .regression import initialize_regression, legacy_regression_pushes, modern_regression_pushes, regression_request
from .big_month_card import BIG_MONTH_CARD_COMMANDS, big_month_card_data, big_month_card_request
from .monthly_card import MONTHLY_CARD_COMMANDS, monthly_card_request
from .account_unlocks import unlock_developer, illustrated_data, scene_view_data
from .communications import (MAIL_COMMANDS, mail_request, mail_brief, mail_list, announcement_data,
                             special_letters, read_special_letter)
from .chapter_maps import CHAPTER_MAP_COMMANDS, CHAPTER_ONEWAY_COMMANDS, chapter_map_request, chapter_map_pushes
from .skuld_travel import SKULD_TRAVEL_COMMANDS, travel_data, travel_request
from .mult_heart_demon import MULT_HEART_COMMANDS, demon_request, mult_heart_demon_pushes
from .demon_rank import demon_rank_request
from .local_rank import local_rank_request
from .hero_data import build_max_heroes
from .hero_guide import hero_guide_data
from .supply_data import build_supply_goods
from .gameplay_data import build_gameplay_pushes, passport_data, equip_battle_data, equip_suit_ids, battle_progress_pushes
from .illustrations import claim_pictures, loading_pictures, set_loading_pictures, unlock_story_pictures
from .momotalk import momotalk_daily, momotalk_login, update_momotalk
from .hero_collection import claim_collection, collection_rows
from .achievements import achievement_pushes, achievement_rows, claim_achievements
from .gameplay_protocol import encode_message, decode_message, message_has_field
from .battle_data import start_battle, settle_battle, start_story
from .achievement_story import login_story_line, read_achievement_story
from .story_triggers import record_story_trigger, story_trigger_login
from .survey import claim_survey, deliver_follow_gift, follow_gifts, reservation_data, survey_data, update_survey
from .operation_config import operation_open_data, operation_sdk_config
from .activity_data import build_available_activities
from .hero_trial import claim_trial, trial_pushes
from .flip_card import flip_card_pushes, flip_card_request
from .push_box import push_box_pushes, push_box_request
from .hero_letter import hero_letter_pushes, hero_letter_request
from .skin_sign import SKIN_SIGN_COMMANDS, skin_sign_pushes, skin_sign_request
from .talent_tree import talent_tree_pushes, talent_tree_request
from .osiris_pool import osiris_pool_command, osiris_pool_pushes
from .hero_gift import hero_gift_pushes, hero_gift_request
from .tower_game import tower_game_pushes, tower_game_request
from .attribute_arena import attribute_arena_pushes, attribute_arena_request
from .advance_trial import advance_trial_pushes
from .world_boss import world_boss_pushes, world_boss_query, world_boss_request
from .stronghold import stronghold_pushes, stronghold_request
from .area_battle import area_battle_pushes, area_battle_request
from .india_nian import india_nian_pushes, india_nian_query, refresh_india_nian
from .push_snowball import push_snowball_pushes, push_snowball_request
from .blood_card import blood_card_pushes, blood_card_request
from .blood_card_duel import BloodCardDuel, blood_duel_request
from .sail_game import sail_pushes, sail_request
from .core_challenge import core_challenge_pushes, core_challenge_request
from .legacy_matrix import legacy_matrix_pushes, legacy_matrix_request
from .activity_matrix import activity_matrix_pushes, activity_matrix_request
from .strategy_matrix import strategy_matrix_pushes, strategy_matrix_request
from .new_warchess import new_chess_pushes, new_chess_request
from .reforge import reforge_pushes, reforge_request, reforge_statistics
from .solo_heart_demon import solo_heart_pushes, solo_heart_request
from .skin_exchange import skin_exchange_pushes, skin_exchange_request
from .summer_missions import summer_mission_pushes, summer_mission_request
from .summer_water import summer_water_pushes
from .survive_solo import survive_solo_pushes, survive_solo_request
from .solo_challenge import save_solo_formation, solo_challenge_pushes, solo_challenge_request
from .fishing import fishing_pushes, fishing_query, fishing_request
from .activity_race import activity_race_pushes, activity_race_query, activity_race_request
from .activity_recall import recall_pushes, recall_query, recall_request
from .sim_business import sim_business_pushes, sim_business_request
from .spring_gift import spring_gift_pushes, spring_gift_request
from .spring_games import SPRING_GAME_COMMANDS, spring_game_pushes, spring_game_request
from .spring_riddle import spring_riddle_pushes, spring_riddle_request
from .summer_preheat import summer_preheat_pushes, summer_preheat_request
from .swimsuit_vote import swimsuit_vote_pushes, swimsuit_vote_request
from .spring_blessing import spring_blessing_pushes, spring_blessing_request
from .block_challenge import block_challenge_pushes, block_challenge_request
from .marble import marble_pushes, marble_request
from .water_pipe import water_pipe_pushes, water_pipe_request
from .auto_cook import auto_cook_pushes, auto_cook_request
from .valentine import valentine_pushes, valentine_request
from .sequential_battle import sequential_pushes, sequential_request, validate_sequential_reserve
from .cultivate_hero import cultivate_daily_reset, cultivate_pushes, cultivate_request, cultivate_updates
from .jigsaw import jigsaw_pushes, jigsaw_request
from .stage_minigames import stage_minigame_pushes, stage_minigame_request
from .new_server import new_server_points, new_server_pushes, new_server_request, new_server_unlock
from .pachinko import pachinko_pushes, pachinko_request
from .dorm_link import dorm_link_pushes, dorm_link_request
from .hero_enhance import hero_enhance_pushes, hero_enhance_request
from .ichiban import ichiban_pushes, ichiban_request
from .seal import seal_pushes, seal_request
from .hero_clue import hero_clue_pushes, hero_clue_request
from .moon_cake import moon_cake_pushes, moon_cake_request
from .moon_party import moon_party_messages, moon_party_pushes, moon_party_request, moon_party_share
from .moon_trade import moon_trade_request
from .moon_bo import moon_bo_pushes, moon_bo_request
from .skin_discount_gift import skin_discount_gift_pushes, skin_discount_gift_request
from .sliding_puzzle import sliding_puzzle_pushes, sliding_puzzle_request
from .cowboy import cowboy_pushes, cowboy_request
from .gold_miner import gold_miner_pushes, gold_miner_request
from .snowball import snowball_pushes, snowball_request
from .combine_game import combine_game_pushes, combine_game_request
from .limited_pool import limited_pool_pushes, limited_pool_request
from .norse_gift import norse_gift_pushes, norse_gift_request
from .week_boss import week_boss_pushes, week_boss_request, week_daily_pushes
from .kagutsuchi import kagutsuchi_pushes, kagutsuchi_request
from .kali import kali_pushes, kali_request
from .sp_hero_challenge import sp_challenge_pushes, sp_challenge_request
from .capture_game import capture_pushes, capture_request, record_capture
from .spring_stamp import STAMP_ACTIVITY, confirm_spring_stamp, spring_stamp_pushes, stamp_task_open
from .spring_shop import spring_shop_pushes, spring_shop_request, spring_shop_spend
from .login_bonus import login_bonus_pushes, login_bonus_request
from .affix_select import advance_monster_pushes, advance_monster_request, affix_select_command, affix_select_pushes
from .first_pass import first_pass_pushes, first_pass_request
from .idol_competition import idol_competition_pushes, idol_competition_request
from .preview_activities import PREVIEW_COMMANDS
from .preview_task import preview_task_progress_pushes, preview_task_pushes, preview_task_request
from .recharge_total import total_recharge_push, total_recharge_request
from .destroy_box import destroy_box_pushes, destroy_box_request
from .invite_plot import invite_plot_pushes, invite_plot_request
from .red_envelope import red_envelope_pushes, red_envelope_request
from .demon_challenge import demon_challenge_pushes, demon_challenge_request
from .parkour import parkour_pushes, parkour_request
from .slayer import slayer_pushes, slayer_request
from .challenge_data import (boss_data, core_data, core_cycle_info, claim_core_rewards, reset_core_challenge,
                            enchantment_data, challenge_pushes, mythic_pushes, refresh_enchantment,
                            seizure_data, claim_equip_seizure_rewards)
from .mythic_advance import read_mythic_difficulties, select_mythic_difficulty
from .battle_udp import BattleUDP
from .cooperation_battle import (cooperation_result, handle_cooperation_battle,
                                 tick_cooperation_battles, disconnect_cooperation_battle)
from .reserve_data import save_reserve, save_battle_team
from .profile_data import profile_request, PROFILE_COMMANDS
from .profile_likes import like_profile, profile_snapshot
from .profile_notices import OVERDUE_COMMANDS, profile_notices, update_profile_notice
from .poster_touch import save_poster_touch
from .skin_scene_data import normalize_skin_selections
from .hero_preferences import admin_skin_data, hero_info_data, hero_request, select_admin_skin, HERO_COMMANDS
from .hero_oath import OATH_COMMANDS, assignment_pushes, oath_pushes, oath_request
from .hero_training import TRAINING_COMMANDS, training_request, training_pushes
from .backhome_requests import BACKHOME_COMMANDS, BACKHOME_ONEWAY_COMMANDS, backhome_request
from .backhome_data import backhome_state
from .account_defaults import finish_guide
from .local_social import recommend_friends, search_friend, user_briefs
from .guild_members import guild_members, membership_change, settle_election
from .local_guild import (_guild_page, _guild_task_pages, acknowledge_guild_chat, guild_peer_changes,
                          local_guild_pushes, local_guild_query, local_guild_request)
from .cooperation_invites import invite_candidates, recent_cooperation_players, update_invite_restrictions
from .cooperation_rooms import COOPERATION_COMMANDS, cooperation_disconnect, cooperation_login, cooperation_request
from .social_reports import REPORT_COMMANDS, submit_report
from .foreign_profile import foreign_profile
from .friends import (FRIEND_COMMANDS, acknowledge_chats, friend_chat, friend_request, friend_snapshot,
                      login_friends)
from .task_progress import refresh_task_periods, update_task_progress, claim_tasks, claim_task_points
from .activity_pt_scroll import select_activity_pt_scroll_suit, claim_activity_pt_scroll_tasks
from .gameplay_data import task_data, task_points
from .shop_transactions import (ShopPurchaseLimitError, buy_goods, shop_stock, refresh_shop_periods,
                                clear_shop_tag, refresh_daily_shop)
from .loadout_storage import LOADOUT_COMMANDS, loadout_request, servant_data, chip_data, validate_chip_scheme
from .passport_progress import passport_request
from .challenge_requests import CHALLENGE_COMMANDS, challenge_request
from .rogue_team import ROGUE_COMMANDS as ROGUE_TEAM_COMMANDS, rogue_request as rogue_team_request, handles_rogue_claim
from .admin_cat_explore import EXPLORE_COMMANDS, explore_request
from .equip_cultivation import EQUIP_COMMANDS, equip_request, equip_pushes
from .servant_cultivation import SERVANT_COMMANDS, servant_request, servant_pushes
from .polyhedron_game import POLYHEDRON_COMMANDS, polyhedron_data, polyhedron_request
from .battle_rewards import inventory_currencies, inventory_pushes, equipment_data, reward_item
from .native_protocol import battle_report
from .equip_exploration import exploration_request
from .battle_progress import story_progress
from .daily_progress import (DAILY_COMMANDS, NEWBIE_TAG_COMMANDS, clear_newbie_tag, daily_request,
                             daily_pushes, record_newbie_monthly_sign)
from .inventory_usage import use_items
from .item_exchange import exchange_items, read_expired_currency
from .chapter_rewards import chapter_reward_data, claim_chapter_reward, read_chapter_archive
from .native_protocol import fields as native_fields, integer as native_int, message as native_message
from .user_storage import get_user_manager, record_login, DEFAULT_STICKERS
from .account_auth import sdk_authenticate, matches_game_account
from .gacha_progress import DRAW_COMMANDS, draw_request, draw_init, bonus_pushes
from .skin_draw_progress import SKIN_DRAW_COMMANDS, skin_request, skin_pushes
from .resident_requests import RESIDENT_COMMANDS, resident_request
from .resident_card import CARD_COMMANDS, card_request
from .resident_hodur_rank import CLASSIC_RANK_ACTIVITY, RESIDENT_RANK_ACTIVITIES
from .resident_combat import combat_progress
from .resident_match import ONLINE_COMMANDS, online_request, online_disconnect, sync_card_progress
from .resident_board import BOARD_COMMANDS
from .neural_matrix import NEURAL_COMMANDS, neural_data, neural_request
from typing import Optional, Set, Dict, Any

ACTIVITY_COMMAND_HANDLERS = {
    34012: total_recharge_request,
    34118: total_recharge_request,
    60056: spring_shop_request,
    27600: recall_request,
    64088: recall_request,
    64092: recall_request,
    64096: recall_request,
    64098: recall_request,
    60102: sliding_puzzle_request,
    61010: cowboy_request,
    61014: cowboy_request,
    61054: survive_solo_request,
    61072: sequential_request,
    61092: sequential_request,
    64078: cultivate_request,
    64084: cultivate_request,
    65210: dorm_link_request,
    65212: dorm_link_request,
    65214: dorm_link_request,
    **dict.fromkeys(SKIN_SIGN_COMMANDS, skin_sign_request),
    **dict.fromkeys(SPRING_GAME_COMMANDS, spring_game_request),
    11032: demon_challenge_request,
    11044: slayer_request,
    11052: talent_tree_request,
    11058: first_pass_request,
    11062: parkour_request,
    11092: hero_letter_request,
    12116: hero_letter_request,
    60002: fishing_request,
    60004: fishing_request,
    60008: fishing_request,
    60010: fishing_request,
    60012: fishing_request,
    60014: fishing_request,
    60018: fishing_request,
    60032: solo_challenge_request,
    60034: solo_challenge_request,
    60036: solo_challenge_request,
    60038: solo_challenge_request,
    60060: summer_mission_request,
    60064: summer_mission_request,
    60066: skin_exchange_request,
    61002: hero_gift_request,
    61076: tower_game_request,
    72302: attribute_arena_request,
    75002: solo_heart_request,
    61006: moon_bo_request,
    61042: activity_race_request,
    72122: destroy_box_request,
    65430: norse_gift_request,
    65432: norse_gift_request,
    65434: norse_gift_request,
    76002: kagutsuchi_request,
    76004: kagutsuchi_request,
    76006: kagutsuchi_request,
    76010: kagutsuchi_request,
    76012: kagutsuchi_request,
    76102: limited_pool_request,
    76202: invite_plot_request,
    64062: spring_riddle_request,
    64070: valentine_request,
    64074: valentine_request,
    64102: seal_request,
    64112: seal_request,
    65410: stronghold_request, 65412: stronghold_request,
    65420: stronghold_request,
    65422: snowball_request,
    65424: snowball_request,
    65502: summer_preheat_request,
    65506: swimsuit_vote_request,
    65508: summer_preheat_request,
    72002: moon_cake_request,
    72004: moon_cake_request,
    72006: moon_cake_request,
    72102: moon_party_request,
    72104: moon_party_request,
    72106: moon_party_request,
    72108: moon_party_request,
    72112: moon_party_request,
    72202: hero_clue_request,
    76402: spring_blessing_request,
    76404: spring_blessing_request,
    76412: spring_blessing_request,
    76414: spring_blessing_request,
    77202: push_snowball_request,
    78002: push_snowball_request,
    78052: combine_game_request,
    79302: advance_monster_request,
    79002: marble_request,
    79004: marble_request,
    79006: marble_request,
    79102: block_challenge_request,
    79104: block_challenge_request,
    79112: login_bonus_request,
    79114: login_bonus_request,
    79422: valentine_request,
    79502: week_boss_request,
    79511: stage_minigame_request,
    79512: stage_minigame_request,
    83003: sp_challenge_request,
    83005: sp_challenge_request,
    83007: sp_challenge_request,
    83009: sp_challenge_request,
    83011: sp_challenge_request,
    83013: sp_challenge_request,
    83018: sp_challenge_request,
    83022: sp_challenge_request,
    83024: sp_challenge_request,
    83040: sp_challenge_request,
    83028: hero_enhance_request,
    83030: hero_enhance_request,
    83102: new_server_request,
    83104: new_server_request,
    83106: new_server_request,
    83132: sim_business_request,
    83134: sim_business_request,
    83136: sim_business_request,
    83138: sim_business_request,
    84202: kali_request,
    84212: kali_request,
    84222: kali_request,
    83206: capture_request,
    **dict.fromkeys((83222, 83224, 83228), area_battle_request),
    84322: pachinko_request,
    86014: water_pipe_request,
    86016: water_pipe_request,
    86018: auto_cook_request,
    86022: auto_cook_request,
    87008: gold_miner_request,
    87010: gold_miner_request,
    89502: spring_gift_request,
    89512: ichiban_request,
}

ORDERED_ACTIVITY_COMMAND_HANDLERS = {
    **dict.fromkeys(LEGACY_CHESS_COMMANDS, legacy_chess_request),
    **dict.fromkeys(LEGACY_ACTIVITY_COMMANDS, legacy_activity_request),
    **dict.fromkeys(GUILD_BOSS_COMMANDS, guild_boss_request),
    **dict.fromkeys(EXPEDITION_COMMANDS, expedition_request),
    40006: claim_survey,
    **dict.fromkeys((80030, 80100, 80102, 80104, 80106, 80108, 80110, 80112, 80116), new_chess_request),
    **dict.fromkeys((84004, 84006, 84008, 84010, 84012, 84014, 84016, 84018, 84020, 84022), reforge_request),
    **dict.fromkeys((48010, 48012, 48014, 48016, 48018, 48020, 48022, 48024), legacy_matrix_request),
    **dict.fromkeys((26010, 26012, 26020, 26024), activity_matrix_request),
    **dict.fromkeys((29010, 29012, 29020, 29024), strategy_matrix_request),
    **dict.fromkeys((27020, 27400, 31008, 31012, 31018, 31022, 31024, 31026, 31200, 31202, 31204, 33010), local_guild_request),
    **dict.fromkeys((89014, 89016, 89018, 89022, 89026, 89028, 89030, 89034,
                     89036, 89038, 89432, 89434, 89436, 89438), core_challenge_request),
    **dict.fromkeys((68080, 68082, 68084), blood_card_request),
    **dict.fromkeys((68102, 68104, 68106, 68108, 68110, 68112), sail_request),
    61202: world_boss_request,
    79402: red_envelope_request,
    **dict.fromkeys((11084, 11086, 11088), push_box_request),
    **dict.fromkeys((65302, 65304, 65306, 65308), jigsaw_request),
    84312: skin_discount_gift_request,
}

SERVER_LIST_RESPONSE = {
    "code": 0,
    "errorCode": "0",
    "message": "success",
    "errorMsg": "",
    "data": [
        {
            "serverId": "1",
            "serverName": "本地单机服",
            "env": SDK_ENVIRONMENT,
            "ip": "127.0.0.1",
            "port": TCP_GATEWAY_PORT,
            "newServerFlag": 1,
            "maintain": False,
            "maintainReason": "",
            "config": operation_sdk_config(),
            "gameUserInfoList": []
        }
    ]
}

GATEWAY_RESPONSE = {
    "code": 0,
    "errorCode": "0",
    "message": "success",
    "errorMsg": "",
    "data": {
        "serverId": "1",
        "serverName": "LocalServer",
        "env": SDK_ENVIRONMENT,
        "ip": "127.0.0.1",
        "port": TCP_GATEWAY_PORT,
        "newServerFlag": 0,
        "maintain": False,
        "maintainReason": "",
        "config": operation_sdk_config(),
        "gameUserInfoList": []
    }
}

GAMECFG_RESPONSE = {
    "code": 0,
    "errorCode": "0",
    "message": "success",
    "errorMsg": "",
    "data": {
        "helpUrl": "",
        "privacyUrl": "",
        "userAgreementUrl": "",
        "childrenPrivacyUrl": "",
        "thirdSdkPrivacyUrl": "",
        "infoCollectionListUrl": "",
        "regist": None
    }
}

NOTICE_RESPONSE = {
    "code": 0,
    "errorCode": "0",
    "message": "success",
    "errorMsg": "",
    "data": None
}

AGREEMENT_RESPONSE = {
    "code": 0,
    "errorCode": "0",
    "message": "success",
    "errorMsg": "",
    "data": None
}

# --- ETFramework Protocol Definition (Little-Endian) ---
def pack_packet(opcode: int, body: bytes = b"", flag: int = 0, rpc_id: int = 0) -> bytes:
    if flag in (1, 2):
        packet_size = 7 + len(body)
        return struct.pack("<HBHI", packet_size, flag, opcode, rpc_id) + body
    else:
        packet_size = 3 + len(body)
        return struct.pack("<HBH", packet_size, flag, opcode) + body

def unpack_packet_payload(payload: bytes):
    if len(payload) < 3:
        raise ValueError(f"数据包载荷过短: {len(payload)}")
    flag, opcode = struct.unpack("<BH", payload[:3])
    if flag in (1, 2):
        if len(payload) < 7:
            raise ValueError(f"RPC 载荷过短: {len(payload)}")
        rpc_id = struct.unpack("<I", payload[3:7])[0]
        body = payload[7:]
    else:
        rpc_id = 0
        body = payload[3:]
    return flag, opcode, rpc_id, body

# --- YSTcpConnection Protocol Definition (Big-Endian) ---
def pack_ystcp(cmd: int, body: bytes = b"", is_compress: int = 0, index: int = 0, server_index: int = 0) -> bytes:
    """编码响应帧；大型初始化包使用客户端支持的 zlib 压缩。"""
    if is_compress or len(body) + 9 > 65535:
        body = zlib.compress(body)
        is_compress = 1
    raw_size = len(body) + 9
    if raw_size > 65535:
        raise ValueError(f"响应 {cmd} 压缩后仍超过 uint16 帧长度上限")
    return struct.pack(">HBIHH", raw_size, is_compress, cmd, index, server_index) + body

def unpack_ystcp(payload: bytes):
    if len(payload) < 9:
        raise ValueError(f"YSTcp 载荷过短: {len(payload)}")
    is_compress, cmd, index, server_index = struct.unpack(">BIHH", payload[:9])
    body = payload[9:]
    if is_compress:
        body = zlib.decompress(body)
    return is_compress, cmd, index, server_index, body

def handle_ystcp_message(cmd: int, index: int, server_index: int, body: bytes) -> bytes | None:
    bridge = get_bridge()
    resp_cmd = None
    resp_pb = None
    if cmd == 10038:
        resp_cmd = 10039
        resp_pb = bridge.encode_sc_10039(server_id=1, ip="127.0.0.1", port=TCP_GATEWAY_PORT)
    elif cmd == 10042:
        resp_cmd = 10043
        resp_pb = bridge.encode_sc_10043()
    elif cmd == 10200:
        resp_cmd = 10201
        resp_pb = bridge.encode_sc_10201()
    elif cmd == 10050:
        resp_cmd = 10051
        resp_pb = bridge.encode_sc_10051()
    elif cmd == 10500:
        resp_cmd = 10501
        resp_pb = bridge.encode_sc_10501()
    elif cmd == 54030:
        resp_cmd = 54031
        resp_pb = bridge.encode_sc_54031()
    elif cmd == 32108:
        resp_cmd = 32109
        resp_pb = bridge.encode_sc_32109(result=0)
    else:
        mapped = generate_response(cmd)
        if mapped:
            resp_cmd, resp_pb = mapped
            print(f"[YSTcp 自动响应] 已自动响应指令 {cmd} -> sc_{resp_cmd} ({len(resp_pb)} 字节)")
    
    if resp_cmd is not None and resp_pb is not None:
        return pack_ystcp(resp_cmd, resp_pb, index=0, server_index=index)
    return None

# --- Minimal Protobuf Varint Helper ---
def encode_varint(value: int) -> bytes:
    bits = value & 0xFFFFFFFFFFFFFFFF
    buf = bytearray()
    while True:
        b = bits & 0x7F
        bits >>= 7
        if bits:
            buf.append(b | 0x80)
        else:
            buf.append(b)
            break
    return bytes(buf)

def decode_varint(data: bytes, offset: int = 0) -> tuple[int, int]:
    res = 0
    shift = 0
    idx = offset
    while idx < len(data):
        b = data[idx]
        idx += 1
        res |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            break
    return res, idx

def decode_ping(body: bytes) -> int:
    client_time = 0
    idx = 0
    while idx < len(body):
        tag_byte, idx = decode_varint(body, idx)
        wire_type = tag_byte & 0x07
        field_num = tag_byte >> 3
        if wire_type == 0:
            val, idx = decode_varint(body, idx)
            if field_num == 1:
                client_time = val
        elif wire_type == 2:
            length, idx = decode_varint(body, idx)
            idx += length
        else:
            break
    return client_time

def encode_pong(client_time: int, server_time: int) -> bytes:
    return b"\x08" + encode_varint(client_time) + b"\x10" + encode_varint(server_time)


class ClientSession:
    def __init__(self, writer: asyncio.StreamWriter, peer: Any):
        self.writer = writer
        self.peer = peer
        self.user_id: int = 0
        self.account: str = ""
        self.token: str = ""
        self.user_data: Dict[str, Any] = {}
        self.delayed_tasks: Set[asyncio.Task] = set()
        self.closed: bool = False
        self.battle: dict | None = None
        self.blood_duel: BloodCardDuel | None = None
        self.equip_replay: tuple[int, int, bytes, bytes] | None = None

    def add_delayed_task(self, task: asyncio.Task):
        if self.closed:
            task.cancel()
            return
        self.delayed_tasks.add(task)
        task.add_done_callback(self.delayed_tasks.discard)

    def close(self):
        self.closed = True
        for task in list(self.delayed_tasks):
            if not task.done():
                task.cancel()
        self.delayed_tasks.clear()
        try:
            if not self.writer.is_closing():
                self.writer.close()
        except Exception:
            pass

CLIENT_SESSIONS: Dict[asyncio.StreamWriter, ClientSession] = {}


def _deliver_cooperation(session: ClientSession, events: list) -> list:
    """本连接的推送跟随主应答，其余成员只通知实际占用席位的连接。"""
    extra = []
    for peer, command, body in events:
        if peer is session:
            extra.append((command, body, 0, 0.0))
        elif not peer.closed and not peer.writer.is_closing():
            try:
                peer.writer.write(pack_ystcp(command, body))
            except (OSError, RuntimeError):
                peer.close()
    return extra


def _release_cooperation(session: ClientSession) -> None:
    """连接结束或重新登录时释放旧席位，离开的连接不再接收退房通知。"""
    if session.user_id:
        _deliver_cooperation(session, cooperation_disconnect(session))


def _notify_friend(uid: int | None, command: int, payload: bytes) -> None:
    """通知指定账号，世界频道撤回时以 None 通知全部已登录连接。"""
    frame = pack_ystcp(command, payload)
    for peer in list(CLIENT_SESSIONS.values()):
        if peer.user_id and (uid is None or peer.user_id == uid) and not peer.closed and not peer.writer.is_closing():
            try:
                peer.writer.write(frame)
            except (OSError, RuntimeError):
                peer.close()


def account_pushes(user):
    """GM 与邮件共用账号同步，库存、角色、资料和图鉴一次刷新。"""
    pushes = inventory_pushes(user)
    if user.get('account_template') != 'normal':
        pushes.append((23009, {'nick': user['nick'], 'total_exp': user.get('total_exp', 70000),
                              'hero_num': len(user.get('heroes', [])), 'plot_progress': user.get('plot_progress', 0),
                              'is_changed_nick': user.get('is_changed_nick', 0),
                              'system_change_nick_times': user.get('system_change_nick_times', 0)}))
    return pushes + [(12009, decode_message(12009,
        get_bridge().encode_sc_12009(user_level=user.get('level', 80)), 'sc')),
        (14009, hero_info_data(user)), (46011, servant_data(user)),
        (32009, profile_snapshot(user)), (32011, scene_view_data(user)), (52001, illustrated_data(user)),
        (30001, mail_brief(user)), *oath_pushes(user)]


def sync_online_account(uid, extra_pushes=()):
    """从最新存档同步在线会话，可附带活动页等额外推送。"""
    user = get_user_manager().get_user_by_uid(uid)
    if not user:
        return
    sessions = [s for s in CLIENT_SESSIONS.values() if s.user_id == uid and not s.writer.is_closing()]
    if not sessions:
        return
    pushes = account_pushes(user) + list(extra_pushes)
    frames = b''.join(pack_ystcp(c, encode_message(c, v)) for c, v in pushes)
    for session in sessions:
        session.user_data = user
        session.writer.write(frames)


def sync_announcements():
    """向当前在线客户端广播已生效公告。"""
    frame = pack_ystcp(30099, encode_message(30099, announcement_data(get_user_manager())))
    for session in list(CLIENT_SESSIONS.values()):
        if session.user_id and not session.writer.is_closing():
            session.writer.write(frame)


async def publish_scheduled_announcements():
    """同步公告排期与活动周期，到期时无需重新登录。"""
    previous = None
    while True:
        current = announcement_data(get_user_manager())
        if current != previous:
            sync_announcements()
            previous = current
        sync_activity_periods()
        await asyncio.sleep(10)


def sync_activity_periods():
    """从磁盘刷新在线账号，并只通知发生周期变化的玩法。"""
    for session in list(CLIENT_SESSIONS.values()):
        if not session.user_id or not session.user_data or session.writer.is_closing():
            continue
        user = get_user_manager().get_user_by_uid(session.user_id)
        if user:
            sync_session_periods(session, user)


def sync_session_periods(session, user):
    """同步周期推送, 跨日培养只读检查, 全部编码成功后再替换会话."""
    from .activity_periods import period_pushes
    pushes = period_pushes(user, session.user_data)
    previous = session.user_data.get('local_guild')
    guild = user.get('local_guild')
    if (isinstance(previous, dict) and isinstance(guild, dict) and previous.get('post') == 4
            and guild.get('post') == 3 and previous.get('joined') == guild.get('joined')
            and previous.get('generation') == guild.get('generation')):
        pushes.append((31211, {}))
    if user.get('guild_assist_mail_id') and user['guild_assist_mail_id'] != session.user_data.get('guild_assist_mail_id'):
        pushes.append((30001, mail_brief(user)))
    pushes.extend(cultivate_daily_reset(session.user_data, user))
    frames = b''.join(pack_ystcp(c, encode_message(c, v))
                      for c, v in pushes)
    session.user_data = user
    session.battle = user.get('battle_session')
    if frames:
        session.writer.write(frames)


def _card_packet(session, cmd: int, request: dict, index: int) -> bytes:
    """先编码双方所有响应，整笔存档成功后才向发布者推送成交信息。"""
    values, pushes, updated, trade = card_request(session.user_data, cmd, request)
    packet = pack_ystcp(cmd + 1, encode_message(cmd + 1, values), index=index, server_index=index)
    packet += b''.join(pack_ystcp(c, encode_message(c, v), server_index=index) for c, v in pushes)
    if updated is None:
        return packet
    if trade:
        owner, before, notifications = trade
        frames = [(c, encode_message(c, v)) for c, v in notifications]
        get_user_manager().save_card_trade(owner, updated, before)
        sync_card_progress(owner, CLIENT_SESSIONS.values())
        for command, payload in frames:
            _notify_friend(owner['uid'], command, payload)
    else:
        get_user_manager().save_user(updated)
    session.user_data = updated
    sync_card_progress(updated, CLIENT_SESSIONS.values())
    return packet


def handle_native_battle(packet: bytes, context: dict) -> list[bytes]:
    """处理单人与协作原生战斗消息, 首次战报写盘成功后才更新会话."""
    flag, opcode, rpc_id, payload = unpack_packet_payload(packet)
    if opcode != 100:
        print(f'[战斗原生消息] 操作码={opcode} 字节数={len(payload)}')
    response_flag = 2 if flag == 1 else 0

    def reply(command, body):
        """KCP 消息直接带 Packet 头，不附 TCP 长度。"""
        return pack_packet(command, body, flag=response_flag, rpc_id=rpc_id)[2:]

    if opcode == 100:
        if len(payload) != 8:
            raise ValueError('战斗时间同步长度错误')
        return [reply(101, payload + struct.pack('<q', int(time.time()*1000)))]
    cooperation = handle_cooperation_battle(opcode, payload, context, reply)
    if cooperation is not None:
        return cooperation
    if opcode == 123:
        return []
    values = native_fields(payload)
    id_field = 2 if opcode == 130 else 1
    battle_id = values.get(id_field, [context.get('battle_id', 0)])[0]
    current = next((s for s in CLIENT_SESSIONS.values() if s.battle and s.battle['id'] == battle_id), None)
    if current is None:
        raise ValueError('战斗会话不存在')
    context['battle_id'] = battle_id
    uid = current.user_id
    if opcode == 126:
        return [reply(127, native_int(1, battle_id) + native_int(2, 1) + native_int(3, values.get(3, [0])[0]))]
    if opcode == 128:
        member = native_int(1, uid) + native_int(2, 1)
        return [reply(129, native_message(1, native_int(1, uid) + native_message(2, member)))]
    if opcode == 130:
        if values.get(1, [0])[0] != uid:
            raise ValueError('战斗 UID 不匹配')
        # RoomKey=0 是客户端单人模拟分支；非零值会按联机席位重建实体。
        start = native_int(1, 0)
        return [reply(131, native_int(1, uid)), pack_packet(125, start)[2:]]
    if opcode == 132:
        if values.get(2, [0])[0] != uid or values.get(3, [0])[0] not in (1, 2, 3, 4):
            raise ValueError('无效战斗结果')
        user = get_user_manager().get_user_by_uid(uid)
        battle = user.get('battle_session') or current.battle
        if battle['id'] != battle_id:
            raise ValueError('战斗会话已改变')
        if battle['reported'] is None:
            report = {'result': values[3][0], 'info': battle_report(values.get(4, [b''])[0])}
            battle = dict(battle, reported=report)
            user['battle_session'] = battle
            get_user_manager().save_user(user)
        current.battle = battle
        print(f"[战斗上报] ID={battle_id} 结果={values[3][0]}")
        return [pack_packet(135, native_int(1, 1))[2:], reply(134, b'')]
    return []

def handle_tcp_message(opcode: int, flag: int, rpc_id: int, body: bytes, writer=None, session: Optional[ClientSession] = None) -> bytes | None:
    """处理 ET 与玩法请求, 按客户端回调顺序同步状态, 成功编码和写盘后再替换会话."""
    from .hotfix_channel import require_hotfix
    require_hotfix()
    if opcode == 100:  # Op_ping -> Op_pong
        c_time = decode_ping(body)
        s_time = int(time.time() * 1000)
        resp_flag = 2 if flag == 1 else 0
        resp_body = encode_pong(c_time, s_time)
        return pack_packet(101, resp_body, flag=resp_flag, rpc_id=rpc_id)
    elif opcode == 102:  # Op_B2G_ConnectRequest -> Op_G2B_ConnectResponse
        resp_flag = 2 if flag == 1 else 0
        resp_body = b"\x08\x00\x10\x01\x18\x01"
        return pack_packet(103, resp_body, flag=resp_flag, rpc_id=rpc_id)
    elif opcode == 2048:  # Lua CS/SC Protocol Frame
        if len(body) < 8:
            print(f"[TCP 错误] 操作码 2048 的消息体过短: {len(body)}")
            return None
        cmd, c_idx, s_idx = struct.unpack("<IHH", body[:8])
        pb_payload = body[8:]
        print(f"[TCP 接收 2048] 指令={cmd} (0x{cmd:04X}) 客户端索引={c_idx} 服务端索引={s_idx} 载荷长度={len(pb_payload)}")
        
        bridge = get_bridge()
        resp_cmd = None
        resp_pb = None
        resp_extra = None
        resp_before = []
        cache_equip_reply = False
        if session and not session.user_id and cmd not in (10038, 10042):
            # 游戏业务必须在账号验证完成后才能读取或修改存档。
            session.close()
            return None
        if session and session.user_data:
            # GM、聊天和其他连接也会修改存档；每次请求读取最新版本。
            saved_user = get_user_manager().get_user_by_uid(session.user_id)
            if cmd not in (10038, 10042) and (not saved_user or not session.token or saved_user.get('token') != session.token):
                session.close()
                return None
            if saved_user and cmd not in (10038, 10042):
                for uid, code, data in settle_election(saved_user):
                    _notify_friend(uid, code, data)
                sync_session_periods(session, saved_user)
            if session.user_data.get('battle_session'):
                session.battle = session.user_data['battle_session']
            refresh_task_periods(session.user_data)
            if cmd not in (20012, 20014, 20016):
                refresh_shop_periods(session.user_data)
        if session and session.equip_replay is not None:
            previous_cmd, previous_index, previous_payload, previous_reply = session.equip_replay
            if c_idx != 0 and (cmd, c_idx, pb_payload) == (previous_cmd, previous_index, previous_payload):
                return previous_reply
            session.equip_replay = None
        track_stickers = session and session.user_data and cmd not in (10038, 10042, 12036)
        if track_stickers:
            sticker_count = len(session.user_data.get('unlocked_stickers') or ())
        if cmd in QUERY_COMMANDS:
            values, pages = account_query(session.user_data if session else {}, cmd, decode_message(cmd, pb_payload))
            resp_before = [(code, encode_message(code, data)) for code, data in pages]
            if values is None:
                return b''.join(pack_ystcp(code, data) for code, data in resp_before) or None
            resp_cmd = cmd + 1
            resp_pb = encode_message(resp_cmd, values)
        elif cmd == 10038:  # cs_10038 -> sc_10039
            user_mgr = get_user_manager()
            login = decode_message(10038, pb_payload, 'cs')
            user = user_mgr.authenticate_token(login.get('token', ''))
            if not user or not matches_game_account(user, login.get('account')):
                return pack_ystcp(10039, encode_message(10039, {'result': 1}), index=c_idx, server_index=c_idx)
            if session:
                _release_cooperation(session)
                session.blood_duel = None
                session.user_id = user["uid"]
                session.account = user["account"]
                session.token = user["token"]
                session.user_data = user
            resp_cmd = 10039
            resp_pb = bridge.encode_sc_10039(server_id=1, ip="127.0.0.1", port=TCP_GATEWAY_PORT, user_id=user["uid"], gstoken=user["token"], is_new_player=0)
            print(f"[服务端] 已生成 sc_10039，UID={user['uid']} ({len(resp_pb)} 字节)")
        elif cmd == 10042:  # cs_10042 -> sc_10043 (+ push game data)
            user_mgr = get_user_manager()
            login = decode_message(10042, pb_payload, 'cs')
            user = user_mgr.authenticate_token(login.get('gstoken', ''))
            if not user or login.get('user_id') != user['uid'] or not matches_game_account(user, login.get('account')):
                return pack_ystcp(10043, bridge.encode_sc_10043(result=1), index=c_idx, server_index=c_idx)
            for uid, code, data in settle_election(user):
                if uid != user['uid']:
                    _notify_friend(uid, code, data)
            if user['account'].casefold() == 'developer':
                user["heroes"] = build_max_heroes(user.get("heroes"))
            materialize_currencies(user)
            unlock_developer(user)
            normalize_skin_selections(user)
            backhome_state(user)
            record_login(user, int(time.time()))
            initialize_regression(user)
            initialize_sign(user)
            initialize_tarot(user)
            refresh_task_periods(user)
            refresh_shop_periods(user)
            update_task_progress(user, 1)
            if session:
                _release_cooperation(session)
                session.blood_duel = None
                session.user_id = user["uid"]
                session.account = user["account"]
                session.token = user["token"]
                session.user_data = user
                session.battle = user.get('battle_session')
            activities = build_available_activities()
            refresh_india_nian(user, activities)
            festival = kagutsuchi_pushes(user, activities)
            business = sim_business_pushes(user, activities)
            balances = build_currency_balances(user)
            heroes = user["heroes"]
            supplies = build_supply_goods()
            shop_goods = dict(SHOP_GOODS_NOREFRESH)
            for sid, goods in supplies.items():
                shop_goods[sid] = shop_goods.get(sid, []) + [item["goods_id"] for item in goods]
            resp_cmd = 10043
            resp_pb = bridge.encode_sc_10043(result=0, register_timestamp=user.get('created_at', int(time.time())), uid_sign=f"mock_uid_sign_{user['uid']}")
            stickers = user.get("custom_stickers", DEFAULT_STICKERS)
            brief, full, unread = login_friends(user)
            notices = profile_notices(user, int(time.time()))
            unlock_story_pictures(user, user.get('read_stories', []))
            pictures = [(52021, {'id_list': loading_pictures(user)})] if 'loading_pictures' in user else []
            resp_extra = [
                (23009, encode_message(23009, {'nick': user.get('nick', 'Developer'),
                    'total_exp': user.get('total_exp', 70000), 'hero_num': len(heroes),
                    'plot_progress': user.get('plot_progress', 0 if user.get('account_template') == 'normal' else 1), 'is_changed_nick': user.get('is_changed_nick', 0),
                    'system_change_nick_times': user.get('system_change_nick_times', 0)}), 0, 0.0),
                (12009, bridge.encode_sc_12009(user_level=user.get("level", 80)), 0, 0.0),
                (14009, encode_message(14009, hero_info_data(user)), 0, 0.0),
                (14201, encode_message(14201, admin_skin_data(user)), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0) for c, v in oath_pushes(user)],
                (15009, bridge.encode_sc_15009(balances, fatigue_recover_time(user)), 0, 0.0),
                (13009, encode_message(13009, equipment_data(user)), 0, 0.0),
                (13057, encode_message(13057, {'type_list': user.get('equip_auto_decompose', [])}), 0, 0.0),
                (17009, encode_message(17009, inventory_pushes(user)[1][1]), 0, 0.0),
                (46011, encode_message(46011, servant_data(user)), 0, 0.0),
                (50001, encode_message(50001, chip_data(user)), 0, 0.0),
                (16015, encode_message(16015, draw_init(user)), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0) for c, v in bonus_pushes(user)],
                # 弹珠活动红点随 11001 同步检查, 先初始化 79001.
                *[(c, encode_message(c, v), 0, 0.0) for c, v in marble_pushes(user, activities)],
                (11001, bridge.encode_sc_11001(activities), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0) for c, v in summer_water_pushes(user, activities)],
                (34007, encode_message(34007, total_recharge_push(user)), 0, 0.0),
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in trial_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in flip_card_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in push_box_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in hero_letter_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in skin_sign_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in new_server_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in pachinko_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in dorm_link_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in hero_enhance_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in ichiban_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in seal_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in hero_clue_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in moon_cake_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in moon_party_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in recall_pushes(user, activities)],
                 *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                   for cmd_id, data in moon_bo_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in talent_tree_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in osiris_pool_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in hero_gift_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in tower_game_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in attribute_arena_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in advance_trial_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in world_boss_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in stronghold_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in area_battle_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in india_nian_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in push_snowball_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in blood_card_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in sail_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in core_challenge_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in legacy_matrix_pushes(user)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in activity_matrix_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in strategy_matrix_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in local_guild_pushes(user)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in expedition_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in legacy_activity_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in new_chess_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in reforge_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in solo_heart_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in preview_task_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in skin_exchange_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in summer_mission_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in survive_solo_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in fishing_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in activity_race_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in solo_challenge_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in sequential_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in cultivate_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in advance_monster_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in stage_minigame_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_gift_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_game_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_riddle_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in summer_preheat_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in swimsuit_vote_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_blessing_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in block_challenge_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in water_pipe_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in auto_cook_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in valentine_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in sliding_puzzle_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in jigsaw_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in cowboy_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in gold_miner_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in snowball_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in combine_game_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in limited_pool_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in norse_gift_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in week_boss_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in kali_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in sp_challenge_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0) for cmd_id, data in festival],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0) for cmd_id, data in business],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in capture_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_stamp_pushes(activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in spring_shop_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in login_bonus_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in demon_challenge_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in affix_select_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in slayer_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in first_pass_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in idol_competition_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in destroy_box_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in invite_plot_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in red_envelope_pushes(user, activities)],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in parkour_pushes(user, activities)],
                *[(c, encode_message(c, v), 0, 0.0) for c, v in skin_pushes(user)],
                (19029, encode_message(19029, brief), 0, 0.0),
                (12039, bridge.encode_sc_12039(stickers, user.get('unlocked_stickers')), 0, 0.0),
                (19001, encode_message(19001, full), 0, 0.0),
                *[(19039, bridge.encode_sc_19039([item]), 0, 0.0) for item in unread],
                (37101, encode_message(37101, cooperation_login(user)), 0, 0.0),
                (30001, encode_message(30001, mail_brief(user)), 0, 0.0),
                (30017, encode_message(30017, {'letter_list': special_letters(user)}), 0, 0.0),
                (30099, encode_message(30099, announcement_data(user_mgr)), 0, 0.0),
                (52001, encode_message(52001, illustrated_data(user)), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0) for c, v in pictures],
                (52025, encode_message(52025, {'hero_race_collect': collection_rows(user)}), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0)
                  for c, v in sign_pushes(user) + legacy_regression_pushes(user) + chapter_map_pushes(user)],
                (12011, bridge.encode_sc_12011(user.get('finished_guides')), 0, 0.0),
                (12111, bridge.encode_sc_12111(user.get('finished_weak_guides')), 0, 0.0),
                # 该推送只需要登录用户自身的字段；session 为 None 的探测路径没有会话对象，
                # 直接读 session 会抛 AttributeError，因此统一以已装载的 user 读取。
                (28837, bridge.encode_sc_28837(user.get('qworld_unlocked_functions', [])), 0, 0.0),
                (32009, encode_message(32009, profile_snapshot(user)), 0, 0.0),
                (12029, encode_message(12029, {'id': user.get('bgm_id', 0)}), 0, 0.0),
                (32011, encode_message(32011, scene_view_data(user)), 0, 0.0),
                *[(c, encode_message(c, v), 0, 0.0) for c, v in notices],
                (32051, encode_message(32051, {'list': [
                    {'skin_id': i, 'gift_acquire': True} for i in user.get('skin_gifts', [])]}), 0, 0.0),
                (12001, encode_message(12001, {'story_list': user.get('read_stories', [])}), 0, 0.0),
                (81001, encode_message(81001, story_trigger_login(user)), 0, 0.0),
                (53001, encode_message(53001, {'story_line': login_story_line(user),
                    'achievement_list': achievement_rows(user)}), 0, 0.0),
                (12033, encode_message(12033, user.get('birthday', {'month': 0, 'day': 0})), 0, 0.0),
                (10600, bridge.encode_sc_10600(), 0, 0.0),
                (91001, encode_message(91001, momotalk_login(user, int(time.time()))), 0, 0.0),
                (24009, encode_message(24009, story_progress(user)), 0, 0.0),
                (24017, encode_message(24017, chapter_reward_data(user)), 0, 0.0),
                (24019, encode_message(24019, travel_data(user)), 0, 0.0),
                (24043, encode_message(24043, {'plot_list': user.get('chapter_archives', [])}), 0, 0.0),
                (40005, encode_message(40005, survey_data(user, int(time.time()))), 0, 0.0),
                (40023, encode_message(40023, reservation_data(user)), 0, 0.0),
                (40033, encode_message(40033, {'media_list': list(follow_gifts())}), 0, 0.0),
                (40021, encode_message(40021, operation_open_data()), 0, 0.0),
                *build_gameplay_pushes(user),
                *[(20003, bridge.encode_sc_20003(sid, goods), 0, 0.0) for sid, goods in supplies.items()],
                *[(cmd_id, encode_message(cmd_id, data), 0, 0.0)
                  for cmd_id, data in skin_discount_gift_pushes(user, activities)],
                (20009, encode_message(20009, shop_stock(user)), 0, 0.0),
                # 62011 的红点回调会立即读取回归商店, 必须等 20009 初始化库存.
                *[(c, encode_message(c, v), 0, 0.0) for c, v in modern_regression_pushes(user)],
                (10501, bridge.encode_sc_10501(), 0, 0.0),
                (10201, bridge.encode_sc_10201(), 0, 0.0),
            ]
            user_mgr.save_user(user)
            print(f"[服务端] 已生成 sc_10043，UID={user['uid']} + 数据推送")
        elif cmd in ONLINE_COMMANDS:
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values, pushes, events = online_request(session, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(session.user_data)
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                for event in events:
                    frame = pack_ystcp(event.command, encode_message(event.command, event.data), index=0, server_index=0)
                    target = event.session
                    if target is session:
                        if event.delay and loop:
                            task = loop.create_task(_delayed_send(session, writer, frame, event.delay))
                            session.add_delayed_task(task)
                        else:
                            resp_extra.append((event.command, encode_message(event.command, event.data), 0, event.delay))
                        continue
                    target_writer = getattr(target, 'writer', None)
                    if target_writer is None:
                        continue
                    if event.delay and loop:
                        task = loop.create_task(_delayed_send(target, target_writer, frame, event.delay))
                        target.add_delayed_task(task)
                    else:
                        target_writer.write(frame)
            except ValueError as error:
                print(f'[决斗王联机拒绝] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
                resp_extra = None
        elif cmd in ROGUE_TEAM_COMMANDS or cmd == 60054 and handles_rogue_claim(decode_message(cmd, pb_payload)):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, pushes = rogue_team_request(user, cmd if cmd != 60054 else 'claim', decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                pushes += inventory_pushes(user)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd in (88100, 88030, 88008):
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra]
                    resp_extra = []
                if user != session.user_data:
                    get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[虚构推演拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in RESIDENT_COMMANDS or (cmd in (69004, 69006) and
                (rank_request := decode_message(cmd, pb_payload))['activity_id'] in RESIDENT_RANK_ACTIVITIES):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = rank_request if cmd in (69004, 69006) else decode_message(cmd, pb_payload)
                if cmd in CARD_COMMANDS:
                    return _card_packet(session, cmd, request, c_idx)
                if cmd in (83402, 83404):
                    from .resident_monster import monster_skill_request
                    values, updated = monster_skill_request(session.user_data, cmd, request)
                    packet = pack_ystcp(resp_cmd, encode_message(resp_cmd, values), index=c_idx, server_index=c_idx)
                    if updated is not None:
                        get_user_manager().save_user(updated)
                        session.user_data = updated
                    return packet
                if cmd in (89206, 89208) or cmd in (69004, 69006) and request['activity_id'] == CLASSIC_RANK_ACTIVITY:
                    # 战绩和经典榜只读已有对局，不初始化其他玩法或补写存档。
                    values, _ = resident_request(session.user_data, cmd, request)
                    return pack_ystcp(resp_cmd, encode_message(resp_cmd, values), index=c_idx, server_index=c_idx)
                user = deepcopy(session.user_data)
                values, pushes = resident_request(user, cmd, request)
                if cmd in (85106, 28834):
                    get_user_manager().save_user(user)
                    session.user_data = user
                    return None
                resp_pb = encode_message(resp_cmd, values)
                if cmd not in BOARD_COMMANDS and cmd not in (90080, 89620, 89622, 89626, 89628, 12100):
                    pushes += inventory_pushes(user) + [(28001, task_data(user))]
                if cmd in (85026, 85028):
                    pushes.append((28001, task_data(user)))
                if cmd in PREVIEW_COMMANDS:
                    pushes.extend(preview_task_progress_pushes(session.user_data, user, command=cmd))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd == 89116:
                    # 客户端收到 sc_89117 后立即进入页面，准备数据必须先于回调响应到达。
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c in (89201, 89101, 89125)]
                    resp_extra = [p for p in resp_extra if p[0] not in (89201, 89101, 89125)]
                elif cmd == 89144:
                    # 结束准备后必须先初始化 battleData，再让客户端处理回合状态。
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c in (89109, 89125, 89113)]
                    resp_extra = [p for p in resp_extra if p[0] not in (89109, 89125, 89113)]
                if cmd in BOARD_COMMANDS:
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c == 85031 or c == 85033 and cmd != 85000]
                    resp_extra = [p for p in resp_extra if p[0] != 85031 and not (p[0] == 85033 and cmd != 85000)]
                elif cmd not in (89606, 89116, 89144):
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c == 89601]
                    resp_extra = [p for p in resp_extra if p[0] != 89601]
                if user != session.user_data:
                    get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[常驻操作拒绝] 指令={cmd} {error}')
                resp_before, resp_extra = [], None
                if cmd in (85106, 28834):
                    return None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in DRAW_COMMANDS or cmd in SKIN_DRAW_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                handler = draw_request if cmd in DRAW_COMMANDS else skin_request
                values = handler(user, cmd, decode_message(cmd, pb_payload))
                tasks_changed = cmd == 16010 and update_task_progress(user, 700, len(values['item']))
                resp_pb = encode_message(resp_cmd, values)
                pushes = []
                if cmd in (16010, 16022, 68152, 68156, 68186):
                    pushes = inventory_pushes(user) + [(14009, hero_info_data(user)),
                        (46011, servant_data(user)), (52001, illustrated_data(user)),
                        (32009, profile_snapshot(user))] + bonus_pushes(user)
                if cmd in (68152, 68186):
                    pushes += skin_pushes(user, {decode_message(cmd, pb_payload)['pool_id']})
                if cmd in (16010, 16022):
                    pushes += achievement_pushes(session.user_data, user)
                if tasks_changed:
                    pushes.append((28001, task_data(user)))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[探测拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in SIGN_COMMANDS or cmd in MAIL_COMMANDS or cmd in CHAPTER_MAP_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                if cmd in SIGN_COMMANDS:
                    values, pushes = sign_operation(user, cmd, decode_message(cmd, pb_payload))
                else:
                    handler = mail_request if cmd in MAIL_COMMANDS else chapter_map_request
                    values = handler(user, cmd, decode_message(cmd, pb_payload))
                    pushes = []
                if cmd in CHAPTER_ONEWAY_COMMANDS:
                    # 客户端使用 Push 单向上报红点；56003 成功响应会弹出兑换码提示。
                    get_user_manager().save_user(user)
                    session.user_data = user
                    return None
                resp_pb = encode_message(resp_cmd, values)
                if cmd in SIGN_COMMANDS and cmd != 83216 and cmd not in TAROT_SIGN_COMMANDS:
                    # 11011 回调会自行更新签到；重发角色与签到初始化会打断领奖页面。
                    pushes += inventory_pushes(user)
                    if cmd in (17028, 17030):
                        pushes += [(c, v) for c, v in sign_pushes(user) if c == 17027]
                elif cmd in MAIL_COMMANDS:
                    # 邮件回调自行更新缓存；30001 会重新查询列表并丢失已加载的正文。
                    if cmd == 30004:
                        pushes = inventory_pushes(user)
                        # 装饰归属由 32009 初始化, 背包推送不会更新头像页.
                        if any(user.get(key) != session.user_data.get(key)
                               for key in ('unlocked_frames', 'unlocked_decorations', 'owned_skins')):
                            pushes.append((32009, profile_snapshot(user)))
                elif cmd in (24062, 24064, 24066, 24068):
                    # 回溯通知须先到达，客户端回调随后更新当前位置和事件。
                    resp_before = [(24061, encode_message(24061, chapter_map_pushes(user)[0][1]))]
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd not in MAIL_COMMANDS or user != session.user_data:
                    get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[操作拒绝] 指令={cmd} {error}')
                if cmd in CHAPTER_ONEWAY_COMMANDS:
                    return None
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1}) if cmd not in (30002, 30006, 30020) else encode_message(resp_cmd, {})
        elif cmd in BIG_MONTH_CARD_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = big_month_card_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = ([(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                              if cmd in (34110, 34114) else [])
                if cmd == 34114 and values.get('result') == 0:
                    # 购买回调会立即刷新页面，34101 必须先于 34115 更新 buy_timestamp。
                    resp_before = [(34101, encode_message(34101, big_month_card_data(user)))]
                if cmd == 34110:
                    # 每日回调会清空奖池记录；回调后恢复状态，同时保留累计奖励动画。
                    resp_extra.append((34101, encode_message(34101, big_month_card_data(user)), 0, 0.0))
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[百宝囊拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in MONTHLY_CARD_COMMANDS:
            from copy import deepcopy
            resp_cmd = 34025
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = monthly_card_request(user)
                recharge = record_newbie_monthly_sign(user)
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user)
                if recharge is not None:
                    pushes.append((59009, recharge))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[月卡拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in NEURAL_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, changed = neural_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_before = [] if cmd == 89808 else [(89801, encode_message(89801, neural_data(user)))]
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)] if cmd == 89804 else []
                if changed:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[神经矩阵拒绝] 指令={cmd} {error}')
                resp_before, resp_extra = [], None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in EXPLORE_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, pushes = explore_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                if cmd == 67004:
                    # 保持观测站队列 67001 紧邻派遣应答。
                    pushes.insert(-1, (28001, task_data(user)))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd == 67004:
                    resp_before = [(c, data) for c, data, _, _ in resp_extra]
                    resp_extra = None
                if values['result'] == 0:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[观测站拒绝] 指令={cmd} {error}')
                resp_before, resp_extra = [], None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 10300:
            resp_cmd = 10301
            resp_pb = encode_message(resp_cmd, {'timestamp': int(time.time())})
        elif cmd == 32054:
            # 看板交互仅确认，誓约和日常进度由带角色信息的 38014 记录。
            resp_cmd = 32055
            resp_pb = encode_message(resp_cmd, {'result': 0})
        elif cmd == 46010:
            if not session or not session.user_data:
                return None
            resp_cmd, resp_pb = 46011, encode_message(46011, servant_data(session.user_data))
        elif cmd in (68170, 68180):
            if not session or not session.user_data:
                return None
            resp_cmd = cmd + 1
            resp_pb = encode_message(resp_cmd, combat_progress(session.user_data, cmd))
        elif cmd in NEWBIE_TAG_COMMANDS or cmd in OVERDUE_COMMANDS or cmd in (
                12012, 12024, 12112, 14202, 17018, 19012, 20020, 21012, 30018, 32018, 32020, 32036, 32118,
                43004, 44014, 44032, 50014, 52016, 52018, 76152, 91002, 91006, 91014, 91016):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                if cmd == 19012:
                    resp_pb = encode_message(resp_cmd, search_friend(session.user_data, request['user_id']))
                elif cmd == 50014:
                    validate_chip_scheme(session.user_data, request)
                    resp_pb = encode_message(resp_cmd, {'result': 0})
                elif cmd in (32018, 32020):
                    online = any(peer.user_id == request['user_id'] and not peer.closed and not peer.writer.is_closing()
                                 for peer in CLIENT_SESSIONS.values())
                    resp_pb = encode_message(resp_cmd, foreign_profile(session.user_data, cmd, request, online))
                elif cmd == 32036:
                    resp_pb = encode_message(resp_cmd, user_briefs(session.user_data, request.get('user_id_list', [])))
                elif cmd == 32118:
                    resp_pb, notice = like_profile(session.user_data, request)
                    if notice:
                        _notify_friend(request['uid'], 32201, notice)
                else:
                    user = session.user_data.copy()
                    if cmd in (12012, 12112):
                        changed = finish_guide(user, request['mod_guide_id'], cmd == 12112)
                    elif cmd == 14202:
                        changed = select_admin_skin(user, request['player_id'], request['skin_id'])
                    elif cmd == 20020:
                        changed = clear_shop_tag(user, request['shop_id'])
                    elif cmd == 30018:
                        changed = read_special_letter(user, request['id'])
                    elif cmd == 43004:
                        suit = request['equip_suit_id']
                        if suit not in equip_suit_ids():
                            raise ValueError('刻印套装不存在')
                        stored = user.get('equip_battle')
                        if not isinstance(stored, dict):
                            stored = {}
                        changed = any(type(value) is not int or value != suit
                                      for value in (user.get('equip_up_suit'), stored.get('equip_suit_id')))
                        user['equip_up_suit'] = suit
                        user['equip_battle'] = dict(stored, equip_suit_id=suit)
                    elif cmd in (44014, 44032):
                        changed = read_mythic_difficulties(user, final=cmd == 44032)
                    elif cmd in (52016, 52018):
                        changed = set_loading_pictures(user, cmd, request)
                    elif cmd == 76152:
                        changed = select_activity_pt_scroll_suit(user, request['activity_id'], request['up_select'])
                    elif cmd in NEWBIE_TAG_COMMANDS:
                        changed = clear_newbie_tag(user, cmd)
                    elif cmd in (91002, 91006, 91014, 91016):
                        changed = update_momotalk(user, cmd, request)
                    else:
                        changed = update_profile_notice(user, cmd, request)
                    resp_pb = encode_message(resp_cmd, {'result': 0})
                    if changed:
                        get_user_manager().save_user(user)
                        session.user_data = user
            except (ValueError, OSError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in BACKHOME_COMMANDS or cmd in (19016, 12002, 32132):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                if cmd == 19016:
                    values, pushes = recommend_friends(user, request), []
                elif cmd in (12002, 32132):
                    granted: list = []
                    values, pushes = profile_request(user, cmd, request, granted), []
                    # 心链剧情首读的誓约戒指与表情无法走 sc_12003，用库存推送下发。
                    if granted:
                        pushes += inventory_pushes(user)
                    if cmd == 12002:
                        added = unlock_story_pictures(user, [request['story_id']])
                        if added:
                            pushes.append((52011, {'inbetweening_info': added}))
                else:
                    values, pushes = backhome_request(user, cmd, request)
                if cmd in BACKHOME_ONEWAY_COMMANDS or cmd == 32132:
                    tasks_changed = cmd == 32132 and user.get('tasks') != session.user_data.get('tasks')
                    if tasks_changed:
                        task_frame = pack_ystcp(28001, encode_message(28001, task_data(user)))
                    if user != session.user_data:
                        get_user_manager().save_user(user)
                    session.user_data = user
                    if tasks_changed:
                        session.writer.write(task_frame)
                    return None
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd == 58002:
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra]
                    resp_extra = None
                if user != session.user_data:
                    get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError, StopIteration, KeyError, TypeError, IndexError) as error:
                print(f'[游园街／社交操作拒绝] 指令={cmd} {error}')
                if cmd in BACKHOME_ONEWAY_COMMANDS or cmd == 32132:
                    return None
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (62002, 62004, 62006, 62008, 62012, 62016, 62020):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, changed = regression_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                if changed:
                    if cmd in (62002, 62004, 62006, 62008, 62012, 62016):
                        resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[回归请求拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 40026:
            resp_cmd = 40027
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = session.user_data.copy()
                result = deliver_follow_gift(user, decode_message(cmd, pb_payload)['type'])
                resp_pb = encode_message(resp_cmd, {'result': result})
                if not result:
                    resp_extra = [(30001, encode_message(30001, mail_brief(user)), 0, 0.0)]
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[关注奖励拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (40012, 40024):
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = session.user_data.copy()
                changed = update_survey(user, cmd, decode_message(cmd, pb_payload))
                if cmd == 40024:
                    resp_cmd, resp_pb = 40025, encode_message(40025, {'result': 0})
                if changed:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[评价或预约拒绝] 指令={cmd} {error}')
                if cmd == 40024:
                    resp_cmd, resp_pb = 40025, encode_message(40025, {'result': 1})
            if cmd == 40012:
                return None
        elif cmd == 81002:
            try:
                if session and session.user_data:
                    user = session.user_data.copy()
                    if record_story_trigger(user, decode_message(cmd, pb_payload)):
                        get_user_manager().save_user(user)
                        session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[剧情分支上报拒绝] {error}')
            return None
        elif cmd in (38014, 38016, 54300):  # 单向上传，没有对应的 SC 协议。
            if cmd == 38014:
                # 大厅触摸是誓约任务的进度事实，合法上报才落盘；无效上报直接丢弃。
                from copy import deepcopy
                try:
                    if session and session.user_data:
                        user = deepcopy(session.user_data)
                        save_poster_touch(user, decode_message(cmd, pb_payload))
                        if user != session.user_data:
                            pushes = assignment_pushes(user) + [(28001, task_data(user))]
                            frames = b''.join(pack_ystcp(c, encode_message(c, v)) for c, v in pushes)
                            get_user_manager().save_user(user)
                            session.user_data = user
                            session.writer.write(frames)
                except ValueError as error:
                    print(f'[大厅触摸上报拒绝] {error}')
            return None
        elif cmd == 20014:
            # 余额、库存与消费任务在刷新完成回调之前到达，保存失败时丢弃整批推送。
            from copy import deepcopy
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                shop_id = decode_message(cmd, pb_payload).get('shop_id')
                user = deepcopy(session.user_data)
                info = refresh_daily_shop(user, shop_id, int(time.time()))
                pushes = [(15009, inventory_currencies(build_currency_balances(user), user)),
                          (20005, {'changed_shop_info': info}), (28001, task_data(user))]
                packet = b''.join(pack_ystcp(c, encode_message(c, v)) for c, v in pushes)
                packet += pack_ystcp(20015, encode_message(20015, {'result': 0}), index=c_idx, server_index=c_idx)
                get_user_manager().save_user(user)
                session.user_data = user
                return packet
            except (ValueError, OSError):
                resp_cmd, resp_pb = 20015, encode_message(20015, {'result': 1})
        elif cmd == 20016:
            # 全店刷新在副本上推进限购周期，库存先于刷新完成通知到达客户端。
            from copy import deepcopy
            now = int(time.time())
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                stock = pack_ystcp(20009, encode_message(20009, shop_stock(user, now)))
                done = encode_message(20017, {'timestamp': now, 'result': 0})
                if user != session.user_data:
                    get_user_manager().save_user(user)
                    session.user_data = user
                return stock + pack_ystcp(20017, done, index=c_idx, server_index=c_idx)
            except (ValueError, OSError):
                resp_cmd, resp_pb = 20017, encode_message(20017, {'timestamp': now, 'result': 1})
        elif cmd == 20012:
            from copy import deepcopy
            resp_cmd = 20013
            try:
                if not session:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = buy_goods(user, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                from .shop_transactions import home_purchase_pushes
                pushes = home_purchase_pushes(user, values)
                if pushes is None:
                    # 客户端会按购买结果更新限购次数；全量 20009 会重建商店并丢失返回按钮。
                    scene_items = [{'id': item['id'], 'num': item['num'], 'time_valid': 0}
                                   for item in values['give_items'] if reward_item(item['id'])['type'] == 21]
                    pushes = inventory_pushes(user)
                    if scene_items:
                        pushes.append((17023, {'normal_items': scene_items}))
                    pushes += [(14009, hero_info_data(user)),
                               (46011, servant_data(user)), (32009, profile_snapshot(user))]
                # 购买会推进每日商店任务，任务面板必须收到最新进度。
                pushes.append((28001, task_data(user)))
                pushes.extend(spring_shop_spend(user, values['cost_items']))
                purchase_pushes = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
                resp_extra = purchase_pushes
            except (ValueError, OSError) as error:
                print(f'[商店拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 2602 if isinstance(error, ShopPurchaseLimitError) else 1})
        elif cmd in SKULD_TRAVEL_COMMANDS:
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user, values, pushes = travel_request(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                travel_pushes = [(code, encode_message(code, data), 0, 0.0) for code, data in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
                resp_extra = travel_pushes
            except (ValueError, OSError) as error:
                print(f'[诗蔻蒂出游拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (24014, 24040):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                handler = claim_chapter_reward if cmd == 24014 else read_chapter_archive
                values = handler(session.user_data, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(session.user_data) + [(24017, chapter_reward_data(session.user_data))]
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(session.user_data)
            except ValueError as error:
                print(f'[章节拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (15022, 15024, 52004, 52022, 53004):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                if cmd == 15024:
                    # 读过期货币只需清空客户端记录，服务端没有对应状态。
                    values = read_expired_currency(session.user_data)
                    resp_pb = encode_message(resp_cmd, values)
                else:
                    from copy import deepcopy
                    user = deepcopy(session.user_data)
                    operation = {15022: exchange_items, 52004: claim_pictures,
                                 52022: claim_collection, 53004: claim_achievements}[cmd]
                    values = operation(user, decode_message(cmd, pb_payload))
                    pushes = values.pop('inventory')
                    resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                    resp_pb = encode_message(resp_cmd, values)
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[库存操作拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in DAILY_COMMANDS or cmd == 17012:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                user = deepcopy(session.user_data)
                if cmd == 59006 and not all(message_has_field(cmd, pb_payload, field) for field in ('type', 'reward_type')):
                    raise ValueError('新手充值奖励缺少档位')
                values = use_items(user, request) if cmd == 17012 else daily_request(user, cmd, request)
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user) + daily_pushes(user) + [
                    (14009, hero_info_data(user)), (46011, servant_data(user)),
                    (32009, profile_snapshot(user)), (32011, scene_view_data(user))]
                if cmd in (15016, 12046):
                    pushes.append((28001, task_data(user)))
                if cmd == 17012:
                    pushes += achievement_pushes(session.user_data, user)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[物品拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
                if cmd == 12046 and isinstance(error, ValueError) and session and session.user_data:
                    # 重连后若漏收 12045，客户端可能仍显示可领取；失败时补发状态纠正界面。
                    resp_extra = [(c, encode_message(c, v), 0, 0.0)
                                  for c, v in daily_pushes(session.user_data)]
        elif cmd == 28024:
            from copy import deepcopy
            resp_cmd = 28025
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                user = deepcopy(session.user_data)
                activities = build_available_activities()
                values = preview_task_request(user, request, activities)
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user) + preview_task_progress_pushes(session.user_data, user, activities)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[预览任务拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (28010, 28014, 28016, 76154, 84300):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                user = deepcopy(session.user_data)
                if cmd == 84300:
                    task = request['assignment_id']
                    if request['activity_id'] != STAMP_ACTIVITY or not stamp_task_open(task):
                        raise ValueError('春节盖章任务不属于开放章节')
                    values = claim_tasks(user, [task])
                elif cmd == 76154:
                    values = claim_activity_pt_scroll_tasks(user, request)
                elif cmd == 28016:
                    values = claim_task_points(user, request)
                else:
                    values = claim_tasks(user, [request['id']] if cmd == 28010 else request['id_list'],
                                         request.get('type', 0) if cmd == 28014 else 0)
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user) + [(28001, task_data(user)), (28019, task_points(user))]
                if cmd not in (76154, 84300) and 'backhome' in user:
                    state = user['backhome']['idol']
                    pushes.append((58191, {'get_id_list': state['get_id_list'], 'point': state['point']}))
                if cmd in (28010, 28014):
                    pushes.extend(_guild_task_pages(session.user_data, user))
                    pushes.extend(new_server_points(user, values['reward_list']))
                if cmd != 28016:
                    pushes.extend(preview_task_progress_pushes(session.user_data, user, submitted=True))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[任务拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (69000, 69002, 69004, 69006):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = rank_request if cmd in (69004, 69006) else decode_message(cmd, pb_payload)
                handler = demon_rank_request if request.get('rank_id') == 7 else local_rank_request
                resp_pb = encode_message(resp_cmd, handler(session.user_data, cmd, request))
            except ValueError as error:
                print(f'[排行榜拒绝] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in MULT_HEART_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = demon_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                pushes = [(c, v) for c, v in mult_heart_demon_pushes(user) if c == 75017] + [(28001, task_data(user))]
                resp_before = [(c, encode_message(c, v)) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except ValueError as error:
                print(f'[古远虚影拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in POLYHEDRON_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = polyhedron_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                data = polyhedron_data(user)
                # 66038 只设置连携奥义，官服不跟 18001 状态推送；
                # 多发会把客户端刚开始的挑战流程重置成转圈。
                resp_before = [] if cmd == 66038 else [(18001, encode_message(18001, data))]
                if cmd != 66038:
                    from .polyhedron_conditions import condition_history
                    resp_before.append((51001, encode_message(51001, condition_history(user, data))))
                if data['game']['state'] == 3:
                    resp_before.append((18005, encode_message(18005, {'end_info': user.get('polyhedron_settlement', {})})))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[多维变量拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in CHALLENGE_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = challenge_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                if cmd == 75012:
                    pushes = []
                elif 55000 <= cmd < 55100:
                    from .abyss import abyss_data
                    from .reserve_data import reserve_data
                    pushes = [(55001, abyss_data(user)), (63005, reserve_data(user))]
                    if cmd == 55006:
                        pushes = inventory_pushes(user) + pushes
                else:
                    pushes = inventory_pushes(user) + challenge_pushes(user)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[挑战拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in EQUIP_COMMANDS or cmd in SERVANT_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                handler = equip_request if cmd in EQUIP_COMMANDS else servant_request
                if cmd in (13030, 13034) and not message_has_field(cmd, pb_payload, 'confirm'):
                    raise ValueError('刻印预览确认标记缺失')
                values = handler(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user)
                if cmd in EQUIP_COMMANDS:
                    pushes = equip_pushes(session.user_data, user) + pushes
                    if cmd in (13028, 13032) and user.get('tasks') != session.user_data.get('tasks'):
                        pushes.append((28001, task_data(user)))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                if cmd in SERVANT_COMMANDS:
                    resp_extra.extend((c, encode_message(c, v), 0, 0.0)
                                      for c, v in servant_pushes(session.user_data, user))
                    if cmd in (46030, 46032):
                        # 唤名和分解回调会立即按客户端钥从缓存重建列表，先同步增删。
                        resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c in (17023, 46011)]
                        resp_extra = [p for p in resp_extra if p[0] not in (17023, 46011)]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[装备拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
            else:
                cache_equip_reply = c_idx != 0 and cmd in (13030, 13032, 13034, 13046)
        elif cmd in LOADOUT_COMMANDS or cmd in (34032, 34034, 34036):
            resp_cmd = cmd + 1
            try:
                if not session:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                from copy import deepcopy
                user = deepcopy(session.user_data)
                handler = loadout_request if cmd in LOADOUT_COMMANDS else passport_request
                values = handler(user, cmd, request)
                resp_pb = encode_message(resp_cmd, values)
                pushes = inventory_pushes(user)
                if cmd in (34032, 34034, 34036):
                    pushes.append((34031, passport_data(user)))
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[存档操作拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in TRAINING_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                values = training_request(user, cmd, request)
                resp_pb = encode_message(resp_cmd, values)
                pushes = training_pushes(user, cmd, request)
                if cmd in (46016, 46034) and request['servant_list']:
                    pushes = [p for p in pushes if p[0] != 46011]
                    pushes.extend(servant_pushes(session.user_data, user))
                if cmd in (14014, 14016, 14030, 14036, 14044, 14100, 14120, 46016, 46018, 46034):
                    pushes += achievement_pushes(session.user_data, user)
                if cmd in (14014, 14016, 14030, 14044, 14120, 46016, 46034):
                    pushes += cultivate_updates(session.user_data, user, request.get('hero_id', request.get('id')))
                if cmd in (14014, 14044, 14120):
                    pushes += preview_task_progress_pushes(session.user_data, user, training=True)
                resp_extra = [(c, encode_message(c, v), 0, 0.0)
                              for c, v in pushes]
                if cmd == 73012:
                    # 送礼回调只刷新界面，必须先收到经验；升级回调自行加级，仍保持后推。
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra]
                    resp_extra = []
                elif cmd == 73018:
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c == 73003]
                    resp_extra = [push for push in resp_extra if push[0] != 73003]
                if cmd not in (14042, 14122):
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[修正者培养拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 14012:
            from copy import deepcopy
            from .hero_cultivation import promote_hero, promote_pushes
            resp_cmd = 14013
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                hero_id = decode_message(cmd, pb_payload)['id']
                resp_pb = encode_message(resp_cmd, promote_hero(user, hero_id))
                pushes = promote_pushes(user, hero_id) + achievement_pushes(session.user_data, user)
                pushes += cultivate_updates(session.user_data, user, hero_id)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[角色升阶拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in HERO_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = hero_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                if cmd == 71108 and values.get('reward_list'):
                    # 逸闻奖励弹窗不更新碎片缓存，首领奖后同步权威库存。
                    pieces = [{'id': int(i), 'num': n}
                              for i, n in user.get('hero_pieces', {}).items()]
                    resp_extra = [(14019, encode_message(14019, {'piece_list': pieces}), 0, 0.0)]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[角色操作拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': []} if cmd == 13026 else {'result': 1})
        elif cmd in OATH_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                # 14514 复用同一指令实现建立誓约与上传婚纱照，只能看原始字段存在性。
                has_picture = (message_has_field(cmd, pb_payload, 'picture_url')
                               if cmd == 14514 else False)
                values = oath_request(user, cmd, decode_message(cmd, pb_payload), has_picture)
                resp_pb = encode_message(resp_cmd, values)
                # 誓约任务提交会改变等级与任务红点，必须全量刷新 14501 与 14503；
                # 剧情、改名与婚纱照由客户端按 SC 局部更新，只回本条即可。
                resp_extra = ([(c, encode_message(c, v), 0, 0.0)
                               for c, v in oath_pushes(user)] if cmd == 14512 else None)
                get_user_manager().save_user(user)
                session.user_data = user
            except ValueError as error:
                print(f'[誓约操作拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 32042:
            role_id = decode_message(cmd, pb_payload)['role_id']
            resp_cmd = 32043
            resp_pb = encode_message(resp_cmd, {'result': 0})
            resp_extra = [(12097, encode_message(12097, hero_guide_data(role_id)), 0, 0.0)]
        elif cmd in PROFILE_COMMANDS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                granted: list = []
                values = profile_request(user, cmd, decode_message(cmd, pb_payload), granted)
                if cmd in (32038, 32132):  # 单向上传布局和当前看板。
                    if user != session.user_data:
                        get_user_manager().save_user(user)
                        session.user_data = user
                    return None
                resp_pb = encode_message(resp_cmd, values)
                if cmd == 32044 or (cmd == 32016 and user.get('tasks') != session.user_data.get('tasks')):
                    resp_extra = [(28001, encode_message(28001, task_data(user)), 0, 0.0)]
                elif granted or cmd in (32052, 32058):
                    resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                if user != session.user_data:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except ValueError as error:
                print(f'[个人资料操作拒绝] {error}')
                if cmd in (32038, 32132):
                    return None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (63000, 63002, 63006, 63008, 63010):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                if cmd in (63000, 63002) and request['team_type'] == 302:
                    validate_sequential_reserve(session.user_data, cmd, request)
                user = session.user_data.copy()
                user['reserve'] = deepcopy(user.get('reserve', {}))
                if cmd == 63008:
                    save_solo_formation(user, request)
                else:
                    save_reserve(user, cmd, request)
                resp_pb = encode_message(resp_cmd, {'result': 0})
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[编队操作拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 53006:
            from copy import deepcopy
            resp_cmd = 53007
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                read_achievement_story(user, request['id'])
                resp_pb = encode_message(resp_cmd, {'result': 0})
                get_user_manager().save_user(user)
                session.user_data = user
            except ValueError as error:
                print(f'[成就物语拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 75006:
            from copy import deepcopy
            resp_cmd = 75007
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                rows, cycle, next_cycle, end = core_cycle_info()
                rewards = claim_core_rewards(user, request['reward_list'], rows, cycle)
                resp_pb = encode_message(resp_cmd, {'result': 0, 'reward_list': rewards})
                pushes = inventory_pushes(user) + [(75009, core_data(user, (rows, cycle, next_cycle, end)))]
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[迭代校验领奖拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 75010:
            from copy import deepcopy
            resp_cmd = 75011
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                if not message_has_field(cmd, pb_payload, 'type'):
                    raise ValueError('缺少重置类型')
                user = deepcopy(session.user_data)
                reset_core_challenge(user, decode_message(cmd, pb_payload)['type'])
                resp_pb = encode_message(resp_cmd, {'result': 0})
                if user != session.user_data:
                    get_user_manager().save_user(user)
                    session.user_data, session.battle = user, user.get('battle_session')
            except (ValueError, OSError) as error:
                print(f'[迭代校验重置拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 10200:  # cs_10200 -> sc_10201
            resp_cmd = 10201
            resp_pb = bridge.encode_sc_10201()
            print(f"[服务端] 已生成 sc_10201 ({len(resp_pb)} 字节)")
        elif cmd == 10050:  # cs_10050 -> sc_10051
            resp_cmd = 10051
            resp_pb = bridge.encode_sc_10051(state=0)
            print(f"[服务端] 已生成 sc_10051 ({len(resp_pb)} 字节)")
        elif cmd == 10500:  # cs_10500 -> sc_10501
            from copy import deepcopy
            resp_cmd = 10501
            resp_pb = bridge.encode_sc_10501(result=0)
            if session and session.user_data:
                user = deepcopy(session.user_data)
                try:
                    activities = build_available_activities()
                    nian = refresh_india_nian(user, activities, daily=True)
                    update_task_progress(user, 1)
                    pushes = daily_pushes(user) + [(28001, task_data(user)),
                        (28019, task_points(user)), (20009, shop_stock(user))]
                    pushes.extend(momotalk_daily(user, int(time.time())))
                    pushes.extend(nian)
                    pushes.extend(push_box_pushes(user, activities))
                    pushes.extend(skin_sign_pushes(user, activities))
                    pushes.extend(new_server_pushes(user, activities))
                    pushes.extend(moon_party_pushes(user, activities, daily=True))
                    pushes.extend(recall_pushes(user, activities, daily=True))
                    pushes.extend(fishing_pushes(user, activities, daily=True))
                    pushes.extend(kagutsuchi_pushes(user, activities, daily=True))
                    pushes.extend(kali_pushes(user, activities, daily=True))
                    pushes.extend(sp_challenge_pushes(user, activities, daily=True))
                    pushes.extend(week_daily_pushes(user, activities, daily=True))
                    pushes.extend(preview_task_pushes(user, activities))
                    resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                    get_user_manager().save_user(user)
                    session.user_data = user
                except (ValueError, OSError):
                    resp_extra = None
                    resp_pb = bridge.encode_sc_10501(result=1)
            print(f"[服务端] 已生成 sc_10501 ({len(resp_pb)} 字节)")
        elif cmd == 34030:
            user = session.user_data if session else {}
            resp_cmd, resp_pb = 34031, encode_message(34031, passport_data(user))
        elif cmd in (35100, 35102, 35104, 35106, 35108, 35110):
            resp_cmd = cmd + 1
            try:
                if not session:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                values = {'result': 0}
                if cmd == 35108:
                    from .equip_exploration import claim_rewards, exploration_pushes
                    values['reward_list'] = claim_rewards(session.user_data, request['id_list'])
                    pushes = inventory_pushes(session.user_data) + exploration_pushes(session.user_data)
                else:
                    pushes = exploration_request(session.user_data, cmd, request)
                get_user_manager().save_user(session.user_data)
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
            except (ValueError, KeyError) as error:
                print(f'[神域解析拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 43002:
            user = session.user_data if session else {}
            resp_cmd, resp_pb = 43003, encode_message(43003, {"result": 0})
            resp_extra = [(43001, encode_message(43001, equip_battle_data(user)), 0, 0.0)]
        elif cmd in (42002, 42004):
            from copy import deepcopy
            resp_cmd = 42001 if cmd == 42002 else 42005
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                if cmd == 42002:
                    values = enchantment_data(user)
                else:
                    request = decode_message(cmd, pb_payload)
                    values = {'result': 0,
                              'enchantment_battle_list': refresh_enchantment(
                                  user, request['refresh_type'])}
                resp_pb = encode_message(resp_cmd, values)
                if cmd == 42004:
                    resp_extra = [(c, encode_message(c, v), 0, 0.0)
                                  for c, v in inventory_pushes(user)]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError) as error:
                print(f'[联合特勤拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {} if cmd == 42002 else {'result': 1})
        elif cmd == 45202:
            from copy import deepcopy
            from .dream_advance import select_difficulty
            resp_cmd = 45203
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                select_difficulty(user, decode_message(cmd, pb_payload)['select'])
                pushes = boss_data(user)
                resp_pb = encode_message(resp_cmd, {'result': 0})
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[梦境难度拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (44010, 44016):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                if cmd == 44016:
                    select_mythic_difficulty(user, request['difficulty'])
                pushes = [(c, encode_message(c, v)) for c, v in mythic_pushes(user)]
                resp_pb = encode_message(resp_cmd, {'result': 0})
                if cmd == 44016:
                    # 终末页面先准备；普通成绩在回调清缓存后恢复，44019 再触发界面刷新。
                    resp_before = [(c, pb) for c, pb in pushes if c in (44021, 44023)]
                    resp_extra = [(c, pb, 0, 0.0) for c, pb in pushes if c not in (44021, 44023)]
                else:
                    resp_extra = [(c, pb, 0, 0.0) for c, pb in pushes]
                if user != session.user_data:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[黑区选择拒绝] 指令={cmd} {error}')
                resp_before, resp_extra = [], None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 32108:  # cs_32108 -> sc_32109
            resp_cmd = 32109
            resp_pb = bridge.encode_sc_32109(result=0)
            print(f"[服务端] 已生成 sc_32109 ({len(resp_pb)} 字节)")
        elif cmd == 54030:  # cs_54030 -> sc_54031
            request = {}
            from copy import deepcopy
            resp_cmd = 54031
            try:
                if not session:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                battle, player = start_battle(user, request, max_times=10)
                player_pb = encode_message(54003, player)
                if battle['common']['type'] == 64:
                    resp_before = [(15009, encode_message(15009, inventory_currencies(build_currency_balances(user), user)))]
                if battle['common']['type'] == 78:
                    from .rogue_team import rogue_battle_pushes
                    resp_before = [(c, encode_message(c, v)) for c, v in rogue_battle_pushes(user)]
                save_battle_team(user, battle['common'], battle['config'])
                user['battle_session'] = battle
                get_user_manager().save_user(user)
                session.user_data = user
                session.battle = battle
                resp_pb = bridge.encode_sc_54031(result=0)
                resp_extra = [(54003, player_pb, 0, 0.05),
                              (54007, bridge.encode_sc_54007(battle_id=battle['id'],
                                                             port=str(TCP_GATEWAY_PORT)), 0, 0.1)]
                print(f"[战斗开始] 类型={battle['common']['type']} 关卡={battle['common']['dest']} ID={battle['id']}")
            except (ValueError, OSError) as error:
                info = request.get('common_info', {})
                print(f"[战斗拒绝] 类型={info.get('type')} 关卡={info.get('dest')} {error}")
                resp_before, resp_extra = [], None
                resp_pb = bridge.encode_sc_54031(result=1)
        elif cmd == 54038:
            from copy import deepcopy
            from .battle_sweep import sweep_battle
            resp_cmd = 54039
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                values, pushes = sweep_battle(user, request)
                resp_pb = encode_message(resp_cmd, values)
                resp_before = [(c, encode_message(c, v)) for c, v in pushes]
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                stage_type = request['common_info']['type']
                if stage_type in (2, 8):
                    # 扫荡与普通结算一样刷新对应玩法进度，避免界面保留旧次数。
                    resp_extra += battle_progress_pushes(user, stage_type)
                resp_extra += [(c, encode_message(c, v), 0, 0.0) for c, v in
                               [(28001, task_data(user)), (28019, task_points(user))] + achievement_pushes(session.user_data, user)]
                common = request['common_info']
                resp_extra.extend((c, encode_message(c, v), 0, 0.0) for c, v in preview_task_progress_pushes(
                    session.user_data, user, common=common, stage=common['dest'],
                    clears=values['battle_result']['clear_times'], sweep=True))
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, OSError) as error:
                print(f'[扫荡拒绝] {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 54032:
            from copy import deepcopy
            request = decode_message(cmd, pb_payload)
            resp_cmd = 54033
            try:
                if not session:
                    raise ValueError('未登录')
                user, battle = deepcopy(session.user_data), deepcopy(session.battle)
                before = []
                values = settle_battle(user, battle, request['battle_id'], before)
                resp_before = [(code, encode_message(code, page)) for code, page in before]
                user['battle_session'] = battle
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in inventory_pushes(user)]
                if battle['common']['type'] == 53:
                    # 35013 必须先于 54033 到达：结算页在 54033 回调里读 GetResultScore，
                    # 晚到会读到 0，圆环就退回显示战斗时长。
                    seizure = battle.get('seizure_settlement') or {}
                    resp_before = [(35013, encode_message(35013, {
                        'is_valid': bool(seizure.get('is_valid')),
                        'score': int(seizure.get('score') or 0),
                        'today_max_score': int(seizure.get('today_max_score') or 0),
                        'sum_score': int(seizure.get('sum_score') or 0),
                    }))]
                if battle['common']['type'] == 34 and session.battle.get('settlement') is None and 'race_drops' in battle:
                    resp_before = [(61045, encode_message(61045, battle['race_drops']))]
                if battle['common']['type'] == 60:
                    settlement = battle.get('destroy_box_settlement')
                    if settlement is not None:
                        resp_before = [(72125, encode_message(72125, settlement))]
                if battle['common']['type'] == 1 and session.battle.get('settlement') is None:
                    resp_extra.extend((code, encode_message(code, data), 0, 0.0)
                                      for code, data in new_server_unlock(user, battle['common']['dest']))
                resp_extra += battle_progress_pushes(user, battle['common']['type'])
                if battle['common']['type'] == 1003:
                    # 结算回调立即读取深阱分数和首领阶段，必须先到达客户端。
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c == 55001]
                    resp_extra = [push for push in resp_extra if push[0] != 55001]
                if battle['common']['type'] == 78:
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if 88000 <= c < 88400]
                    resp_extra = [push for push in resp_extra if not 88000 <= push[0] < 88400]
                if battle['common']['type'] in (88, 90, 91):
                    pages = (89013, 89021, 89025, 89431)
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c in pages]
                    resp_extra = [push for push in resp_extra if push[0] not in pages]
                if battle['common']['type'] == 93:
                    resp_before = [(c, pb) for c, pb, _, _ in resp_extra if c in (89801, 89811)]
                    resp_extra = [push for push in resp_extra if push[0] not in (89801, 89811)]
                if battle['common']['type'] == 52:
                    data = polyhedron_data(user)
                    resp_before = [(18001, encode_message(18001, data))]
                    from .polyhedron_conditions import condition_history
                    resp_before.append((51001, encode_message(51001, condition_history(user, data))))
                    if data['game']['state'] == 3:
                        resp_before.append((18005, encode_message(18005, {'end_info': user.get('polyhedron_settlement', {})})))
                resp_extra += [(c, encode_message(c, v), 0, 0.0) for c, v in
                               [(28001, task_data(user)), (28019, task_points(user))] + achievement_pushes(session.user_data, user)]
                clears = values['battle_result']['clear_times']
                if clears and session.battle.get('settlement') is None:
                    common = battle['common']
                    resp_extra.extend((c, encode_message(c, v), 0, 0.0) for c, v in preview_task_progress_pushes(
                        session.user_data, user, common=common, stage=battle['config'].get('id', common['dest']),
                        clears=clears, battle=battle, order=1 if common['type'] == 65 else 0))
                get_user_manager().save_user(user)
                session.user_data, session.battle = user, battle
            except (ValueError, OSError) as error:
                print(f'[战斗拒绝] {error}')
                resp_before = []
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 11006:
            resp_cmd = 11007
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                page = world_boss_query(session.user_data, decode_message(cmd, pb_payload))
                resp_before = [(61201, encode_message(61201, page))]
                resp_pb = encode_message(resp_cmd, {'result': 0})
            except (ValueError, KeyError) as error:
                print(f'[首领查询拒绝] {error}')
                resp_before = []
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (11024, 11026):
            resp_cmd = cmd + 1
            resp_pb, resp_extra = osiris_pool_command(session, cmd, pb_payload)
        elif cmd in (11038, 11040, 11076, 11078):
            resp_cmd = cmd + 1
            resp_pb, resp_extra = affix_select_command(session, cmd, pb_payload)
        elif cmd == 65504:
            resp_cmd = 65505
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values, _ = swimsuit_vote_request(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (65102, 65104):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values, updated = idol_competition_request(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                if updated is not None:
                    get_user_manager().save_user(updated)
                    session.user_data = updated
            except (ValueError, KeyError, OSError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 60100:
            if not session or not session.user_data:
                return None
            activity = decode_message(cmd, pb_payload)['activity_id']
            pages = sliding_puzzle_pushes(session.user_data, build_available_activities(), activity)
            if not pages:
                return None
            resp_cmd, values = pages[0]
            resp_pb = encode_message(resp_cmd, values)
        elif cmd == 76302:
            resp_cmd = 76303
            user = session.user_data if session else None
            resp_pb = encode_message(resp_cmd, india_nian_query(user or {}, decode_message(cmd, pb_payload)))
        elif cmd == 83204:
            from copy import deepcopy
            try:
                if session and session.user_data:
                    user = deepcopy(session.user_data)
                    if record_capture(user, decode_message(cmd, pb_payload)):
                        get_user_manager().save_user(user)
                        session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[拍照上报拒绝] {error}')
            return None
        elif cmd == 86026:
            resp_cmd = 86027
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                values = confirm_spring_stamp(session.user_data, request['assignment_id'])
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (72008, 72010, 72014, 72016, 72018, 72020):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, pushes, notice = moon_trade_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(code, encode_message(code, data), 0, 0.0) for code, data in pushes]
                notification = encode_message(72013, notice[1]) if notice else None
                if not values['result'] and cmd != 72020:
                    get_user_manager().save_user(user)
                    session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[月饼委托拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
            else:
                if notice:
                    _notify_friend(notice[0], 72013, notification)
        elif cmd == 61040:
            resp_cmd = 61041
            activity = decode_message(cmd, pb_payload)['activity_id']
            values = (activity_race_query(session.user_data, activity) if session and session.user_data
                      else {'result': 1, 'activity_id': activity})
            resp_pb = encode_message(resp_cmd, values)
        elif cmd in (60006, 60016):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values = fishing_query(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError, OSError) as error:
                print(f'[渔获查询拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 60030:
            if not session or not session.user_data:
                return None
            pages = solo_challenge_pushes(session.user_data, build_available_activities())
            if not pages:
                return None
            resp_cmd, first_page = pages[0]
            resp_pb = encode_message(resp_cmd, first_page)
            resp_extra = [(code, encode_message(code, data), 0, 0.0) for code, data in pages[1:]]
        elif cmd in ACTIVITY_COMMAND_HANDLERS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                handler = ACTIVITY_COMMAND_HANDLERS[cmd]
                request = decode_message(cmd, pb_payload)
                if cmd == 83132 and not message_has_field(cmd, pb_payload, 'cost_coin'):
                    request.pop('cost_coin', None)
                values, pushes = handler(user, cmd, request)
                if cmd in PREVIEW_COMMANDS and values.get('result', 0) == 0:
                    pushes.extend(preview_task_progress_pushes(session.user_data, user, command=cmd))
                if cmd == 86022 and values.get('result', 0) == 0:
                    income = sum(row['num'] for row in values['token_list'] if row['id'] == 54116)
                    pushes.extend(preview_task_progress_pushes(session.user_data, user, cook_income=income))
                if cmd in (83005, 83013, 83022, 83024):
                    pushes.extend(preview_task_progress_pushes(session.user_data, user, challenge=True,
                                                              grill=request['stage_id'] if cmd == 83022 else 0))
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(code, encode_message(code, data), 0, 0.0) for code, data in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[活动请求拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (68052, 68054, 68060, 68064, 68068, 68078):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                game, updated, result, pushes = blood_duel_request(
                    session.user_data, session.blood_duel, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, result)
                resp_extra = [(code, encode_message(code, data), 0, 0.0) for code, data in pushes]
                if updated is not None:
                    get_user_manager().save_user(updated)
                    session.user_data = updated
                session.blood_duel = game
            except (ValueError, KeyError, OSError) as error:
                print(f'[江胡对局拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1, 'order': 0} if cmd == 68052 else {'result': 1})
        elif cmd == 84024:
            resp_cmd = 84025
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values = reforge_statistics(session.user_data, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError, OSError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in ORDERED_ACTIVITY_COMMAND_HANDLERS:
            from copy import deepcopy
            resp_cmd = cmd + 1
            request = {}
            try:
                request = decode_message(cmd, pb_payload)
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                handler = ORDERED_ACTIVITY_COMMAND_HANDLERS[cmd]
                # 战棋普通触格省略 param, 重置后选择跳过战斗才显式传 0.
                if cmd == 49006 and not request.get('param') and not message_has_field(cmd, pb_payload, 'param'):
                    request.pop('param', None)
                # 公共设置和结晶由会长保管, 操作者仍接收自己的邮件与角色信息.
                state = user.get('local_guild')
                deputy = (cmd in (31018, 31024, 31026, 31200, 31202, 33004)
                          and isinstance(state, dict) and state.get('post') == 2)
                if deputy and (cmd != 33004 or not _blocked_this_week(user, int(time.time()))):
                    members = guild_members(user)
                    if not members:
                        raise ValueError('公会成员记录无效')
                    user = members[0]
                values, before, after = handler(user, cmd, request)
                if cmd == 11088:
                    after.extend(preview_task_progress_pushes(session.user_data, user, order=2))
                elif cmd == 84022:
                    after.extend(preview_task_progress_pushes(session.user_data, user, reforge=request['chapter_id']))
                elif cmd in PREVIEW_COMMANDS and values.get('result', 0) == 0 and user != session.user_data:
                    after.extend(preview_task_progress_pushes(session.user_data, user, command=cmd))
                resp_pb = encode_message(resp_cmd, values)
                resp_before = [(code, encode_message(code, data)) for code, data in before]
                resp_extra = [(code, encode_message(code, data), 0, 0.0) for code, data in after]
                if values.get('result', 0) == 0 and user != session.user_data:
                    peers, notices = [], []
                    if handler is local_guild_request:
                        previous = user if deputy else session.user_data
                        peers, notices = guild_peer_changes(previous, user, cmd, request)
                        if deputy:
                            if cmd == 31202:
                                notices.extend((user['uid'], code, data) for code, data in after if code == 30001)
                                resp_extra = [entry for entry in resp_extra if entry[0] != 30001]
                            elif cmd == 31200:
                                notices.append((user['uid'], 31207, dict(state=1)))
                            else:
                                notices.append((user['uid'], *_guild_page(user, user['local_guild'])))
                            resp_extra.extend((code, encode_message(code, data), 0, 0.0)
                                              for uid, code, data in notices if uid == session.user_id and code == 30001)
                            notices = [entry for entry in notices if entry[0] != session.user_id]
                    frames = [(uid, code, encode_message(code, data)) for uid, code, data in notices]
                    if peers:
                        get_user_manager().save_guild_accounts([user, *peers])
                    else:
                        get_user_manager().save_user(user)
                    if deputy:
                        session.user_data = next((row for row in peers if row['uid'] == session.user_id), session.user_data)
                    else:
                        session.user_data = user
                    for uid, code, data in frames:
                        _notify_friend(uid, code, data)
            except (ValueError, KeyError, OSError) as error:
                print(f'[活动操作拒绝] 指令={cmd} {error}')
                resp_before, resp_extra = [], None
                error_fields = {'result': 1}
                if cmd == 86004:
                    error_fields['activity_id'] = request.get('activity_id', 0)
                resp_pb = encode_message(resp_cmd, error_fields)
        elif cmd in (68002, 68004, 68006, 68008):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values, pushes = flip_card_request(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_before = [(code, encode_message(code, data)) for code, data in pushes]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[翻牌拒绝] 指令={cmd} {error}')
                resp_before = []
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (11036, 11066):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                values = claim_trial(user, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(code, encode_message(code, data), 0, 0.0)
                              for code, data in inventory_pushes(user)]
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[试用领奖拒绝] 指令={cmd} {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 35014:
            from copy import deepcopy
            resp_cmd = 35015
            try:
                if not session:
                    raise ValueError('未登录')
                user = deepcopy(session.user_data)
                request = decode_message(cmd, pb_payload)
                values = claim_equip_seizure_rewards(
                    user, request.get('id_list') or [])
                resp_pb = encode_message(resp_cmd, values)
                resp_extra = [(c, encode_message(c, v), 0, 0.0)
                              for c, v in inventory_pushes(user)]
                resp_extra.append((35011, encode_message(35011, seizure_data(user)), 0, 0.0))
                get_user_manager().save_user(user)
                session.user_data = user
            except (ValueError, KeyError, OSError) as error:
                print(f'[介质攫取拒绝] {error}')
                resp_extra = None
                resp_pb = encode_message(resp_cmd, {'result': 1, 'reward_list': []})
        elif cmd == 54034:
            request = decode_message(cmd, pb_payload)
            resp_cmd = 54035
            try:
                if not session:
                    raise ValueError('未登录')
                session.battle = start_story(request, session.user_data)
                session.battle['id'] = max(session.battle['id'], session.user_data.get('last_battle_id', 0)+1)
                session.user_data['last_battle_id'] = session.battle['id']
                session.user_data['battle_session'] = session.battle
                get_user_manager().save_user(session.user_data)
                resp_pb = encode_message(resp_cmd, {'result': 0, 'battle_id': session.battle['id']})
            except ValueError as error:
                print(f"[剧情拒绝] 关卡={request.get('stage_id', 0)} 活动={request.get('activity_id', 0)} 原因={error}")
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in ONLINE_SERVICE_COMMANDS:
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values = online_service_request(session, cmd, decode_message(cmd, pb_payload), c_idx)
                if values is None:
                    return None
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError, OSError):
                resp_pb = encode_message(resp_cmd, dict(result=1, timestamp=int(time.time())) if cmd == 78010 else dict(result=1))
        elif cmd == 54110:
            resp_cmd = 54111
            request = decode_message(cmd, pb_payload)
            resp_pb = encode_message(resp_cmd, cooperation_result(session, request['battle_id']))
        elif cmd in COOPERATION_COMMANDS:
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                result, events = cooperation_request(session, cmd, decode_message(cmd, pb_payload), CLIENT_SESSIONS.values())
                resp_pb = encode_message(resp_cmd, {'result': result})
                resp_extra = _deliver_cooperation(session, events)
            except (ValueError, OSError) as error:
                print(f'[协作房间失败] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (37114, 37116, 37118):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                if cmd == 37114:
                    user = session.user_data.copy()
                    changed = update_invite_restrictions(user, request['type'], request['op'])
                    resp_pb = encode_message(resp_cmd, {'result': 0})
                    if changed:
                        get_user_manager().save_user(user)
                        session.user_data = user
                elif cmd == 37116:
                    resp_pb = encode_message(resp_cmd, recent_cooperation_players(session.user_data))
                else:
                    online = {peer.user_id for peer in CLIENT_SESSIONS.values()
                              if not peer.closed and not peer.writer.is_closing()}
                    resp_pb = encode_message(resp_cmd, invite_candidates(session.user_data, request['type'], online))
            except (ValueError, OSError) as error:
                print(f'[协作邀请失败] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in FRIEND_COMMANDS:
            resp_cmd = cmd + 1
            try:
                request = decode_message(cmd, pb_payload)
                if cmd == 19030:
                    _, full, _ = friend_snapshot(session.user_data)
                    resp_before = [(19001, encode_message(19001, full))]
                    resp_pb = bridge.encode_sc_19031(result=0)
                else:
                    resp_pb, notices = friend_request(session.user_data, cmd, request, encode_message)
                    for uid, code, data in notices:
                        _notify_friend(uid, code, data)
            except (ValueError, OSError) as error:
                print(f'[好友操作失败] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 19036:
            try:
                request = decode_message(cmd, pb_payload)
                if request.get('channel') == 3:
                    updated = acknowledge_guild_chat(session.user_data, request) if session and session.user_data else None
                    if updated is not None:
                        get_user_manager().save_user(updated)
                        session.user_data = updated
                else:
                    acknowledge_chats(session.user_id, request)
            except (ValueError, OSError) as error:
                print(f'[聊天收件确认失败] {error}')
            return None
        elif cmd in REPORT_COMMANDS:
            resp_cmd = cmd + 1
            try:
                if not session:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                resp_pb = encode_message(resp_cmd, {'result': 0})
                submit_report(session.user_id, cmd, request)
            except (ValueError, KeyError, OSError) as error:
                print(f'[举报失败] 指令={cmd} {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (27602, 64090, 64116):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values, pages = recall_query(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_before = [(code, encode_message(code, page)) for code, page in pages]
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, OSError, KeyError) as error:
                print(f'[召回查询拒绝] {error}')
                resp_before = []
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd in (27030, 27500):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                request = decode_message(cmd, pb_payload)
                user = deepcopy(session.user_data) if cmd == 27030 else session.user_data
                page = None
                if request['channel_type'] != 1001:
                    values, page, recipients = expedition_chat(user, cmd, request)
                elif cmd == 27030:
                    values, _ = moon_party_share(user, cmd, request)
                else:
                    values = moon_party_messages(user, request)
                resp_pb = encode_message(resp_cmd, values)
                notice = encode_message(27033, page) if page else None
                if cmd == 27030:
                    get_user_manager().save_user(user)
                    session.user_data = user
                    if notice:
                        resp_extra = [(27033, notice, 0, 0.0)]
                        for uid in recipients:
                            _notify_friend(uid, 27033, notice)
            except (ValueError, OSError, KeyError) as error:
                print(f'[活动频道请求拒绝] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 27016:
            resp_cmd = 27017
            try:
                request = decode_message(cmd, pb_payload)
                notice = encode_message(27019, {'remove_msg_list': [request]})
                resp_pb = encode_message(resp_cmd, {'result': 0})
                if not session or not get_user_manager().recall_chat(session.user_id, request):
                    resp_pb = encode_message(resp_cmd, {'result': 1})
                elif request['channel_type'] == 1:
                    _notify_friend(None, 27019, notice)
                else:
                    _notify_friend(session.user_id, 27019, notice)
                    _notify_friend(request['channel_id'], 27019, notice)
            except (ValueError, OSError) as error:
                print(f'[聊天撤回失败] {error}')
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 27010:  # cs_27010 (Change/enter chat room) -> sc_27011 + push sc_27005 + sc_27007
            resp_cmd = 27011
            resp_pb = bridge.encode_sc_27011(result=0)
            user_mgr = get_user_manager()
            history = user_mgr.get_recent_world_chat(room_id=1, limit=50)
            resp_extra = [
                (27005, bridge.encode_sc_27005(room_id=1), 0, 0.0),
                (27007, bridge.encode_sc_27007(history), 0, 0.0),
            ]
            print(f"[服务端] 已生成 sc_27011 + sc_27005 (房间 1) + sc_27007 ({len(history)} 条消息)")
        elif cmd == 27012:  # cs_27012 (Request chat history) -> sc_27007
            user_mgr = get_user_manager()
            history = user_mgr.get_recent_world_chat(room_id=1, limit=50)
            resp_cmd = 27007
            resp_pb = bridge.encode_sc_27007(history)
            print(f"[服务端] 已生成 sc_27007 ({len(history)} 条聊天消息)")
        elif cmd == 27014:  # cs_27014 (Send world chat msg) -> sc_27015 + broadcast
            user_mgr = get_user_manager()
            private_request = bridge.decode_cs_27014(pb_payload)
            if private_request.get('content', '').startswith('/redeem '):
                from .redeem_codes import redeem_code
                if not session or not session.user_data:
                    result = 1
                else:
                    try:
                        result = redeem_code(user_mgr, session.user_id, private_request['content'][8:])
                    except OSError:
                        result = 6
                    if result == 0:
                        session.user_data = user_mgr.get_user_by_uid(session.user_id)
                        sync_online_account(session.user_id)
                return pack_ystcp(27015, bridge.encode_sc_27015(result=result), index=c_idx, server_index=c_idx)
            uid = session.user_id if session else 10001
            user = user_mgr.get_user_by_uid(uid) or {"nick": "Player", "icon": 1084, "icon_frame": 2001}
            c_info = bridge.decode_cs_27014(pb_payload)
            content = c_info.get("content", "")
            m_type = c_info.get("type", 1)
            resp_cmd = 27015
            resp_pb = bridge.encode_sc_27015(result=0)
            if content.startswith("$") or content.startswith("/"):
                gm_ok, gm_reply = user_mgr.apply_gm_command(uid, content)
                if gm_ok:
                    sync_online_account(uid)
                    if session and session.writer not in CLIENT_SESSIONS:
                        session.user_data = user_mgr.get_user_by_uid(uid)
                        resp_extra = [(c, encode_message(c, v), 0, 0.0) for c, v in account_pushes(session.user_data)]
                sys_msg = user_mgr.add_world_chat_message(
                    uid=0, nick="GM系统", icon=2110841, icon_frame=2001,
                    msg_type=1, content=f"[{'成功' if gm_ok else '错误'}] {gm_reply}", room_id=1
                )
                b_frame = pack_ystcp(27007, bridge.encode_sc_27007([sys_msg]), index=0, server_index=0)
                for s in list(CLIENT_SESSIONS.values()):
                    try:
                        s.writer.write(b_frame)
                    except Exception:
                        pass
            else:
                chat_item = user_mgr.add_world_chat_message(
                    uid=uid, nick=user.get("nick", "Player"), icon=user.get("portrait", user.get("icon", 2110841)),
                    icon_frame=user.get("icon_frame", 2001), msg_type=m_type, content=content, room_id=1
                )
                b_frame = pack_ystcp(27007, bridge.encode_sc_27007([chat_item]), index=0, server_index=0)
                for s in list(CLIENT_SESSIONS.values()):
                    try:
                        s.writer.write(b_frame)
                    except Exception:
                        pass
            print(f"[服务端] 已处理聊天消息，UID={uid}: {content[:30]}")
        elif cmd in (31010, 31014, 31016, 31020, 31030, 31032, 31034):
            from copy import deepcopy
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                result, changed, pages = membership_change(deepcopy(session.user_data), cmd, decode_message(cmd, pb_payload))
                result_fields = dict(result=result)
                if cmd == 31010 and result == 6041:
                    result_fields['remain_time'] = max(0, session.user_data['guild_exit_at'] + 86400 - int(time.time()))
                resp_pb = encode_message(resp_cmd, result_fields)
                frames = [(uid, code, encode_message(code, data)) for uid, code, data in pages]
                if changed is not None:
                    if isinstance(changed, list):
                        get_user_manager().save_guild_accounts(changed)
                        session.user_data = next((row for row in changed if row['uid'] == session.user_id), session.user_data)
                    else:
                        get_user_manager().save_user(changed)
                        if changed['uid'] == session.user_id:
                            session.user_data = changed
                    for uid, code, data in frames:
                        if uid == session.user_id:
                            resp_before.append((code, data))
                        else:
                            _notify_friend(uid, code, data)
            except (ValueError, KeyError, OSError):
                resp_pb = encode_message(resp_cmd, dict(result=1))
        elif cmd in (27402, 31002, 31004, 31006, 31028,
                     31208, 33002, 33300, 33302):
            resp_cmd = cmd + 1
            try:
                if not session or not session.user_data:
                    raise ValueError('未登录')
                values = local_guild_query(session.user_data, cmd, decode_message(cmd, pb_payload))
                resp_pb = encode_message(resp_cmd, values)
            except (ValueError, KeyError):
                resp_pb = encode_message(resp_cmd, {'result': 1})
        elif cmd == 27100:  # cs_27100 -> sc_27101
            resp_cmd = 27101
            resp_pb = bridge.encode_sc_27101(result=0)
            print(f"[服务端] 已生成 sc_27101 ({len(resp_pb)} 字节)")
        elif cmd == 19034:
            try:
                request = bridge.decode_cs_19034(pb_payload)
                result, item = friend_chat(session.user_data, request)
            except (ValueError, OSError) as error:
                print(f'[好友私聊失败] {error}')
                result, item = 1, None
            resp_cmd = 19035
            resp_pb = bridge.encode_sc_19035(result=result)
            if item:
                push = bridge.encode_sc_19039([item])
                resp_extra = [(19039, push, 0, 0.0)]
                _notify_friend(item['receive_uid'], 19039, push)
        elif cmd == 12036:  # cs_12036 -> sc_12037 + sc_12039
            user_mgr = get_user_manager()
            uid = session.user_id if session else 10001
            stk_list = bridge.decode_cs_12036(pb_payload)
            user = session.user_data if session and session.user_data else user_mgr.get_user_by_uid(uid) or {}
            resp_cmd = 12037
            resp_pb = bridge.encode_sc_12037(result=0)
            push = bridge.encode_sc_12039(stk_list, user.get('unlocked_stickers'))
            try:
                user_mgr.update_custom_stickers(uid, stk_list)
            except OSError:
                resp_pb = bridge.encode_sc_12037(result=1)
            else:
                if session:
                    session.user_data['custom_stickers'] = stk_list
                resp_extra = [(12039, push, 0, 0.0)]
        else:
            mapped = generate_response(cmd, result=1)
            if mapped:
                resp_cmd, resp_pb = mapped
                # 兜底应答的数据全为默认值，客户端不会报错，因此必须留痕。
                protocol_coverage.note_fallback(cmd)
                print(f"[服务端未实现] 指令={cmd} -> sc_{resp_cmd} ({len(resp_pb)} 字节)")
            else:
                resp_cmd = cmd + 1
                resp_pb = bridge.encode_sc_generic(resp_cmd, result=1)
                protocol_coverage.note_fallback(cmd)
                print(f"[服务端默认响应] 已自动生成通用响应 sc_{resp_cmd} 对应 cs_{cmd}")

        if resp_cmd is not None and resp_pb is not None:
            if track_stickers and len(session.user_data.get('unlocked_stickers') or ()) > sticker_count:
                custom = session.user_data.get('custom_stickers', DEFAULT_STICKERS)
                push = bridge.encode_sc_12039(custom, session.user_data['unlocked_stickers'])
                resp_extra = [*(resp_extra or ()), (12039, push, 0, 0.0)]
            out = pack_ystcp(resp_cmd, resp_pb, is_compress=0, index=c_idx, server_index=c_idx)
            out = b''.join(pack_ystcp(c, pb, index=0, server_index=0) for c, pb in resp_before) + out
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            for extra_cmd, extra_pb, extra_idx, extra_delay in (resp_extra or []):
                frame = pack_ystcp(extra_cmd, extra_pb, is_compress=0, index=extra_idx, server_index=c_idx)
                if extra_delay > 0 and loop is not None and writer is not None:
                    t = loop.create_task(_delayed_send(session, writer, frame, extra_delay))
                    if session:
                        session.add_delayed_task(t)
                else:
                    out += frame
            if cache_equip_reply:
                session.equip_replay = (cmd, c_idx, pb_payload, out)
            return out

    return None

def route_http_response(req_str: str, req_body: bytes = b"", headers: dict = None) -> tuple[bytes, str, int]:
    """分发 SDK、网关和热更新请求，按客户端模型返回本地配置或明确失败。"""
    parts = req_str.split(" ")
    path = parts[1].split("?")[0] if len(parts) > 1 else "/"
    
    if "/hotfix/" in path or path.endswith(".bytes"):
        filename = Path(path).name
        try:
            return read_hotfix_file(filename), "application/octet-stream", 200
        except (OSError, ValueError):
            return b"", "application/octet-stream", 404

    if "gateway/get" in path:
        if "action=server" in req_str:
            resp_obj = SERVER_LIST_RESPONSE
        else:
            resp_obj = GATEWAY_RESPONSE
    elif "updateversion/getLatest" in path:
        resp_obj = build_update_response()
    elif "agreementupdate/getLatest" in path:
        resp_obj = AGREEMENT_RESPONSE
    elif "notice/getCurrent" in path:
        resp_obj = NOTICE_RESPONSE
    elif "gamecfg/getInfo" in path:
        resp_obj = GAMECFG_RESPONSE
    elif path == "/sdk-api/pass/region/list":
        # 电话地区使用 SDK 既有缓存或内置列表，失败响应不覆盖客户端缓存。
        resp_obj = {"code": 1, "errorCode": "1", "message": "本地服务未提供电话地区列表",
                    "errorMsg": "本地服务未提供电话地区列表", "data": []}
    elif path == "/sdk-api/pass/syscfg/getIndulgeLimitCfgInfo":
        # PC SDK 将 data 直接反序列化为对象, 安卓保留原有的 JSON 字符串格式.
        limits = {"realNameTip": "", "realNameStatus": "off", "indulgeTimeStatus": "off",
                  "indulgeRechargeStatus": "off"}
        resp_obj = {"code": 0, "errorCode": "0", "message": "success",
                    "data": json.dumps(limits) if CLIENT_PLATFORM == "android" else limits}
    elif path == "/mix-sdk-api/pass/sys/oaidCert/get":
        # SDK 按字符串解析证书；明确失败后沿既有回调继续，不缓存或校验伪造证书。
        resp_obj = {"code": 1, "errorCode": "1", "message": "本地服务未提供 OAID 证书",
                    "errorMsg": "本地服务未提供 OAID 证书", "data": ""}
    elif "sys/time" in path:
        resp_obj = {"code": 0, "errorCode": "0", "message": "success", "data": int(time.time() * 1000)}
    elif "getAgeTip" in path:
        resp_obj = {"code": 0, "errorCode": "0", "message": "success", "data": "16+"}
    elif path == "/sdk-api/pass/captcha/init":
        # SDK 自带离线验证分支，账号密码仍由本地服务端独立校验。
        resp_obj = {"code": 0, "errorCode": "0", "message": "success",
                    "data": {"providerType": "geetest_v3", "clientInitParam": {"offline": True}}}
    elif path == "/sdk-api/auth/user/indulge/getInfo":
        # 本地 Developer 与 SDK 登录的成年模拟账号一致，避免空对象被判定需踢下线。
        resp_obj = {"code": 0, "errorCode": "0", "message": "success",
                    "data": {"adult": True, "age": 18, "playDuration": 0, "remainingTime": 86400}}
    elif "pass/user/" in path or path == '/sdk-api/auth/user/logout':
        resp_obj = sdk_authenticate(req_str, req_body, headers or {}, get_user_manager())
    else:
        resp_obj = {"code": 0, "errorCode": "0", "message": "success", "data": {}}
        
    return json.dumps(resp_obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", 200

def build_http_response(body_bytes: bytes, content_type: str = "application/json; charset=utf-8", status_code: int = 200, status_text: str = "OK") -> bytes:
    header = (
        f"HTTP/1.1 {status_code} {status_text}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body_bytes)}\r\n"
        f"Connection: keep-alive\r\n"
        f"Server: AetherGazerDevServer/1.0\r\n"
        f"Access-Control-Allow-Origin: *\r\n"
        f"\r\n"
    ).encode("ascii")
    return header + body_bytes

async def handle_http_request(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, first_line_bytes: bytes):
    try:
        first_line = first_line_bytes.decode("latin1").strip()
    except Exception:
        first_line = ""

    if not first_line:
        return

    content_length = 0
    headers = {}
    while True:
        line_bytes = await reader.readline()
        if not line_bytes or line_bytes in (b"\r\n", b"\n"):
            break
        line = line_bytes.decode("latin1", errors="ignore").strip()
        if ':' in line:
            key, value = line.split(':', 1)
            headers[key.lower()] = value.strip()
        if line.lower().startswith("content-length:"):
            try:
                content_length = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass

    req_body = b""
    is_gm = first_line.split(' ')[1].split('?')[0].startswith('/gm')
    if is_gm and (content_length < 0 or content_length > 1024 * 1024):
        error = json.dumps({'error': '请求体超过限制'}, ensure_ascii=False).encode('utf-8')
        writer.write(build_http_response(error, status_code=413, status_text='Payload Too Large').replace(b'Access-Control-Allow-Origin: *\r\n', b''))
        await writer.drain()
        return
    if first_line.split(' ')[1].split('?')[0].startswith('/photos/') and (content_length < 0 or content_length > 8 * 1024 * 1024):
        writer.write(build_http_response(b'Photo exceeds 8 MiB', status_code=413, status_text='Payload Too Large'))
        await writer.drain()
        return
    if content_length > 0:
        req_body = await reader.readexactly(content_length)

    logged_line = first_line.split('?')[0] if '/mix-sdk-api/pass/oss/' in first_line else first_line
    print(f"[HTTP 请求] {logged_line} (消息体 {len(req_body)} 字节)")
    path = first_line.split(' ')[1].split('?')[0]
    if not is_gm and ('/hotfix/' in path or path.endswith(('.bytes', '.ys'))):
        from .hotfix import hotfix_http_response
        # 本地已发布资源先于原有远端分支处理, 保持 HEAD 和续传语义.
        filename = Path(path).name
        from .hotfix_channel import require_hotfix
        try:
            require_hotfix()
        except (OSError, ValueError, KeyError, TypeError):
            writer.write(hotfix_http_response(first_line.split(' ')[0], filename))
            await writer.drain()
            return
        from .hotfix_channel import published_bundle
        if not path.endswith('.ys') or published_bundle(filename) is not None:
            method = first_line.split(' ')[0]
            response = hotfix_http_response(method, filename, headers.get('range', ''), headers.get('if-range', ''))
            writer.write(response)
            await writer.drain()
            from .hotfix_channel import record_transfer
            head, sent_body = response.split(b'\r\n\r\n', 1)
            record_transfer(filename, method, int(head.split(b' ', 2)[1]), len(sent_body))
            return
    from .photo_upload import photo_http_response
    photo = photo_http_response(first_line, req_body, headers, get_user_manager())
    if photo is not None:
        resp_body, content_type, status = photo
        full_resp = build_http_response(resp_body, content_type, status,
            {200: 'OK', 400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found', 405: 'Method Not Allowed', 413: 'Payload Too Large'}.get(status, 'Error'))
        full_resp = full_resp.replace(b'Access-Control-Allow-Origin: *\r\n', b'Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n')
        if first_line.startswith('HEAD '):
            full_resp = full_resp.split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n'
        writer.write(full_resp)
        await writer.drain()
        return
    remote = remote_resource_url(Path(path).name) if '/hotfix/' in path and path.endswith('.ys') else None
    if remote:
        from .hotfix_channel import require_hotfix
        require_hotfix()
        await stream_remote_resource(Path(path).name, writer, headers.get('range', ''))
        return
    elif path == '/gm' or path.startswith('/gm/'):
        from .gm_admin import gm_response
        resp_body, content_type, status = gm_response(first_line, req_body, headers,
            writer.get_extra_info('peername'), sync_online_account, sync_announcements,
            {s.user_id for s in CLIENT_SESSIONS.values() if s.user_id})
        full_resp = build_http_response(resp_body, content_type, status,
            {200: 'OK', 400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found', 405: 'Method Not Allowed', 415: 'Unsupported Media Type'}.get(status, 'Error'))
        full_resp = full_resp.replace(b'Access-Control-Allow-Origin: *\r\n', b'Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n')
    else:
        resp_body, content_type, status = route_http_response(first_line, req_body, headers)
        status_text = {200: 'OK', 404: 'Not Found'}.get(status, 'Error')
        full_resp = build_http_response(resp_body, content_type, status, status_text)
    writer.write(full_resp)
    await writer.drain()

async def handle_proxy_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ssl_ctx: ssl.SSLContext):
    peer = writer.get_extra_info("peername")
    try:
        first_line_bytes = await reader.readline()
        if not first_line_bytes:
            return
        first_line = first_line_bytes.decode("latin1", errors="ignore").strip()

        if first_line.startswith("CONNECT "):
            authority = first_line.split(' ')[1]
            while True:
                h = await reader.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break

            if is_resource_cdn(authority):
                await tunnel_resource_cdn(authority, reader, writer)
                return

            if ssl_ctx is None:
                writer.write(build_http_response(b'', status_code=403, status_text='Forbidden'))
                await writer.drain()
                return

            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()

            loop = asyncio.get_running_loop()
            protocol = writer.transport.get_protocol()
            new_transport = await loop.start_tls(writer.transport, protocol, ssl_ctx, server_side=True)
            writer._transport = new_transport

            while True:
                inner_line = await reader.readline()
                if not inner_line:
                    break
                await handle_http_request(reader, writer, inner_line)
        else:
            await handle_http_request(reader, writer, first_line_bytes)
            while True:
                next_line = await reader.readline()
                if not next_line:
                    break
                await handle_http_request(reader, writer, next_line)
    except (asyncio.IncompleteReadError, ConnectionResetError):
        pass
    except Exception as e:
        print(f"[HTTP／代理错误] {peer}: {e}")
    finally:
        session = CLIENT_SESSIONS.get(writer)
        if session:
            session.close()
        CLIENT_SESSIONS.pop(writer, None)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

async def handle_direct_https(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    peer = writer.get_extra_info("peername")
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            await handle_http_request(reader, writer, line)
    except (asyncio.IncompleteReadError, ConnectionResetError):
        pass
    except Exception as e:
        print(f"[HTTPS 错误] {peer}: {e}")
    finally:
        session = CLIENT_SESSIONS.get(writer)
        if session:
            session.close()
        CLIENT_SESSIONS.pop(writer, None)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

async def _delayed_send(session: Optional[ClientSession], writer: asyncio.StreamWriter, frame: bytes, delay: float):
    """按推送配置指定的延迟向当前连接发送响应帧。"""
    try:
        await asyncio.sleep(delay)
        if session and session.closed:
            return
        writer.write(frame)
        await writer.drain()
        # Only log sizable frames - the many small interaction acknowledgement
        # frames (sc_32055 etc.) would otherwise flood the console.
        if len(frame) >= 512:
            print(f"[服务端延迟推送] 延迟 {delay} 秒后已推送帧（{len(frame)} 字节）")
    except asyncio.CancelledError:
        pass
    except Exception:
        pass

async def handle_tcp_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """按客户端 Protocol.Pack 的 uint32 小端长度读取连续请求，响应使用 YSTcp 格式。"""
    peer = writer.get_extra_info("peername")
    print(f"[TCP 连接] 新游戏客户端已连接，地址： {peer}")
    session = ClientSession(writer, peer)
    CLIENT_SESSIONS[writer] = session
    try:
        while True:
            size_bytes = await reader.readexactly(4)
            packet_size = struct.unpack("<I", size_bytes)[0]
            if packet_size < 3 or packet_size > 65535:
                print(f"[TCP 错误] 无效的数据包长度 ({packet_size}) 来自 {peer}, 关闭连接。")
                break
            payload = await reader.readexactly(packet_size)
            if payload[0] in (7, 8):
                # 游戏协议：[flag u8][cmd u32 LE][index u16 LE][ack u16 LE][protobuf]。
                resp = handle_tcp_message(2048, 0, 0, payload[1:], writer=writer, session=session)
            else:
                flag, opcode, rpc_id, body = unpack_packet_payload(payload)
                print(f"[TCP 原生消息] 标志={flag} 操作码={opcode} RPC={rpc_id} 字节数={len(body)}")
                resp = handle_tcp_message(opcode, flag, rpc_id, body, writer=writer, session=session)
            if resp is not None:
                writer.write(resp)
                await writer.drain()
    except asyncio.IncompleteReadError:
        print(f"[TCP 断开] 客户端 {peer} 已断开连接（EOF）。")
    except Exception as e:
        print(f"[TCP 错误] 客户端 {peer}：{e}")
    finally:
        try:
            _release_cooperation(session)
        except Exception as error:
            print(f'[协作房间断开失败] {error}')
        try:
            online_disconnect(session)
        except Exception:
            pass
        if session.user_id and session.user_data and 'local_guild' in session.user_data:
            try:
                manager = get_user_manager()
                account = manager.read_social_user(session.user_id)
                if account and isinstance(account.get('local_guild'), dict):
                    account['local_guild']['offline_at'] = int(time.time())
                    manager.save_guild_accounts([account])
            except (ValueError, OSError):
                print('[公会] 未能记录离线时间')
        session.close()
        CLIENT_SESSIONS.pop(writer, None)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

def _self_test():
    test_body = b"normal payload"
    p1 = pack_packet(100, test_body, flag=0)
    p1_size = struct.unpack("<H", p1[:2])[0]
    assert p1_size == 3 + len(test_body)
    f1, op1, rpc1, b1 = unpack_packet_payload(p1[2:])
    assert f1 == 0 and op1 == 100 and rpc1 == 0 and b1 == test_body

    p2 = pack_packet(102, test_body, flag=1, rpc_id=999)
    p2_size = struct.unpack("<H", p2[:2])[0]
    assert p2_size == 7 + len(test_body)
    f2, op2, rpc2, b2 = unpack_packet_payload(p2[2:])
    assert f2 == 1 and op2 == 102 and rpc2 == 999 and b2 == test_body

    c_time = 1712345678901
    ping_payload = b"\x08" + encode_varint(c_time)
    assert decode_ping(ping_payload) == c_time
    pong_resp = handle_tcp_message(100, 0, 0, ping_payload)
    assert pong_resp is not None

    # 未认证请求不得获得默认账号的游戏存档。
    for command in (10038, 10042):
        response = handle_tcp_message(2048, 0, 0, struct.pack("<IHH", command, 1, 0))
        _, reply, _, _, payload = unpack_ystcp(response[2:])
        assert reply == command + 1 and decode_message(reply, payload, 'sc')['result'] != 0

    # Test getAgeTip HTTP route returns string data
    age_tip_bytes, _, status = route_http_response(
        "GET /mix-sdk-api/pass/game/channelext/getAgeTip HTTP/1.1")
    assert status == 200
    age_tip_obj = json.loads(age_tip_bytes.decode("utf-8"))
    assert age_tip_obj["code"] == 0 and isinstance(age_tip_obj["data"], str)

    print("[自检] ET、YSTcp 和 Tolua ProtoBridge 自检通过。")

async def main():
    """启动全部监听后接入本机游戏采集，停服时完成采集收尾并关闭监听。"""
    # 1. 环境与依赖自检
    is_ok, issues = validate_environment()
    for issue in issues:
        print(issue)
    if not is_ok:
        print("\n[服务端致命错误] 环境检查未通过，服务已终止启动。请根据上述提示修正后重试。")
        sys.exit(1)

    # 2. 协议与编解码自测
    _self_test()

    # 2.1 登记已实现的 CS 指令，使覆盖报告能区分业务实现与兜底应答。
    protocol_coverage.record_implemented(protocol_coverage.dispatch_commands())
    try:
        report_path = protocol_coverage.write_report()
        print(f"[服务端] 协议覆盖报告已更新：{report_path}")
    except OSError as e:
        print(f"[服务端] 协议覆盖报告写入失败（不影响运行）：{e}")

    # 3. 加载 HTTPS 证书
    ssl_ctx = None
    if ENABLE_HTTPS:
        try:
            ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ssl_ctx.load_cert_chain(certfile=str(CERT_FILE), keyfile=str(KEY_FILE))
        except Exception as e:
            print(f"\n[服务端致命错误] 加载 HTTPS 证书失败 ({CERT_FILE}): {e}")
            print("请执行 pwsh -File rescouces/scripts/gen_cert.ps1 生成旧模式证书。")
            sys.exit(1)

    # 4. 启动 HTTP / CONNECT 代理服务
    try:
        proxy_server = await asyncio.start_server(
            lambda r, w: handle_proxy_client(r, w, ssl_ctx),
            HOST,
            HTTP_PROXY_PORT
        )
        print(f"[服务端] HTTP/CONNECT 代理正在监听 {HOST}:{HTTP_PROXY_PORT}")
    except OSError as e:
        print(f"\n[服务端致命错误] 无法绑定 HTTP 代理端口 {HOST}:{HTTP_PROXY_PORT}: {e}")
        print("可能原因: 端口已被其他进程占用 (如 Fiddler, Charles 或系统其他代理)。")
        print("解决方式: 请关闭冲突程序，或在 config.py 中修改 HTTP_PROXY_PORT。\n")
        sys.exit(1)

    # 5. 启动直连 HTTPS 网关（用于 hosts 重定向模式）
    https_server = None
    if ENABLE_HTTPS:
        try:
            https_server = await asyncio.start_server(handle_direct_https, HOST, HTTPS_DIRECT_PORT, ssl=ssl_ctx)
            print(f"[服务端] 直连 HTTPS 网关正在监听 {HOST}:{HTTPS_DIRECT_PORT}")
        except OSError as e:
            print(f"[服务端致命错误] 无法绑定直连 HTTPS 端口 {HOST}:{HTTPS_DIRECT_PORT}: {e}")
            sys.exit(1)

    # 6. 启动游戏 TCP 网关
    try:
        tcp_server = await asyncio.start_server(
            handle_tcp_client,
            HOST,
            TCP_GATEWAY_PORT
        )
        print(f"[服务端] 游戏 TCP 网关正在监听 {HOST}:{TCP_GATEWAY_PORT}")
    except OSError as e:
        print(f"\n[服务端致命错误] 无法绑定游戏 TCP 端口 {HOST}:{TCP_GATEWAY_PORT}: {e}")
        print("可能原因: 端口已被占用。请终止占用进程，或在 config.py 中修改 TCP_GATEWAY_PORT。\n")
        sys.exit(1)

    udp_transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: BattleUDP(handle_native_battle, tick_cooperation_battles, disconnect_cooperation_battle),
        local_addr=(HOST, TCP_GATEWAY_PORT))
    print(f"[服务端] 战斗 UDP 正在监听 {HOST}:{TCP_GATEWAY_PORT}")
    print("[服务端] 全部服务已就绪，等待连接……")

    tasks = [proxy_server.serve_forever(), tcp_server.serve_forever(), publish_scheduled_announcements()]
    if https_server:
        tasks.append(https_server.serve_forever())
    client_task = None
    if AUTO_LAUNCH_CLIENT:
        from .client_session import run_client
        client_task = asyncio.create_task(run_client())
    try:
        await asyncio.gather(*tasks)
    finally:
        if client_task is not None:
            client_task.cancel()
            await asyncio.gather(client_task, return_exceptions=True)
        udp_transport.close()
        proxy_server.close()
        tcp_server.close()
        if https_server is not None:
            https_server.close()
        await asyncio.gather(proxy_server.wait_closed(), tcp_server.wait_closed())
        if https_server is not None:
            await https_server.wait_closed()

if __name__ == "__main__":
    # 重定向日志同样使用 UTF-8，避免中文输出被系统代码页错误解码。
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    from .diagnostic_logging import install_log_capture
    install_log_capture(BASE_DIR)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[服务端] 收到关闭请求。")
