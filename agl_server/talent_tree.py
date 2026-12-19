"""活动天赋树的逐级升级、费用扣除和登录状态恢复。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """仅载入独立天赋树模板，其他玩法共用的配置不开放此升级接口。"""
    return read_client_data("""(function()
        local result={}
        local talents=require('TalentTreeCfg')
        local activities=require('ActivityCfg')
        for _,id in ipairs(talents.all) do
            local row=talents[id]
            if activities[row.activity_id].activity_template==112 then
                result[tostring(id)]={id=id,activity=row.activity_id,maximum=row.max_level,costs=row.cost}
            end
        end
        return result
    end)()""")


def _opened(activities: list[dict]) -> set[int]:
    """同一时刻校验独立天赋树的模板、状态与起止窗口。"""
    now = int(time.time())
    return {row['activity_id'] for row in activities if row['template'] == 112
            and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def talent_tree_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按活动恢复已购等级，未购买的节点下发零级，不在登录时赠送天赋。"""
    opened = _opened(activities)
    pushes = []
    for row in activities:
        activity = row['activity_id']
        if activity not in opened:
            continue
        saved = user.get('talent_tree', {}).get(str(activity), {})
        talents = [{'id': talent['id'], 'level': saved.get(str(talent['id']), 0)}
                   for talent in _catalog().values() if talent['activity'] == activity]
        talents.sort(key=lambda talent: talent['id'])
        if talents:
            pushes.append((11051, {'activity_id': activity, 'talent_list': talents}))
    return pushes


def talent_tree_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """仅购买下一等级，先校验活动与上限，再随账号原子保存扣款和升级。"""
    talent = _catalog().get(str(request['id']))
    if command != 11052 or talent is None or talent['activity'] not in _opened(build_available_activities()):
        raise ValueError('天赋不存在或活动未开放')
    saved = user.setdefault('talent_tree', {}).setdefault(str(talent['activity']), {})
    key = str(talent['id'])
    level = saved.get(key, 0)
    if not 0 <= level < talent['maximum']:
        raise ValueError('天赋已达到等级上限或存档等级无效')
    item, amount = talent['costs'][level]
    spend_items(user, [{'id': item, 'num': amount}])
    saved[key] = level + 1
    return {'result': 0}, inventory_pushes(user)
