"""修正者培养活动，按本期角色的实际成长、每日活跃度和专属货币结算。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .hero_training_data import exp_level, total_skill_level, training_catalog
from .item_catalog import give_items
from .resident_points import activity_point_claims, point_reward_history
from .server_clock import business_day


@lru_cache(maxsize=1)
def cultivate_catalog() -> dict:
    """只索引活动引用的任务组，避免将孤立任务按编号前缀归入某期。"""
    rows = read_client_data("""(function()
        local events=require('ActivityCultivateHeroCfg')
        local tasks=require('CultivateHeroTaskCfg')
        local rows={}
        for _,id in ipairs(events.all) do
            local event=events[id]
            local row={id=id,coin=event.coin_id,daily=event.daily_reward,tasks={}}
            for _,group in ipairs(event.group) do
                for _,key in ipairs(tasks.get_id_list_by_group_id[group]) do
                    local task=tasks[key]
                    row.tasks[#row.tasks+1]={id=key,hero=task.hero,kind=task.type,
                        need=task.condition,items=task.reward}
                end
            end
            rows[#rows+1]=row
        end
        return rows
    end)()""")
    for row in rows:
        row['tasks'] = {task['id']: task for task in row['tasks']}
    return {row['id']: row for row in rows}


def _open(activities: list[dict], now: int) -> dict:
    """按配置顺序返回当前开放的培养活动。"""
    ids = {row['activity_id'] for row in activities if row['template'] == 189
           and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not ids:
        return {}
    return {key: row for key, row in cultivate_catalog().items() if key in ids}


def cultivate_coin(activity: int) -> int:
    """累计奖励使用当期代币，关闭的活动不能走通用积分回退。"""
    game = cultivate_catalog().get(activity)
    if not game:
        return 0
    if activity not in _open(build_available_activities(), int(time.time())):
        raise ValueError('修正者培养活动未开放')
    return game['coin']


def _progress(user: dict, game: dict, hero_id: int = 0) -> dict:
    """每名已解锁角色只计算一次等级、权钥等级和含超越加级的技能总等级。"""
    heroes = {hero['id']: hero for hero in user.get('heroes', []) if hero.get('unlock', 1) == 1}
    levels = {}
    result = {}
    for key, task in game['tasks'].items():
        target = task['hero']
        if hero_id and target != hero_id:
            continue
        if target not in levels:
            hero = heroes.get(target)
            if hero:
                skills = training_catalog()['heroes'][str(target)]['skills']
                total = sum(1 if skill % 1000 == 305 else total_skill_level(hero, skill) for skill in skills)
                levels[target] = (hero['level'], exp_level(hero.get('weapon_exp', 0), 60, True), total)
            else:
                levels[target] = (0, 0, 0)
        result[key] = levels[target][task['kind'] - 1]
    return result


def _saved(user: dict, game: dict) -> dict:
    """缺档视为首次参与，拒绝覆盖损坏的领奖记录。"""
    root = user.get('cultivate_hero', {})
    row = root.get(str(game['id']), {}) if isinstance(root, dict) else None
    if not isinstance(row, dict) or type(row.get('day', 0)) is not int:
        raise ValueError('修正者培养存档无效')
    claimed = row.get('claimed', [])
    if (not isinstance(claimed, list) or any(type(key) is not int or key not in game['tasks'] for key in claimed)
            or len(claimed) != len(set(claimed))):
        raise ValueError('修正者培养领奖记录无效')
    return row


def cultivate_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录恢复全部任务、每日状态和通用积分档位历史。"""
    now = int(time.time())
    pages = []
    for activity, game in _open(activities, now).items():
        saved = _saved(user, game)
        history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
        pages.append((64077, {
            'activity_id': activity, 'got_reward_task_id_list': saved.get('claimed', []),
            'task_info_list': [{'id': key, 'progress': value} for key, value in _progress(user, game).items()],
            'daily_pt_task_got_flag': saved.get('day') == business_day(now),
            'got_point_id_list': activity_point_claims(history, activity),
        }))
    return pages


def cultivate_updates(previous: dict, user: dict, hero_id: int) -> list[tuple]:
    """只推送本次成长改变的未领奖任务，避免客户端覆盖已领取标记。"""
    updates = []
    for game in _open(build_available_activities(), int(time.time())).values():
        before = _progress(previous, game, hero_id)
        if not before:
            continue
        claimed = _saved(user, game).get('claimed', [])
        for key, value in _progress(user, game, hero_id).items():
            if key not in claimed and value != before[key]:
                updates.append({'id': key, 'progress': value})
    return [(64081, {'task_info_list': updates})] if updates else []


def cultivate_daily_reset(previous: dict, user: dict) -> list[tuple]:
    """只读生成跨日培养通知, 配置异常时跳过, 不复制或修改账号."""
    try:
        period = previous.get('task_periods', {}).get('6')
        if not previous.get('cultivate_hero') or period is None:
            return []
        now = int(time.time())
        day = business_day(now)
        if day == period:
            return []
        return [(64083, {'activity_id': key, 'daily_pt_task_got_flag': _saved(user, game).get('day') == day})
                for key, game in _open(build_available_activities(), now).items()
                if _saved(previous, game).get('day') == period]
    except (StopIteration, KeyError, ValueError, TypeError, IndexError) as error:
        print(f"[活动周期] 跳过增量推送 周期=跨日培养 原因={error}")
        return []


def cultivate_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """校验整批任务或当日百点活跃度，在账号副本上发奖并记录。"""
    now = int(time.time())
    activity = request['activity_id']
    game = _open(build_available_activities(), now).get(activity)
    if not game:
        raise ValueError('修正者培养活动未开放')
    saved = _saved(user, game)
    if command == 64084:
        day = business_day(now)
        if (user.get('task_periods', {}).get('6') != day or saved.get('day') == day
                or user.get('task_points', {}).get('1', {}).get('point', 0) < 100):
            raise ValueError('培养日常活跃度不足或已领取')
        pairs = game['daily']
        saved['day'] = day
    else:
        ids = request['task_id_list']
        claimed = saved.get('claimed', [])
        if not ids or len(ids) != len(set(ids)) or set(ids).intersection(claimed):
            raise ValueError('培养任务列表为空、重复或已领取')
        progress = _progress(user, game)
        pairs = []
        for key in ids:
            task = game['tasks'].get(key)
            if not task or progress[key] < task['need']:
                raise ValueError('培养任务不存在或未完成')
            pairs.extend(task['items'])
        saved['claimed'] = claimed + ids
    gains = give_items(user, [{'id': item, 'num': count} for item, count in pairs])
    user.setdefault('cultivate_hero', {})[str(activity)] = saved
    return {'result': 0, 'reward_list': gains}, inventory_pushes(user)
