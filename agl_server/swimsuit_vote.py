"""夏日热度排行只恢复本机已有的赛程和票数, 不创建线上比赛."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_data import task_data
from .gameplay_protocol import read_client_data
from .task_progress import update_task_progress


@lru_cache(maxsize=1)
def _rounds():
    """读取客户端的轮次、投票子活动、票券和每轮新选手."""
    return read_client_data("""(function()
        local cfg=require('SwimsuitVoteSystemCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            rows[row.round]={activity=row.activity_id,child=row.activity_subsidiary_id,
                ticket=row.voting_ticket_id,entrants=row.hero_list,promote=row.promotion_number}
        end
        return rows
    end)()""")


def _uint(value):
    """只接受协议能无损表示的存档整数."""
    return type(value) is int and 0 <= value <= 0xffffffff


def _scores(row, number):
    """按选手编号索引原始票数行, 拒绝重复或损坏的记录."""
    if not isinstance(row, dict) or not _uint(row.get('schedule_id')) or row['schedule_id'] != number:
        return None
    entries = row.get('competition_list')
    if not isinstance(entries, list) or not entries:
        return None
    scores = {}
    for entry in entries:
        if not isinstance(entry, dict) or not _uint(entry.get('competition_value')):
            return None
        candidate = entry.get('competition_id')
        if not _uint(candidate) or candidate in scores:
            return None
        scores[candidate] = entry
    return scores


def _snapshot(user, activity, now):
    """校验四轮时间、参赛名单和已结算的晋级记录, 不推断胜者或推进赛程."""
    history = user.get('swimsuit_vote')
    state = history.get(str(activity)) if isinstance(history, dict) else None
    if not isinstance(state, dict) or not _uint(state.get('schedule_id')):
        return None
    current = state['schedule_id']
    rounds = _rounds()
    times = state.get('all_schedule_time')
    schedules = state.get('schedule_list')
    winners = state.get('schedule_win_competition')
    if (len(rounds) != 4 or current > 4 or not isinstance(times, list) or len(times) != 4
            or not isinstance(schedules, list) or len(schedules) != (current or 4)
            or not isinstance(winners, list) or len(winners) != (current or 5) - 1):
        return None
    remaining, promoted = set(), set()
    previous_end = 0
    for number, (cfg, window) in enumerate(zip(rounds, times), 1):
        if (cfg['activity'] != activity or not isinstance(window, dict)
                or not _uint(window.get('schedule_id')) or window['schedule_id'] != number
                or not _uint(window.get('start_time')) or not _uint(window.get('end_time'))
                or not previous_end <= window['start_time'] < window['end_time']):
            return None
        previous_end = window['end_time']
        if number > len(schedules):
            continue
        remaining.update(cfg['entrants'])
        scores = _scores(schedules[number - 1], number)
        if not scores or scores.keys() != (promoted if number == 4 else remaining):
            return None
        if number <= len(winners):
            selected = _scores(winners[number - 1], number)
            if (previous_end > now or not selected or not selected.keys() <= scores.keys()
                    or any(entry['competition_value'] != scores[key]['competition_value'] for key, entry in selected.items())
                    or (cfg['promote'] and len(selected) != cfg['promote'])):
                return None
            remaining.difference_update(selected)
            promoted.update(selected)
    return state


def _open(row, template, now):
    """核对模板及排期, 未设置起止时间的常驻记录只检查状态."""
    return (row['template'] == template and row['state'] == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1))


def swimsuit_vote_pushes(user, activities):
    """仅在排期有效且本地有完整赛程时下发四轮计时器."""
    now = int(time.time())
    pushes = []
    if isinstance(user.get('swimsuit_vote'), dict):
        for row in activities:
            if not _open(row, 296, now):
                continue
            state = _snapshot(user, row['activity_id'], now)
            if state:
                pushes.append((65513, {'activity_id': row['activity_id'], 'all_schedule_time': state['all_schedule_time']}))
    return pushes


def swimsuit_vote_request(user, command, request):
    """查询只读, 在投票事务副本内整批验票、扣票并累计本轮任务."""
    activity = request['activity_id']
    activities = build_available_activities()
    now = int(time.time())
    opened = any(row['activity_id'] == activity and _open(row, 296, now) for row in activities)
    state = _snapshot(user, activity, now) if opened else None
    if not state:
        raise ValueError('热度排行未开放或赛程无效')
    current = state['schedule_id']
    if command == 65504:
        return {'result': 0, 'schedule_id': current, 'schedule_list': state['schedule_list'],
                'schedule_win_competition': state['schedule_win_competition']}, []
    if command != 65506 or not current or request['schedule_id'] != current:
        raise ValueError('投票轮次无效')
    cfg = _rounds()[current - 1]
    window = state['all_schedule_time'][current - 1]
    opened = any(row['activity_id'] == cfg['child'] and _open(row, 317, now) for row in activities)
    if not opened or not window['start_time'] <= now < window['end_time']:
        raise ValueError('当前轮次不在投票时间内')
    votes = _scores(request, current)
    scores = _scores(state['schedule_list'][-1], current)
    if not votes or not votes.keys() <= scores.keys():
        raise ValueError('投票名单无效')
    total = 0
    for candidate, vote in votes.items():
        count = vote['competition_value']
        total += count
        if not count or not _uint(total) or not _uint(scores[candidate]['competition_value'] + count):
            raise ValueError('票数无效')
    spend_items(user, [{'id': cfg['ticket'], 'num': total}])
    for candidate, vote in votes.items():
        scores[candidate]['competition_value'] += vote['competition_value']
    update_task_progress(user, 51301, total, current)
    return {'result': 0}, inventory_pushes(user) + [(28001, task_data(user))]
