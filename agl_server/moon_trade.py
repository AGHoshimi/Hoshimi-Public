"""合匠月团的本机月饼委托，赠送凭据与消耗保存在同一账号。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .friends import friend_book, friend_lists
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .local_social import local_users
from .moon_cake import MOON_CAKE, _catalog, _schedule, collect_moon_gift
from .server_clock import business_day
from .task_progress import advance_activity_task


@lru_cache(maxsize=1)
def _rules() -> dict:
    """从客户端读取每日发布、赠送和推荐列表的限制。"""
    return read_client_data("""(function()
        local cfg=require('GameSetting')
        return {release=cfg.activity_mid_autumn_entrust_release_limit.value[1],
            finish=cfg.activity_mid_autumn_entrust_finish_limit.value[1],
            size=cfg.activity_mid_autumn_entrust_list_num.value[1],
            interval=cfg.activity_mid_autumn_entrust_list_refresh_interval.value[1]}
    end)()""")


def _ledger(user: dict) -> dict:
    """委托编号只增不复用，已取消的委托不会因再次发布而复活。"""
    saved = user.get('moon_trade', {'serial': 0, 'refresh': 0, 'orders': [], 'given': []})
    if not isinstance(saved, dict) or any(type(saved.get(key)) is not int or not 0 <= saved[key] <= 0xffffffff
                                          for key in ('serial', 'refresh')):
        raise ValueError('月饼委托存档无效')
    cakes = _catalog()[1]
    running = 0
    for field in ('orders', 'given'):
        seen = set()
        if not isinstance(saved.get(field), list):
            raise ValueError('月饼委托列表无效')
        for entry in saved[field]:
            if not isinstance(entry, dict) or any(type(entry.get(key)) is not int or not 0 < entry[key] <= 0xffffffff
                                                  for key in ('entrust_id', 'timestamp', 'item_id')):
                raise ValueError('月饼委托记录无效')
            owner = user['uid'] if field == 'orders' else entry.get('user_id')
            if type(owner) is not int or not 0 < owner < 2**63 or entry['item_id'] not in cakes:
                raise ValueError('月饼委托归属无效')
            key = (owner, entry['entrust_id'])
            if key in seen:
                raise ValueError('月饼委托重复')
            seen.add(key)
            if field == 'orders':
                if entry['entrust_id'] > saved['serial'] or type(entry.get('received')) is not int or not 0 <= entry['received'] <= 0xffffffff:
                    raise ValueError('月饼领取记录无效')
                running += int(not entry['received'])
            elif owner == user['uid']:
                raise ValueError('不可赠送自己')
    if running > 1:
        raise ValueError('同时存在多条进行中的委托')
    return saved


def _records(user: dict, ledger: dict) -> tuple[dict, dict]:
    """按发布者和委托号匹配实际扣款记录，黑名单只限制新的赠送。"""
    book = friend_book()
    own = friend_lists(book, user)
    pending, receipts = {}, {}
    for peer in local_users(user):
        uid = peer['uid']
        if uid != user['uid'] and 'moon_trade' not in peer:
            continue
        record = ledger if uid == user['uid'] else _ledger(peer)
        for gift in record['given']:
            key = (gift['user_id'], gift['entrust_id'])
            if key in receipts:
                raise ValueError('重复赠送凭据')
            receipts[key] = (uid, gift['item_id'])
        if uid in own['blacklist'] or user['uid'] in friend_lists(book, peer)['blacklist']:
            continue
        for order in record['orders']:
            if not order['received']:
                pending[uid, order['entrust_id']] = order
    return pending, receipts


def _entry(order: dict, receipt: tuple | None) -> dict:
    """把发布信息与实际赠送者合并为委托推送。"""
    if receipt and receipt[1] != order['item_id']:
        raise ValueError('赠送物品与委托不匹配')
    return {'entrust_id': order['entrust_id'], 'timestamp': order['timestamp'], 'item_id': order['item_id'],
            'is_receive': int(bool(order['received'])), 'present_id': receipt[0] if receipt else 0}


def _counts(ledger: dict, now: int) -> tuple[int, int]:
    """客户端按实际领取次数限制发布，按提交次数限制赠送。"""
    day = business_day(now)
    return (sum(business_day(row['received']) == day for row in ledger['orders']),
            sum(business_day(row['timestamp']) == day for row in ledger['given']))


def moon_trade_data(user: dict) -> dict:
    """登录时从持久化的赠送凭据恢复在线或离线完成的委托。"""
    ledger = _ledger(user)
    receipts = _records(user, ledger)[1] if ledger['orders'] else {}
    orders = [_entry(row, receipts.get((user['uid'], row['entrust_id']))) for row in ledger['orders']]
    released, submitted = _counts(ledger, int(time.time()))
    return {'give_list': ledger['given'], 'entrust_list': orders,
            'today_entrust_num': released, 'today_present_num': submitted}


def _task(user: dict, command: int, total: int, today: int) -> bool:
    """发布计入当日任务，赠送同时更新当日和累计数量。"""
    from .gameplay_data import client_catalog
    condition = 16102 if command == 72008 else 16101
    tasks = user.setdefault('tasks', {})
    changed = False
    for task in client_catalog()['tasks']:
        if task['activity_id'] == 190046 and task['condition'] == condition:
            value = today if task['type'] == 3001 else total
            changed |= advance_activity_task(tasks, task['id'], min(task['need'], value))
    return changed


def moon_trade_request(user: dict, command: int, request: dict) -> tuple[dict, list, tuple | None]:
    """提交时重新检查委托，赠送入账后才允许通知发布者领取。"""
    active, tasks = _schedule(build_available_activities())
    if not active or request['activity_id'] != MOON_CAKE:
        raise ValueError('月饼委托未开放')
    now = int(time.time())
    ledger = _ledger(user)
    rules = _rules()
    cakes = _catalog()[1]
    released, submitted = _counts(ledger, now)
    result, pushes, notice = {'result': 0}, [], None
    if command == 72008:
        key = request['moon_cakes_id']
        if (key not in cakes or released >= rules['release'] or ledger['serial'] == 0xffffffff
                or any(not row['received'] for row in ledger['orders'])):
            raise ValueError('委托已发布、已达上限或目标无效')
        ledger['serial'] += 1
        order = {'entrust_id': ledger['serial'], 'timestamp': now, 'item_id': key, 'received': 0}
        ledger['orders'].append(order)
        pushes.append((72013, {'activity_id': MOON_CAKE, 'entrust': _entry(order, None)}))
    else:
        pending, receipts = _records(user, ledger)
        if command in (72014, 72020):
            if command == 72014:
                if now - ledger['refresh'] < rules['interval']:
                    raise ValueError('委托刷新过快')
                result['timestamp'] = ledger['refresh'] = now
            rows = [{'user_id': uid, 'entrust_id': key, 'timestamp': row['timestamp'], 'item_id': row['item_id']}
                    for (uid, key), row in pending.items() if uid != user['uid'] and (uid, key) not in receipts]
            rows.sort(key=lambda row: (-row['timestamp'], row['user_id']))
            result['recommend_list'] = rows[:rules['size']]
        elif command == 72010:
            uid, key = request['receive_id'], request['entrust_id']
            order = pending.get((uid, key))
            if uid == user['uid'] or submitted >= rules['finish']:
                raise ValueError('不可赠送自己或今日已达上限')
            if not order or (uid, key) in receipts:
                return {'result': 24201}, [], None
            cake = order['item_id']
            spend_items(user, [{'id': cakes[cake]['moon_cakes'], 'num': 1}])
            ledger['given'].append({'user_id': uid, 'entrust_id': key, 'timestamp': now, 'item_id': cake})
            notice = (uid, {'activity_id': MOON_CAKE, 'entrust': _entry(order, (user['uid'], cake))})
            pushes = inventory_pushes(user)
        else:
            key = (user['uid'], request['entrust_id'])
            order = pending[key]
            receipt = receipts.get(key)
            if command == 72016:
                if receipt:
                    raise ValueError('已完成的委托不能撤销')
                ledger['orders'].remove(order)
            else:
                if not receipt or receipt[1] != order['item_id'] or released >= rules['release']:
                    raise ValueError('委托未完成或已达领取上限')
                items = give_items(user, [{'id': cakes[order['item_id']]['moon_cakes'], 'num': 1}])
                collect_moon_gift(user, items)
                order['received'] = now
                result['item_list'] = items
                pushes = inventory_pushes(user)
    user['moon_trade'] = ledger
    if tasks and command in (72008, 72010) and _task(user, command, len(ledger['given']), submitted + 1):
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return result, pushes, notice
