"""角色预热的分期线索、道具消耗和收集任务。"""

from functools import lru_cache
import secrets
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .task_progress import advance_activity_task


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按线索池绑定消耗道具、收集任务和各线索最后一级的份数。"""
    rows = read_client_data("""(function()
        local pools=require('HeroCluePoolCfg')
        local clues=require('HeroClueCfg')
        local activities=require('ActivityCfg')
        local result={}
        for _,id in ipairs(pools.all) do
            local pool=pools[id]
            local tasks=activities[pool.activity_id].sub_activity_list[2]
            local rows={}
            for _,key in ipairs(clues.all) do
                local row=clues[key]
                if row.clue_pool==id then
                    table.insert(rows,{id=key,limit=row.level[#row.level]})
                end
            end
            table.insert(result,{id=id,activity=pool.activity_id,item=pool.item_id,tasks=tasks,clues=rows})
        end
        return result
    end)()""")
    return {row['id']: row for row in rows}


def _open(row: dict, now: int) -> bool:
    """活动及任务均以当前排期为准。"""
    return row['state'] == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)


def _counts(user: dict, pool: dict) -> dict[int, int]:
    """只取本池线索，拒绝异常份数，避免损坏的记录重复发奖。"""
    saved = user.get('hero_clues', {})
    if not isinstance(saved, dict):
        raise ValueError('线索存档无效')
    counts = {}
    for clue in pool['clues']:
        key = clue['id']
        count = saved.get(str(key), 0)
        if type(count) is not int or not 0 <= count <= clue['limit']:
            raise ValueError('线索数量无效')
        counts[key] = count
    return counts


def hero_clue_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按活动分开恢复已发现的线索及份数。"""
    now = int(time.time())
    result = []
    for row in activities:
        if row['template'] != 245 or not _open(row, now):
            continue
        for pool in _catalog().values():
            if row['activity_id'] != pool['activity']:
                continue
            try:
                counts = _counts(user, pool)
            except ValueError:
                continue
            clues = [{'id': key, 'num': num} for key, num in counts.items() if num]
            result.append((72201, {'activity_id': pool['activity'], 'clue_list': clues}))
    return result


def _update_tasks(user: dict, pool: dict, counts: dict) -> bool:
    """按达到指定份数的不同线索数量更新本期收集任务。"""
    from .gameplay_data import client_catalog
    tasks = user.setdefault('tasks', {})
    changed = False
    for task in client_catalog()['tasks']:
        if task['activity_id'] == pool['tasks'] and task['condition'] == 17001:
            target = task['additional_parameter'][0]
            value = sum(num >= target for num in counts.values())
            changed |= advance_activity_task(tasks, task['id'], min(task['need'], value))
    return changed


def hero_clue_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """单抽消耗本期道具，排除满级线索，库存和收集任务随抽取一起提交。"""
    from .gameplay_data import task_data
    pool = _catalog().get(request['clue_pool_id'])
    if not pool or request['open_num'] != 1:
        raise ValueError('线索池或数量无效')
    now = int(time.time())
    activities = {row['activity_id']: row for row in build_available_activities() if _open(row, now)}
    if activities.get(pool['activity'], {}).get('template') != 245:
        raise ValueError('线索活动未开放')
    counts = _counts(user, pool)
    remaining = [row['id'] for row in pool['clues'] if counts[row['id']] < row['limit']]
    if not remaining:
        raise ValueError('线索已集齐')
    spend_items(user, [{'id': pool['item'], 'num': 1}])
    key = secrets.choice(remaining)
    counts[key] += 1
    user.setdefault('hero_clues', {})[str(key)] = counts[key]
    pushes = inventory_pushes(user)
    if pool['tasks'] in activities and _update_tasks(user, pool, counts):
        pushes.append((28001, task_data(user)))
    return {'result': 0, 'clue_list': [key]}, pushes
