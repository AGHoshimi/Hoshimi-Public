"""天禄百味教学、每日经营和模拟经营。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .server_clock import business_day

ACTIVITY = 222661


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按客户端顺序分组，枚举每个正负因子至多使用一次的可达分数。"""
    rows = read_client_data("""(function()
        local levels=require('ActivityCombineLevelCfg')
        local factors=require('ActivityCombineFactorCfg')
        local rows={}
        for _,id in ipairs(levels.all) do
            local level=levels[id]
            for _,activity in ipairs(level.activity_id) do
                if activity==222661 then
                    local scores={}
                    for _,factor in ipairs(level.select_entry) do
                        scores[#scores+1]=factors[factor].score
                    end
                    rows[#rows+1]={id=id,kind=level.type,rewards=level.reward_list,scores=scores}
                end
            end
        end
        return rows
    end)()""")
    for row in rows:
        totals = {0}
        for score in row['scores']:
            totals |= {total + score for total in totals}
        row['scores'] = {max(0, total) for total in totals}
    return {'stages': {row['id']: row for row in rows},
            'daily': [row['id'] for row in rows if row['kind'] == 2],
            'tutorial': {row['id'] for row in rows if row['kind'] == 1},
            'endless': next(row for row in rows if row['kind'] == 3)}


def _progress(user: dict) -> tuple[list, int]:
    """只允许已解锁的唯一关卡和真实可达的模拟经营最高分。"""
    cfg = _catalog()
    saved = user.get('combine_game', {})
    if not isinstance(saved, dict):
        raise ValueError('天禄百味存档无效')
    stages, score = saved.get('stages', []), saved.get('score', 0)
    if (not isinstance(stages, list) or any(type(key) is not int or key not in cfg['stages'] for key in stages)
            or len(stages) != len(set(stages)) or type(score) is not int or score not in cfg['endless']['scores']
            or (score and cfg['endless']['id'] not in stages)
            or (set(stages) - cfg['tutorial'] and not cfg['tutorial'].issubset(stages))):
        raise ValueError('天禄百味过关记录或评分无效')
    return stages, score


def _daily(user: dict, activities: list[dict], now: int) -> int:
    """固定排期从首日依次取关，常驻窗口从首次参与起算，超出配置沿用末关。"""
    for row in activities:
        if (row['activity_id'] == ACTIVITY and row['template'] == 266 and row.get('state', 1) == 1
                and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)):
            daily = _catalog()['daily']
            saved = user.get('combine_game', {})
            if not isinstance(saved, dict):
                raise ValueError('天禄百味存档无效')
            start = row.get('start_time', saved.get('started', now))
            if type(start) is not int or start < 0:
                raise ValueError('天禄百味日期无效')
            index = max(0, business_day(now) - business_day(start))
            return daily[min(index, len(daily) - 1)]
    return 0


def combine_game_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """恢复当前每日经营关、已领奖关卡和模拟经营最高分。"""
    daily = _daily(user, activities, int(time.time()))
    if not daily:
        return []
    stages, score = _progress(user)
    return [(78051, dict(activity_id=ACTIVITY, daily_stage=daily, reward_list=stages, score_of_endless=score))]


def combine_game_facts(user: dict) -> tuple[int, int, int]:
    """任务只统计不同的每日经营关，零分模拟经营也算完成。"""
    stages, score = _progress(user)
    cfg = _catalog()
    return sum(key in stages for key in cfg['daily']), int(cfg['endless']['id'] in stages), score


def combine_game_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """教学与每日奖励只发一次，模拟经营允许重复提交并保留最高分。"""
    from .gameplay_data import task_data
    now = int(time.time())
    daily = _daily(user, build_available_activities(), now)
    if command != 78052 or request['activity_id'] != ACTIVITY or not daily:
        raise ValueError('天禄百味未开放')
    cfg = _catalog()
    stages, best = _progress(user)
    key, score = request['reward_id'], request.get('score', 0)
    stage = cfg['stages'].get(key)
    if (not stage or score not in stage['scores'] or stage['kind'] == 2 and key != daily
            or stage['kind'] != 3 and key in stages
            or stage['kind'] != 1 and not cfg['tutorial'].issubset(stages)):
        raise ValueError('经营关卡未解锁、已领取或评分无效')
    saved = user.setdefault('combine_game', {})
    saved.setdefault('started', now)
    if key not in stages:
        saved.setdefault('stages', []).append(key)
    if stage['kind'] == 3:
        saved['score'] = max(best, score)
    pushes = []
    if stage['rewards']:
        give_items(user, [{'id': item, 'num': num} for item, num in stage['rewards']])
        pushes.extend(inventory_pushes(user))
    pushes.append((28001, task_data(user)))
    return {'result': 0}, pushes
