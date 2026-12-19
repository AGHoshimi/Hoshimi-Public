"""目标修正者扭蛋的锁定、缺货、领取和到期邮件。"""

from functools import lru_cache
import random
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .communications import append_mail, check_mail_delivery
from .gameplay_protocol import read_client_data
from .skin_sign import grant_activity_rewards

_ACTIVITY = 242832


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从客户端读取角色池、目标数、抽取上限、缺货数量与单抽费用。"""
    return read_client_data("""(function()
        local settings=require('GameSetting')
        local function value(key) return settings['activity_optional_random_'..key].value end
        local cost=value('draw_item_num')[1]
        return {roles=value('role_list'),targets=value('target_num')[1],limit=value('draw_max_num')[1],
                target_lack=value('draw_target_lack')[1],other_lack=value('draw_other_lack')[1],
                coin=cost[1],amount=cost[2]}
    end)()""")


def _window(activities: list, now: int) -> tuple[bool, int]:
    """仅明确配置的截止时间可触发过期投递。"""
    for row in activities:
        if row['activity_id'] == _ACTIVITY and row['template'] == 283:
            end = row.get('stop_time', 0)
            return row['state'] == 1 and row.get('start_time', 0) <= now and (not end or now < end), end
    return False, 0


def _valid_ids(ids, pool: list) -> bool:
    """保留列表顺序，排除重复、非整数和池外编号。"""
    return (isinstance(ids, list) and len(ids) <= len(pool)
            and all(type(key) is int and key in pool for key in ids) and len(set(ids)) == len(ids))


def _state(user: dict) -> dict:
    """校验目标锁定、缺货与抽取的互斥关系及唯一领取来源。"""
    cfg = _rules()
    raw = user.get('norse_gift', {})
    if not isinstance(raw, dict):
        raise ValueError('扭蛋记录无效')
    page = dict(choose_list=[], draw_list=[], delete_list=[], result_role_id=0)
    page.update({key: raw[key] for key in page if key in raw})
    chosen, drawn, removed = page['choose_list'], page['draw_list'], page['delete_list']
    result = page['result_role_id']
    if (not all(_valid_ids(ids, cfg['roles']) for ids in (chosen, drawn, removed))
            or len(chosen) not in (0, cfg['targets']) or len(drawn) > cfg['limit']
            or drawn and not chosen or removed and not drawn
            or set(removed).intersection(chosen + drawn)
            or type(result) is not int or result and result not in drawn):
        raise ValueError('扭蛋历史记录冲突')
    return page


def norse_gift_pushes(user: dict, activities: list) -> list:
    """登录恢复扭蛋，结束后将未领角色随邮件和领取标记一起保存，邮箱满时留待重试。"""
    now = int(time.time())
    opened, end = _window(activities, now)
    saved = user.get('norse_gift')
    if not opened and not saved:
        return []
    try:
        page = _state(user)
        if opened:
            return [(65429, page)]
        if not end:
            end = saved.get('stop_time', 0)
        if type(end) is int and 0 < end <= now and page['draw_list'] and not page['result_role_id']:
            hero = random.choice(page['draw_list'])
            rewards = [{'id': hero, 'num': 1}]
            check_mail_delivery(user, rewards)
            append_mail(user, '扭蛋奖励补发', '活动已结束，未领取的修正者扭蛋已随信送达。', '深空之眼', rewards, now)
            saved['result_role_id'] = hero
    except ValueError:
        return []
    return []


def _draw(page: dict, cfg: dict) -> dict:
    """目标不会缺货，末抽仍未命中时从目标中选取，仅回传本次抽取和缺货增量。"""
    chosen, drawn, removed = page['choose_list'], page['draw_list'], page['delete_list']
    if not chosen or len(drawn) >= cfg['limit']:
        raise ValueError('目标尚未锁定或抽取已结束')
    available = [key for key in cfg['roles'] if key not in removed and key not in drawn]
    guarantee = len(drawn) + 1 == cfg['limit'] and not set(chosen).intersection(drawn)
    if not available:
        raise ValueError('扭蛋库存异常')
    hero = random.choice(chosen if guarantee else available)
    count = cfg['target_lack' if hero in chosen else 'other_lack']
    others = [key for key in available if key != hero and key not in chosen]
    deleted = random.sample(others, min(count, len(others)))
    drawn.append(hero)
    removed.extend(deleted)
    return {'result': 0, 'draw_list': [hero], 'delete_list': deleted}


def norse_gift_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """锁定一次目标，按抽扣费，任意一次抽取后可从储存柜中领取一名角色。"""
    opened, end = _window(build_available_activities(), int(time.time()))
    if request['activity_id'] != _ACTIVITY or not opened:
        raise ValueError('扭蛋活动未开放')
    cfg, page = _rules(), _state(user)
    if page['result_role_id']:
        raise ValueError('扭蛋已领取')
    response = {'result': 0}
    if command == 65430:
        ids = request.get('choose_list', [])
        if page['choose_list'] or not _valid_ids(ids, cfg['roles']) or len(ids) != cfg['targets']:
            raise ValueError('扭蛋目标无效或已锁定')
        page['choose_list'] = list(ids)
    elif command == 65432:
        spend_items(user, [{'id': cfg['coin'], 'num': cfg['amount']}])
        response = _draw(page, cfg)
    elif command == 65434:
        hero = request['role_id']
        if hero not in page['draw_list']:
            raise ValueError('角色不在扭蛋储存柜中')
        response['item_list'] = grant_activity_rewards(user, [(hero, 1)])
        page['result_role_id'] = hero
    else:
        raise ValueError('未知扭蛋请求')
    saved = user.setdefault('norse_gift', {})
    saved.update(page)
    if end:
        saved['stop_time'] = end
    return response, [] if command == 65430 else inventory_pushes(user)
