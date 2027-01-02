"""夏日热度排行的本地四周周期、逐轮晋级、投票和任务进度."""

from copy import deepcopy
from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_data import task_data
from .gameplay_protocol import read_client_data
from .task_progress import update_task_progress

SWIMSUIT_VOTE = 282961
_MAIN_TEMPLATE = 296
_ROUND_TEMPLATE = 317
_WEEK_SECONDS = 7 * 86400
_CYCLE_SECONDS = 4 * _WEEK_SECONDS
_MAX_UINT = 0xffffffff


@lru_cache(maxsize=1)
def _rounds() -> tuple[dict, ...]:
    """读取四轮投票配置, 把空 Lua 表规范成空候选列表."""
    raw = read_client_data("""(function()
        local cfg=require('SwimsuitVoteSystemCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            rows[#rows+1]={round=row.round,activity_id=row.activity_id,
                child=row.activity_subsidiary_id,ticket=row.voting_ticket_id,
                entrants=row.hero_list,promote=row.promotion_number}
        end
        return rows
    end)()""")
    rows = []
    for row in raw:
        entrants = row['entrants']
        if isinstance(entrants, dict) and not entrants:
            entrants = []
        if (type(row['round']) is not int or row['round'] != len(rows) + 1
                or row['activity_id'] != SWIMSUIT_VOTE
                or type(row['child']) is not int or row['child'] <= 0
                or type(row['ticket']) is not int or row['ticket'] <= 0
                or type(row['promote']) is not int or row['promote'] < 0
                or not isinstance(entrants, list)
                or any(type(candidate) is not int or candidate <= 0 for candidate in entrants)
                or len(set(entrants)) != len(entrants)):
            raise ValueError('泳装热度轮次配置无效')
        rows.append({
            'round': row['round'],
            'activity': row['activity_id'],
            'child': row['child'],
            'ticket': row['ticket'],
            'entrants': tuple(entrants),
            'promote': row['promote'],
        })
    if len(rows) != 4 or len({row['child'] for row in rows}) != 4:
        raise ValueError('泳装热度轮次配置无效')
    return tuple(rows)


def _uint(value) -> bool:
    """只接受协议能无损表示的存档整数."""
    return type(value) is int and 0 <= value <= _MAX_UINT


def _calendar(now: int) -> dict:
    """按北京时间每周一 05:00 生成四周周期和每轮七天窗口."""
    from .activity_periods import DEFAULT_ANCHOR
    now = int(now)
    cycle_index = max(0, (now - DEFAULT_ANCHOR) // _CYCLE_SECONDS)
    start = DEFAULT_ANCHOR + cycle_index * _CYCLE_SECONDS
    end = start + _CYCLE_SECONDS
    windows = tuple({
        'schedule_id': number,
        'start_time': start + (number - 1) * _WEEK_SECONDS,
        'end_time': start + number * _WEEK_SECONDS,
    } for number in range(1, 5))
    elapsed = max(0, now - start)
    return {
        'index': cycle_index,
        'start': start,
        'end': end,
        'current': min(4, elapsed // _WEEK_SECONDS + 1),
        'windows': windows,
    }


def _open(activities: list[dict], activity: int, template: int, now: int) -> bool:
    """核对活动模板、开放状态和起止时间."""
    return any(row.get('activity_id') == activity and row.get('template') == template
               and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def _rank_key(candidate: dict) -> tuple:
    """热度降序, 同分先达到者优先, 再按本轮配置顺序."""
    score = candidate['competition_value']
    reached_at = candidate['reached_at'] if score > 0 else 0
    return -score, reached_at, candidate['config_order']


def _ranked(round_row: dict) -> list[dict]:
    """返回当前轮候选的稳定排行."""
    return sorted(round_row['candidates'], key=_rank_key)


def _candidate_order(previous_winners, entrants) -> list[int]:
    """前轮晋级者在前, 本轮配置新增候选在后, 并去除重复项."""
    result = []
    for candidate in (*previous_winners, *entrants):
        if candidate not in result:
            result.append(candidate)
    return result


def _winner_ids(round_row: dict, promote: int) -> list[int]:
    """按排行与配置晋级人数选出本轮胜者."""
    candidates = round_row['candidates']
    if promote > len(candidates):
        raise ValueError('泳装热度晋级人数超过候选数量')
    return [row['competition_id'] for row in _ranked(round_row)[:promote]]


def _new_round(number: int, candidate_ids: list[int]) -> dict:
    """建立一轮无票候选和独立的本轮个人热度."""
    return {
        'schedule_id': number,
        'candidates': [{
            'competition_id': candidate,
            'competition_value': 0,
            'reached_at': 0,
            'config_order': order,
        } for order, candidate in enumerate(candidate_ids)],
        'personal_heat': 0,
        'winner_ids': [],
        'settled_at': 0,
    }


def _new_record(calendar: dict) -> dict:
    """从第一轮推演到当前轮, 空缺历史轮按零票配置顺序补足."""
    record = {
        'cycle_start': calendar['start'],
        'cycle_end': calendar['end'],
        'schedule_id': 1,
        'all_schedule_time': [dict(row) for row in calendar['windows']],
        'rounds': [],
        'vote_audit': [],
        'cycle_history': [],
    }
    previous_winners = []
    for number in range(1, calendar['current'] + 1):
        cfg = _rounds()[number - 1]
        round_row = _new_round(number, _candidate_order(previous_winners, cfg['entrants']))
        if number < calendar['current']:
            round_row['winner_ids'] = _winner_ids(round_row, cfg['promote'])
            round_row['settled_at'] = calendar['windows'][number - 1]['end_time']
            previous_winners = round_row['winner_ids']
        record['rounds'].append(round_row)
    record['schedule_id'] = calendar['current']
    return record


def _validate_candidate_list(row: dict, expected_ids: list[int], number: int) -> None:
    """核对一轮候选成员、顺序、分数和首次达到时间."""
    candidates = row.get('candidates')
    if not isinstance(candidates, list) or len(candidates) != len(expected_ids):
        raise ValueError('泳装热度候选记录无效')
    for order, (candidate, expected) in enumerate(zip(candidates, expected_ids)):
        if (not isinstance(candidate, dict)
                or candidate.get('competition_id') != expected
                or not _uint(candidate.get('competition_value'))
                or not _uint(candidate.get('reached_at'))
                or candidate.get('config_order') != order):
            raise ValueError('泳装热度候选记录无效')
    if not _uint(row.get('personal_heat')):
        raise ValueError('泳装个人热度记录无效')
    if not isinstance(row.get('winner_ids'), list):
        raise ValueError('泳装晋级记录无效')
    if not _uint(row.get('settled_at')) or row.get('schedule_id') != number:
        raise ValueError('泳装轮次记录无效')


def _validate_record(record: dict, calendar: dict) -> None:
    """恢复当前周期记录并核对已结算轮次和下一轮候选合法性."""
    if (not isinstance(record, dict)
            or record.get('cycle_start') != calendar['start']
            or record.get('cycle_end') != calendar['end']
            or record.get('all_schedule_time') != [dict(row) for row in calendar['windows']]):
        raise ValueError('泳装热度周期记录无效')
    current = record.get('schedule_id')
    if (type(current) is not int or not 1 <= current <= calendar['current']
            or not isinstance(record.get('rounds'), list) or len(record['rounds']) != current
            or not isinstance(record.get('vote_audit'), list)
            or not isinstance(record.get('cycle_history'), list)):
        raise ValueError('泳装热度进度记录无效')
    previous_winners = []
    for index, row in enumerate(record['rounds']):
        number = index + 1
        cfg = _rounds()[index]
        expected = _candidate_order(previous_winners, cfg['entrants'])
        if not isinstance(row, dict):
            raise ValueError('泳装热度轮次记录无效')
        _validate_candidate_list(row, expected, number)
        if number < current:
            selected = _winner_ids(row, cfg['promote'])
            if (row['winner_ids'] != selected
                    or row['settled_at'] != calendar['windows'][index]['end_time']):
                raise ValueError('泳装热度晋级记录无效')
            previous_winners = selected
        elif row['winner_ids'] or row['settled_at']:
            raise ValueError('泳装热度当前轮不可提前结算')


def _migrate_legacy(raw: dict, calendar: dict) -> dict:
    """把旧版只保存查询结果的赛程恢复成新状态, 不凭空增加票数."""
    current = raw.get('schedule_id')
    schedules = raw.get('schedule_list')
    winners = raw.get('schedule_win_competition')
    if (type(current) is not int or not 1 <= current <= calendar['current']
            or raw.get('all_schedule_time') != [dict(row) for row in calendar['windows']]
            or not isinstance(schedules, list) or len(schedules) != current
            or not isinstance(winners, list) or len(winners) != current - 1):
        raise ValueError('旧版泳装热度赛程无效')
    record = {
        'cycle_start': calendar['start'],
        'cycle_end': calendar['end'],
        'schedule_id': current,
        'all_schedule_time': [dict(row) for row in calendar['windows']],
        'rounds': [],
        'vote_audit': [],
        'cycle_history': [],
    }
    previous_winners = []
    for index, schedule in enumerate(schedules):
        number = index + 1
        cfg = _rounds()[index]
        expected = _candidate_order(previous_winners, cfg['entrants'])
        entries = schedule.get('competition_list') if isinstance(schedule, dict) else None
        if (not isinstance(schedule, dict) or schedule.get('schedule_id') != number
                or not isinstance(entries, list)):
            raise ValueError('旧版泳装热度赛程无效')
        scores = {}
        for entry in entries:
            if (not isinstance(entry, dict) or not _uint(entry.get('competition_id'))
                    or not _uint(entry.get('competition_value'))
                    or entry['competition_id'] in scores):
                raise ValueError('旧版泳装热度票数无效')
            scores[entry['competition_id']] = entry['competition_value']
        if set(scores) != set(expected):
            raise ValueError('旧版泳装热度候选无效')
        round_row = _new_round(number, expected)
        for candidate in round_row['candidates']:
            candidate['competition_value'] = scores[candidate['competition_id']]
        if number < current:
            winner_row = winners[index]
            entries = winner_row.get('competition_list') if isinstance(winner_row, dict) else None
            if (not isinstance(winner_row, dict) or winner_row.get('schedule_id') != number
                    or not isinstance(entries, list)):
                raise ValueError('旧版泳装晋级记录无效')
            stored = [entry.get('competition_id') for entry in entries if isinstance(entry, dict)]
            if (len(stored) != len(entries) or len(stored) != cfg['promote']
                    or any(not _uint(candidate) or candidate not in scores for candidate in stored)):
                raise ValueError('旧版泳装晋级记录无效')
            selected = _winner_ids(round_row, cfg['promote'])
            round_row['winner_ids'] = selected
            round_row['settled_at'] = calendar['windows'][index]['end_time']
            previous_winners = selected
        record['rounds'].append(round_row)
    return record


def _archive_record(raw: dict, calendar: dict) -> dict:
    """创建新周期快照并保留此前所有周期记录."""
    raw_start = raw.get('cycle_start')
    if type(raw_start) is int and raw_start > calendar['start']:
        raise ValueError('泳装热度周期时间回拨')
    history = []
    prior = raw.get('cycle_history', [])
    if prior is not None and not isinstance(prior, list):
        raise ValueError('泳装热度历史记录无效')
    history.extend(deepcopy(prior or []))
    snapshot = deepcopy(raw)
    snapshot['cycle_history'] = []
    history.append(snapshot)
    record = _new_record(calendar)
    record['cycle_history'] = history
    return record


def _record_for_user(user: dict, calendar: dict) -> dict:
    """恢复当前账号状态, 周期切换时归档旧排行但保留其票数快照."""
    archive = user.setdefault('swimsuit_vote', {})
    if not isinstance(archive, dict):
        raise ValueError('泳装热度存档无效')
    key = str(SWIMSUIT_VOTE)
    raw = archive.get(key)
    if raw is None:
        raw = _new_record(calendar)
    elif not isinstance(raw, dict):
        raise ValueError('泳装热度存档无效')
    elif 'cycle_start' in raw:
        if raw.get('cycle_start') == calendar['start']:
            _validate_record(raw, calendar)
        elif type(raw.get('cycle_start')) is int and raw['cycle_start'] < calendar['start']:
            raw = _archive_record(raw, calendar)
        else:
            raise ValueError('泳装热度周期记录无效')
    else:
        windows = raw.get('all_schedule_time')
        old_start = windows[0].get('start_time') if (
            isinstance(windows, list) and len(windows) == 4
            and isinstance(windows[0], dict)) else None
        if old_start == calendar['start']:
            raw = _migrate_legacy(raw, calendar)
        elif type(old_start) is int and old_start < calendar['start']:
            raw = _archive_record(raw, calendar)
        else:
            raise ValueError('泳装热度周期记录无效')
    record = raw
    current = calendar['current']
    while record['schedule_id'] < current:
        number = record['schedule_id']
        finished = record['rounds'][-1]
        cfg = _rounds()[number - 1]
        selected = _winner_ids(finished, cfg['promote'])
        finished['winner_ids'] = selected
        finished['settled_at'] = calendar['windows'][number - 1]['end_time']
        next_cfg = _rounds()[number]
        record['rounds'].append(_new_round(
            number + 1, _candidate_order(selected, next_cfg['entrants'])))
        record['schedule_id'] = number + 1
    archive[key] = record
    return record


def _schedule_list(record: dict) -> list[dict]:
    """把内部候选排行投影成查询协议的历轮赛程."""
    return [{
        'schedule_id': row['schedule_id'],
        'competition_list': [{
            'competition_id': candidate['competition_id'],
            'competition_value': candidate['competition_value'],
        } for candidate in _ranked(row)],
    } for row in record['rounds']]


def _winner_list(record: dict) -> list[dict]:
    """把已结算轮次投影成逐轮晋级名单."""
    result = []
    for row in record['rounds'][:-1]:
        by_id = {candidate['competition_id']: candidate for candidate in row['candidates']}
        result.append({
            'schedule_id': row['schedule_id'],
            'competition_list': [{
                'competition_id': candidate,
                'competition_value': by_id[candidate]['competition_value'],
            } for candidate in row['winner_ids']],
        })
    return result


def _current_round_open(activities: list[dict], record: dict, now: int) -> bool:
    """同时核对主活动与当前轮子活动的开放状态."""
    if not _open(activities, SWIMSUIT_VOTE, _MAIN_TEMPLATE, now):
        return False
    cfg = _rounds()[record['schedule_id'] - 1]
    return _open(activities, cfg['child'], _ROUND_TEMPLATE, now)


def _ensure_open_state(user: dict, activities: list[dict], now: int) -> dict:
    """取当前轮开放状态并同步跨过的轮次."""
    calendar = _calendar(now)
    record = _record_for_user(user, calendar)
    if not _current_round_open(activities, record, now):
        raise ValueError('泳装热度排行未开放')
    return record


def swimsuit_vote_state(user: dict, activities: list[dict] | None = None,
                        now: int | None = None) -> dict:
    """返回当前周期、当前轮个人热度和候选排行, 供入口和隔离验证查询."""
    activities = build_available_activities() if activities is None else activities
    now = int(time.time()) if now is None else int(now)
    record = _ensure_open_state(user, activities, now)
    current = record['rounds'][-1]
    return {
        'activity_id': SWIMSUIT_VOTE,
        'cycle_start': record['cycle_start'],
        'cycle_end': record['cycle_end'],
        'schedule_id': record['schedule_id'],
        'personal_heat': current['personal_heat'],
        'competition_list': [{
            'competition_id': row['competition_id'],
            'competition_value': row['competition_value'],
        } for row in _ranked(current)],
    }


def swimsuit_vote_pushes(user: dict, activities: list[dict], now: int | None = None) -> list[tuple]:
    """登录时按本地周期初始化赛程并下发四轮时间."""
    now = int(time.time()) if now is None else int(now)
    try:
        record = _ensure_open_state(user, activities, now)
    except ValueError:
        return []
    return [(65513, {
        'activity_id': SWIMSUIT_VOTE,
        'all_schedule_time': deepcopy(record['all_schedule_time']),
    })]


def _parse_votes(request: dict, current: dict, number: int) -> list[dict]:
    """整批校验候选、正整数票数与协议整数上限."""
    if type(request.get('schedule_id')) is not int or request.get('schedule_id') != number:
        raise ValueError('投票轮次无效')
    entries = request.get('competition_list')
    if not isinstance(entries, list) or not entries:
        raise ValueError('投票名单为空')
    by_id = {row['competition_id']: row for row in current['candidates']}
    votes = []
    seen = set()
    total = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('投票条目无效')
        candidate = entry.get('competition_id')
        amount = entry.get('competition_value')
        if (not _uint(candidate) or candidate in seen or candidate not in by_id
                or not _uint(amount) or amount == 0):
            raise ValueError('投票候选或票数无效')
        if not _uint(by_id[candidate]['competition_value'] + amount):
            raise ValueError('候选热度溢出')
        total += amount
        if not _uint(total):
            raise ValueError('投票总数溢出')
        seen.add(candidate)
        votes.append({'competition_id': candidate, 'competition_value': amount})
    return votes


def swimsuit_vote_request(user: dict, command: int, request: dict, *,
                          now: int | None = None,
                          activities: list[dict] | None = None) -> tuple[dict, list]:
    """查询当前排行或在完整校验后扣票、增加热度和推进当轮任务."""
    now = int(time.time()) if now is None else int(now)
    activities = build_available_activities() if activities is None else activities
    if request.get('activity_id') != SWIMSUIT_VOTE:
        raise ValueError('泳装热度活动无效')
    record = _ensure_open_state(user, activities, now)
    number = record['schedule_id']
    if command == 65504:
        return {
            'result': 0,
            'schedule_id': number,
            'schedule_list': _schedule_list(record),
            'schedule_win_competition': _winner_list(record),
        }, []
    if command != 65506:
        raise ValueError('泳装热度指令无效')
    current = record['rounds'][-1]
    cfg = _rounds()[number - 1]
    votes = _parse_votes(request, current, number)
    total = sum(row['competition_value'] for row in votes)
    by_id = {row['competition_id']: row for row in current['candidates']}
    if not _uint(current['personal_heat'] + total):
        raise ValueError('个人热度溢出')

    spend_items(user, [{'id': cfg['ticket'], 'num': total}])
    for vote in votes:
        candidate = by_id[vote['competition_id']]
        candidate['competition_value'] += vote['competition_value']
        candidate['reached_at'] = now
    current['personal_heat'] += total
    record['vote_audit'].append({
        'time': now,
        'uid': user.get('uid'),
        'schedule_id': number,
        'ticket': cfg['ticket'],
        'total': total,
        'votes': deepcopy(votes),
        'personal_heat': current['personal_heat'],
    })
    update_task_progress(user, 51301, total, number)
    return {'result': 0}, inventory_pushes(user) + [(28001, task_data(user))]
