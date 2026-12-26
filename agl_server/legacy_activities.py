"""旧版小游戏和塔罗签到的成绩, 升级及已配置奖励."""

import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .item_catalog import give_items
from .resident_catalog import resident_config, resident_rows
from .server_clock import business_day
from .sign_progress import _divine_sign

LEGACY_ACTIVITY_COMMANDS = {65436, 79412, 79414, 83210, 83212, 86004}


def _open(activities: list, now: int) -> dict:
    """按单次请求的时间核对主活动和子活动窗口."""
    return {a['activity_id']: a['template'] for a in activities
            if a['state'] == 1 and a.get('start_time', 0) <= now < a.get('stop_time', 2**32)}


def _missions(user: dict, opened: dict) -> dict | None:
    """仅恢复存档中有唯一关卡编号和对应活动的旧版成绩页."""
    page = user.get('legacy_missions')
    if not isinstance(page, dict) or type(page.get('activity_id')) is not int or page['activity_id'] not in opened:
        return None
    rows = page.get('mission_info_list')
    if not isinstance(rows, list):
        return None
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or any(type(row.get(k)) is not int for k in ('pass_mission_id', 'score', 'star')):
            return None
        stage = row['pass_mission_id']
        if not 0 < stage < 2**32 or stage in seen or not 0 <= row['score'] < 2**32 or not 0 <= row['star'] <= 3:
            return None
        seen.add(stage)
    return page


def _marbles(user: dict, opened: dict) -> dict | None:
    """涅白造像共用一个主活动进度, 仅初始化已开放分区的可操作角色."""
    if opened.get(303481) != 348:
        return None
    page = user.get('marbles', dict(activity_id=303481, monster_illustrations=[], stage_list=[], role_list=[]))
    if (not isinstance(page, dict) or page.get('activity_id') != 303481
            or not all(isinstance(page.get(k), list) for k in ('monster_illustrations', 'stage_list', 'role_list'))):
        return None
    if any(type(i) is not int or not 0 < i < 2**32 for i in page['monster_illustrations']):
        return None
    roles = {r['id']: r for r in resident_rows('PinballPlayerCfg') if r['type'] == 1 and r['activity_id'] in (303491, 303492)}
    stages = {r['id']: r for r in resident_rows('PinballStageCfg') if r['activity_id'] in (303491, 303492)}
    for key, catalog in (('role_list', roles), ('stage_list', stages)):
        seen = set()
        for row in page[key]:
            if (not isinstance(row, dict) or type(row.get('id')) is not int
                    or row['id'] not in catalog or row['id'] in seen):
                return None
            seen.add(row['id'])
            cfg = catalog[row['id']]
            if key == 'role_list':
                if type(row.get('grade')) is not int or not 1 <= row['grade'] <= cfg['max_grade']:
                    return None
            elif not isinstance(row.get('target_list'), list) or any(i not in cfg['target_list'] for i in row['target_list']):
                return None
    selected = {r['id'] for r in page['role_list']}
    new_roles = [dict(id=i, grade=1) for i, cfg in roles.items() if i not in selected and opened.get(cfg['activity_id']) == 349]
    return dict(page, role_list=page['role_list'] + new_roles)


def legacy_activity_pushes(user: dict, activities: list) -> list:
    """登录只下发本期有效快照."""
    opened = _open(activities, int(time.time()))
    return [(cmd, page) for cmd, page in ((65439, _missions(user, opened)), (79411, _marbles(user, opened))) if page]


def _marbles_request(user: dict, command: int, request: dict, opened: dict) -> tuple:
    """角色逐级扣费, 通关奖励区分首次, 重复和新增目标."""
    page = _marbles(user, opened)
    if not page:
        return dict(result=12000), [], []
    upgrade = command == 79412
    cfg = resident_config('PinballPlayerCfg', request['role_id']) if upgrade else resident_config('PinballStageCfg', request['stage_id'])
    section = cfg['activity_id']
    if section not in (303491, 303492) or request['activity_id'] not in (303481, section) or opened.get(section) != 349:
        return dict(result=12000), [], []
    if upgrade:
        role = next((r for r in page['role_list'] if r['id'] == cfg['id']), None)
        if not role or request['grade'] != role['grade'] or role['grade'] >= cfg['max_grade']:
            return dict(result=5), [], []
        item, amount = cfg['upgrade_cost_list'][role['grade'] - 1]
        spend_items(user, [dict(id=item, num=amount)])
        role['grade'] += 1
        response = dict(result=0, role_id=role['id'], new_grade=role['grade'])
    else:
        completed = {r['id']: r for r in page['stage_list']}
        if cfg['pre_stage'] and cfg['pre_stage'] not in completed:
            return dict(result=5), [], []
        won, hp, rounds = request['is_success'], request['heap'], request['stage_round']
        if won not in (0, 1) or hp > 100 or won and (not hp or not rounds):
            return dict(result=5), [], []
        if not won:
            return dict(result=0), [], []
        row = completed.get(cfg['id'])
        pairs = list(cfg['repetition_reward'] if row else cfg['first_reward'])
        if row is None:
            row = dict(id=cfg['id'], target_list=[])
            page['stage_list'].append(row)
        for target, reward in zip(cfg['target_list'], cfg['condition_reward'], strict=True):
            condition = resident_config('ConditionCfg', target)
            kind, args = condition['type'], condition['params']
            hit = kind == 11604 or kind == 11602 and hp > args[1] or kind == 11603 and rounds <= args[1]
            if args[0] == cfg['id'] and hit and target not in row['target_list']:
                row['target_list'].append(target)
                pairs.append(reward)
        new = [i for i in cfg['monster_list'] if i not in page['monster_illustrations']]
        page['monster_illustrations'].extend(new)
        items = give_items(user, [dict(id=i, num=n) for i, n in pairs])
        response = dict(result=0, new_illustrations=new, reward_list=items)
    user['marbles'] = page
    return response, [], [(79411, page), *inventory_pushes(user)]


def _tarot(user: dict, command: int, request: dict, now: int) -> tuple:
    """只消费本业务日已配好奖励的牌面, 确认展示只移除展示标记."""
    state = user.get('sign', {})
    page = _divine_sign(state)
    if not page or page['activity_id'] != request['activity_id']:
        return dict(result=12000), [], []
    if command == 83212:
        if not page.get('is_show_card'):
            return dict(result=5), [], []
        page['is_show_card'] = False
        return dict(result=0), [], [(83215, dict(divine_sign_info=page))]
    index = request['index']
    cards = page.get('card_id_list', [])
    offer = state.get('divine_offer')
    day = business_day(now)
    if (not 1 <= index <= len(cards) or not cards[index-1] or page.get('is_show_card')
            or business_day(page.get('last_sign_sec', 0)) >= day or not isinstance(offer, dict)
            or offer.get('day') != day or offer.get('card_id') != cards[index-1]):
        return dict(result=5), [], []
    counters = ('acc_sign_cnt', 'monthly_sign_cnt', 'cycle_sign_cnt')
    if any(page.get(key, 0) == 0xffffffff for key in counters):
        raise ValueError('塔罗签到次数溢出')
    items = offer.get('reward_list')
    if not isinstance(items, list) or any(not isinstance(r, dict) or 'id' not in r or 'num' not in r for r in items):
        raise ValueError('塔罗签到奖励无效')
    rewards = give_items(user, items)
    for key in counters:
        page[key] = page.get(key, 0) + 1
    page.setdefault('index_list', []).append(index)
    page.update(last_sign_sec=now, is_show_card=True)
    del state['divine_offer']
    return dict(result=0, reward_list=rewards, timestamp=now), [], [(83215, dict(divine_sign_info=page)), *inventory_pushes(user)]


def _blister_reward(user: dict, request: dict, opened: dict) -> tuple:
    """检查旧版单关奖励的归属和领取标记, 禁止将累计任务奖励再次发放."""
    aid, stage = request['activity_id'], request['stage_id']
    response = dict(result=5, activity_id=aid)
    cfg = resident_config('ActivityBubbleCfg', stage)
    section = cfg['activity_id']
    parent = {283101: 283091, 283102: 283091, 3531001: 3530901, 3531002: 3530901}.get(section)
    if aid not in (parent, section) or opened.get(parent) != 309 or opened.get(section) != 310:
        response['result'] = 12000
        return response, [], []
    saved = user.get('resident', {}).get('sidegames', {}).get('blister', {})
    if (saved.get('activity_id', 283091) != parent or stage not in {int(i) for i in saved.get('finish_list', [])}
            or stage in {int(i) for i in saved.get('reward_list', [])} or not cfg.get('reward_item_list')):
        return response, [], []
    items = give_items(user, [dict(id=i, num=n) for i, n in cfg['reward_item_list']])
    saved.setdefault('reward_list', []).append(stage)
    response.update(result=0, reward_list=items)
    return response, [], inventory_pushes(user)


def legacy_activity_request(user: dict, command: int, request: dict) -> tuple:
    """按实际活动窗口处理旧客户端上报, 无关卡定义时仅更新已记录的最高成绩."""
    now = int(time.time())
    if command in (83210, 83212):
        return _tarot(user, command, request, now)
    opened = _open(build_available_activities(), now)
    if command == 86004:
        return _blister_reward(user, request, opened)
    if command in (79412, 79414):
        return _marbles_request(user, command, request, opened)
    page = _missions(user, opened)
    if not page:
        return dict(result=12000), [], []
    row = next((r for r in page['mission_info_list'] if r['pass_mission_id'] == request['mission_id']), None)
    if not row or request['star'] > 3:
        return dict(result=5), [], []
    for key in ('score', 'star'):
        row[key] = max(row[key], request[key])
    return dict(result=0), [], [(65439, page)]
