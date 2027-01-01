"""谧光叙录、远村异闻和经典自走棋的本地账号最高成绩排行榜。"""

from copy import deepcopy
import zlib

from .gameplay_protocol import encode_message, read_client_data
from .friends import friend_book, friend_lists
from .local_social import _local_account_ids, public_profile, visible_player
from .resident_autochess_pvp import classic_best_record
from .resident_data import resident_state
from .user_storage import get_user_manager

HODUR_RANK_ACTIVITY = 3941201
PINBALL_RANK_ACTIVITY = 3840901
CLASSIC_RANK_ACTIVITY = 3740701
RESIDENT_RANK_ACTIVITIES = (HODUR_RANK_ACTIVITY, PINBALL_RANK_ACTIVITY, CLASSIC_RANK_ACTIVITY)


def save_hodur_best(user: dict, row: dict, affixes: list) -> None:
    """保存单条实际路线最高总分的队伍和模块，不拼凑不同轮次的各boss最高分。"""
    state = resident_state(user)
    score = sum(b['score'] for b in row['challenge_boss_list'])
    if score <= state.get('hodur_best', {}).get('score', 0):
        return
    from .resident_hodur_battle import hodur_trial_rules
    rules = hodur_trial_rules()
    trials = set(rules['normal'] + rules['locked'])
    heroes = []
    for hp in row['challenge_hero_stage_info']:
        item = hp['hero_id']
        if item in trials:
            cfg = read_client_data(f"require('HeroStandardSystemCfg')[{int(item)}]")
            heroes.append({'hero_id': cfg['hero_id'], 'skin_id': cfg['skin_id']})
        else:
            owned = next((h for h in user.get('heroes', []) if h['id'] == item), {})
            heroes.append({'hero_id': item, 'skin_id': owned.get('using_skin', 0) or item})
    state['hodur_best'] = {'score': score, 'heroes': heroes, 'affixes': deepcopy(affixes)}


def classic_rank_team(user: dict, request: dict) -> dict:
    """只允许查看经典榜内可见玩家的上榜原局。"""
    if request['activity_id'] != CLASSIC_RANK_ACTIVITY:
        raise ValueError('经典自走棋排行榜活动编号不匹配')
    uid = request['user_id']
    target = user if uid == user['uid'] else visible_player(user, uid)
    record = classic_best_record(target)
    if record is None:
        raise ValueError('玩家没有经典自走棋上榜记录')
    return {'result': 0, 'record': record}


def rank_accounts(user: dict, classic: bool):
    """逐个只读加载候选玩家，经典榜和阵容详情应用相同的双向黑名单。"""
    yield user
    manager = get_user_manager()
    book = friend_book() if classic else None
    hidden = friend_lists(book, user)['blacklist'] if classic else {}
    for uid in _local_account_ids():
        if uid == user['uid'] or uid in hidden:
            continue
        target = manager.read_social_user(uid)
        if target and (not classic or user['uid'] not in friend_lists(book, target)['blacklist']):
            yield target


def hodur_rank_request(user: dict, command: int, request: dict) -> dict:
    """共享本地榜的排序, 本人排名与分页版本. 单人公会只投影本人战绩."""
    activity = request['activity_id']
    if command == 33302 and (activity not in RESIDENT_RANK_ACTIVITIES or request['children_id']):
        return dict(result=5)
    if activity not in RESIDENT_RANK_ACTIVITIES:
        raise ValueError('常驻排行榜活动编号不匹配')
    if command == 69004 and (request['children_id'] != 0 or not 1 <= request['start'] <= request['stop'] <= 300):
        raise ValueError('常驻排行榜分页无效')
    classic = activity == CLASSIC_RANK_ACTIVITY
    rows = []
    from .guild_members import guild_members
    accounts = guild_members(user) if command == 33302 else rank_accounts(user, classic)
    for account in accounts:
        if classic:
            record = classic_best_record(account)
            if not record:
                continue
            score, affixes, teams = record['point'], [], []
            portrait = public_profile(account)['icon']
        else:
            state = account.get('resident', {})
            best = (state.get('hodur_best', {}) if activity == HODUR_RANK_ACTIVITY else
                    {'score': state.get('pinball', {}).get('challenge_score', 0), 'affixes': [], 'heroes': []})
            if not best.get('score', 0):
                continue
            score, affixes = best['score'], best['affixes']
            teams = [{'stage_id': 0, 'team_info_list': [{'index': 1, 'hero_info_list': best['heroes']}]}]
            portrait = account.get('icon', 1084)
        rows.append({'user_id': account['uid'], 'score': score, 'difficulty': len(affixes), 'rank': 0,
            'nick': account.get('nick', account['account']), 'portrait': portrait,
            'frame': account.get('icon_frame', 2001), 'timestamp': 0, 'stage_team_list': teams,
            'extra_info': [{'key': i, 'value': value} for i, value in enumerate(affixes, 1)],
            'static_info': {'clear_time': 0, 'hit_num': 0}})
    rows.sort(key=lambda r: (-r['score'], r['user_id']))
    for rank, row in enumerate(rows, 1):
        row['rank'] = rank
    if command == 33302:
        return dict(result=0, rank_list=rows)
    own = next((r for r in rows if r['user_id'] == user['uid']),
        {'user_id': user['uid'], 'score': 0, 'difficulty': 0, 'rank': 0, 'nick': user.get('nick', user['account']),
         'portrait': public_profile(user)['icon'] if classic else user.get('icon', 1084),
         'frame': user.get('icon_frame', 2001), 'timestamp': 0,
         'stage_team_list': [], 'extra_info': [], 'static_info': {'clear_time': 0, 'hit_num': 0}})
    if command == 69006:
        return {'result': 0, 'children_rank_list': [{'children_id': 0, 'my_rank': own, 'total': len(rows)}]}
    result = {'result': 0, 'rank_list': rows, 'my_rank': own, 'total': len(rows)}
    result['version'] = zlib.crc32(encode_message(69005, result)) or 1
    result['rank_list'] = rows[request['start']-1:request['stop']]
    return result
