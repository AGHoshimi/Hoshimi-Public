"""合匠月团的配方、月饼制作和收集奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .task_progress import advance_activity_task

MOON_CAKE = 192271


@lru_cache(maxsize=1)
def _catalog() -> tuple:
    """分别索引馅料、月饼和收集组，三者的配置编号存在重叠。"""
    data = read_client_data("""(function()
        local data={}
        for _,name in ipairs({'MoonCakeFillingCfg','MoonCakeCfg','MoonCakeGroupCfg'}) do
            local cfg=require(name)
            local rows={}
            for _,id in ipairs(cfg.get_id_list_by_activity[192271]) do
                table.insert(rows,cfg[id])
            end
            data[name]=rows
        end
        return data
    end)()""")
    return tuple({row['id']: row for row in data[name]}
                 for name in ('MoonCakeFillingCfg', 'MoonCakeCfg', 'MoonCakeGroupCfg'))


def _schedule(activities: list[dict]) -> tuple[bool, bool]:
    """校验中秋主活动与制作阶段，并独立判断制作任务是否开放。"""
    now = int(time.time())
    active = {row['activity_id']: row['template'] for row in activities
              if row['activity_id'] in (192273, MOON_CAKE, 190046) and row['state'] == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    return active.get(192273) == 227 and active.get(MOON_CAKE) == 232, active.get(190046) == 4


def _state(user: dict) -> dict:
    """分开恢复制作和收集记录，旧档未区分来源时沿用已制作配方。"""
    _, cakes, groups = _catalog()
    saved = user.get('moon_cake', {'made': 0, 'collected': [], 'claimed': []})
    if not isinstance(saved, dict):
        raise ValueError('月饼存档无效')
    if 'crafted' not in saved:
        saved = {**saved, 'crafted': saved.get('collected')}
    for field, catalog in (('collected', cakes), ('claimed', groups), ('crafted', cakes)):
        rows = saved.get(field)
        if (not isinstance(rows, list) or any(type(key) is not int or key not in catalog for key in rows)
                or len(set(rows)) != len(rows)):
            raise ValueError('月饼收集记录无效')
    collected = set(saved['collected'])
    if (not collected.issuperset(saved['crafted']) or type(saved.get('made')) is not int
            or not len(saved['crafted']) <= saved['made'] <= 0xffffffff):
        raise ValueError('月饼制作次数无效')
    if any(not collected.issuperset(groups[key]['collect_condition']) for key in saved['claimed']):
        raise ValueError('月饼收集奖励记录无效')
    return saved


def collect_moon_gift(user: dict, rewards: list[dict]) -> None:
    """开箱获得的月饼仅点亮图鉴，不增加亲手制作的次数和种类。"""
    if not _schedule(build_available_activities())[0]:
        return
    state = _state(user)
    items = {row['id'] for row in rewards}
    added = sorted(key for key, row in _catalog()[1].items()
                   if row['moon_cakes'] in items and key not in state['collected'])
    state['collected'] = state['collected'] + added
    user['moon_cake'] = state


def moon_cake_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """恢复第一阶段的图鉴、奖励、委托和赠送凭据。"""
    from .moon_trade import moon_trade_data
    if not _schedule(activities)[0]:
        return []
    try:
        state = _state(user)
        trade = moon_trade_data(user)
    except ValueError:
        return []
    return [(72001, {'activity_id': MOON_CAKE, 'moon_cakes_collect_list': state['collected'],
                     'moon_cakes_collect_reward_list': state['claimed'], **trade})]


def _tasks(user: dict, state: dict) -> bool:
    """用成功次数和制作过的配方种类分别更新任务，重复制作只增加次数。"""
    from .gameplay_data import client_catalog
    tasks = user.setdefault('tasks', {})
    values = {16103: state['made'], 16104: len(state['crafted'])}
    changed = False
    for task in client_catalog()['tasks']:
        if task['activity_id'] == 190046 and task['condition'] in values:
            value = min(values[task['condition']], task['need'])
            changed |= advance_activity_task(tasks, task['id'], value)
    return changed


def moon_cake_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按配方批量制馅、单次制饼或领取图鉴奖励，统一由请求副本提交。"""
    opened, task_open = _schedule(build_available_activities())
    if not opened or request['activity_id'] != MOON_CAKE:
        raise ValueError('月饼制作未开放')
    fillings, cakes, groups = _catalog()
    state = _state(user)
    changed = False
    sticker = False
    if command == 72002:
        filling = fillings[request['patties_id']]
        count = request['num']
        if not 0 < count <= 2_000_000_000:
            raise ValueError('馅料数量无效')
        spend_items(user, [{'id': key, 'num': num * count} for key, num in filling['recipe']])
        items = give_items(user, [{'id': filling['patties'], 'num': count}])
        result = {'result': 0, 'item_list': items}
    elif command == 72004:
        key = request['moon_cakes_id']
        cake = cakes[key]
        if request['qte'] not in (0, 1) or state['made'] == 0xffffffff:
            raise ValueError('月饼制作结果无效')
        spend_items(user, [{'id': fillings[cake['patties']]['patties'], 'num': 1}])
        result = {'result': 0, 'item_id': 0}
        if request['qte']:
            give_items(user, [{'id': cake['moon_cakes'], 'num': 1}])
            result['item_id'] = cake['moon_cakes']
            state['made'] += 1
            if key not in state['crafted']:
                state['crafted'] = [*state['crafted'], key]
            if key not in state['collected']:
                state['collected'].append(key)
            user['moon_cake'] = state
            changed = task_open and _tasks(user, state)
    else:
        key = request['group_id']
        group = groups[key]
        if key in state['claimed'] or not set(state['collected']).issuperset(group['collect_condition']):
            raise ValueError('图鉴未集齐或已领取')
        items = give_items(user, [{'id': item, 'num': num} for item, num in group['reward']])
        state['claimed'].append(key)
        sticker = any(item['id'] == 3029 for item in items)
        result = {'result': 0, 'item_list': items}
    pushes = inventory_pushes(user)
    if sticker:
        from .profile_likes import profile_snapshot
        pushes.append((32009, profile_snapshot(user)))
    if changed:
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return result, pushes
