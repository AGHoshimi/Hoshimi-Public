"""通用榜和活动榜的本地成绩投影, 不初始化其他账号或跨期拼接成绩."""

from dataclasses import dataclass
import zlib

from .gameplay_protocol import encode_message
from .resident_hodur_rank import rank_accounts


@dataclass(frozen=True)
class _Record:
    """保存同一局成绩和队伍, 不从当前编队反推历史阵容."""
    score: int = 0
    difficulty: int = 0
    seconds: int = 0
    hits: int = 0
    heroes: tuple = ()
    stages: tuple = ()

    def eligible(self) -> bool:
        """只展示协议可表达的正分, 排除损坏的存档字段."""
        return all(type(value) is int and 0 <= value <= 0xffffffff
                   for value in (self.score, self.difficulty, self.seconds, self.hits)) and self.score > 0

    def row(self, account: dict) -> dict:
        """生成未排序的协议行, 未入榜的本人不带占位队伍."""
        stages = list(self.stages)
        if self.heroes:
            stages.append(_stage_team(0, [self.heroes]))
        return dict(user_id=account['uid'], score=self.score, difficulty=self.difficulty, rank=0,
                    nick=account.get('nick', account['account']), portrait=account.get('icon', 1084),
                    frame=account.get('icon_frame', 2001), timestamp=0, stage_team_list=stages,
                    extra_info=[], static_info=dict(clear_time=self.seconds, hit_num=self.hits))


def _stage_team(stage: int, teams: list) -> dict:
    """按实际出战顺序投影多队, 旧档缺失皮肤时由客户端使用默认外观."""
    rows = []
    for index, team in enumerate(teams, 1):
        heroes = [dict(hero_id=hero, skin_id=0) for hero in team if type(hero) is int and 0 < hero <= 0xffffffff]
        if heroes:
            rows.append(dict(index=index, hero_info_list=heroes))
    return dict(stage_id=stage, team_info_list=rows)


def _abyss_scores(account: dict) -> dict:
    """取本主题有已提交战果的最高层, 不计待保存首领、已重置关卡或历史奖励层."""
    from .abyss import abyss_catalog, abyss_current_period
    if not abyss_current_period(account):
        return {}
    progress = account.get('battle_progress', {})
    bosses = account.get('abyss', {}).get('bosses', {})
    for layer in reversed(abyss_catalog()['layers']):
        score, stages = 0, []
        for kind, stage, points, *_ in layer['stage_list']:
            saved = progress.get(f'1003:{stage}', {})
            if type(saved.get('clear_times')) is not int or saved['clear_times'] <= 0:
                continue
            teams = [saved.get('last_heroes', [])]
            boss = bosses.get(str(stage)) if kind == 3 else None
            if boss is not None:
                if boss.get('is_completed') is not True:
                    continue
                points = boss['score']
                if boss.get('teams'):
                    teams = [[hero['hero_id'] for hero in team['hero_list']] for team in boss['teams']]
            if type(points) is not int or not 0 < points <= 0xffffffff:
                continue
            score += points
            lineup = _stage_team(stage, teams)
            if lineup['team_info_list']:
                stages.append(lineup)
        if score:
            return {0: _Record(score, layer['level'], stages=tuple(stages))}
    return {}


def _matrix_scores(account: dict) -> dict:
    """仅接受完整通关的排行榜快照, 兼容尚未关闭的旧终局页."""
    from .legacy_matrix import _run_ids
    state = account.get('matrix_legacy', {})
    best = state.get('rank_best')
    if best is None:
        if state.get('game_state') != 3 or state.get('run_history_incomplete') is True:
            return {}
        progress = state['current_progress']
        best = dict(state['end_info'], difficulty=progress['difficulty']['difficulty'],
                    heroes=[hero['hero_id'] for hero in progress['hero_list']])
    if best['difficulty'] not in (1, 2, 3):
        return {}
    if not isinstance(best.get('heroes'), list) or any(type(key) is not int for key in best['heroes']):
        return {}
    catalog = _run_ids()['heroes']
    heroes = tuple(catalog[key] for key in best['heroes'])
    if not 1 <= len(heroes) <= 3 or len(heroes) != len(set(heroes)):
        return {}
    return {0: _Record(best['score'], best['difficulty'], best['clear_time'], heroes=heroes)}


def _polyhedron_scores(account: dict, leaders: tuple, deadline: int) -> dict:
    """按队长选取本期单局最高分, 离线过期的记录和其他局的旧结算均不展示."""
    if account.get('activity_periods', {}).get('polyhedron', {}).get('next') != deadline:
        return {}
    records = account.get('polyhedron_rank', {})
    saved = account.get('polyhedron', {})
    game = saved.get('game', {})
    if (saved.get('activity_id') == 4407302 and game.get('state') == 3
            and account.get('polyhedron_run_settled') is True):
        start = game['start_info']
        leader = start['leader']['hero_id']
        if str(leader) not in records:
            records = dict(records)
            records[str(leader)] = dict(activity_id=4407302, score=account['polyhedron_settlement']['point'],
                                        difficulty=start['difficulty'], heroes=game.get('progress', {}).get('fight_hero_id_list', []))
    scores = {}
    for leader in leaders:
        best = records.get(str(leader), {})
        if best.get('activity_id') != 4407302:
            continue
        heroes = tuple(dict.fromkeys([leader, *best.get('heroes', [])]))
        record = _Record(best['score'], best['difficulty'], heroes=heroes[:3])
        if record.eligible() and record.difficulty:
            scores[leader] = record
            if 0 not in scores or record.score > scores[0].score:
                scores[0] = record
    return scores


def _common_board(user: dict, rank: int) -> tuple:
    """将榜单绑定到请求人的期次和可查询分组, 不跨期比较."""
    if rank == 2:
        return (0,), _matrix_scores
    if rank == 3:
        return (0,), _abyss_scores
    if rank == 4:
        from .activity_periods import period_window
        from .challenge_data import challenge_catalog
        shelf = next(row for row in challenge_catalog()['polyhedron'] if row['activity_id'] == 4407302)
        leaders = tuple(shelf['leader_hero_id'])
        deadline = period_window('polyhedron')[1]
        return (0, *leaders), lambda account: _polyhedron_scores(account, leaders, deadline)
    if rank == 5:
        from .activity_data import build_available_activities
        from .solo_heart_demon import _page
        activities = build_available_activities()
        active = _page(user, activities)
        if not active:
            return (), None

        def solo_scores(account: dict) -> dict:
            """只展示本期失序通关分, 不用其他局的最快时间或最少受击拼接战绩."""
            page = _page(account, activities)
            if not page or page['open_edition'] != active['open_edition']:
                return {}
            for row in account.get('solo_heart_demon', {}).get('info_list', []):
                if row['difficulty'] == 3 and row['challenge_state'] == 2:
                    seconds, hits = row.get('best_seconds'), row.get('best_hits')
                    if not all(type(value) is int and 0 <= value <= 0xffffffff for value in (seconds, hits)):
                        seconds = hits = 0
                    return {0: _Record(row['max_score'], 3, seconds, hits)}
            return {}

        return (0,), solo_scores
    return (), None


def local_rank_request(user: dict, command: int, request: dict) -> dict:
    """按本地同榜成绩生成全榜版本、分页和本人摘要, 公会榜按当前成员筛选."""
    from .local_rank_activity import _activity_board
    guild = command in (33300, 33302)
    if command in (69000, 69002, 33300):
        available, read = _common_board(user, request['rank_id'])
    else:
        available, read = _activity_board(user, request['activity_id'])
    if not available:
        return dict(result=5)
    if command in (69000, 69004) and not 1 <= request['start'] <= request['stop'] <= 300:
        return dict(result=1)
    if command == 69006:
        children = available
    elif command == 69002:
        children = request['children_id_list']
    else:
        children = [request['children_id']]
    if not children or len(children) != len(set(children)) or not set(children).issubset(available):
        return dict(result=1)
    groups = {child: [] for child in children}
    from .guild_members import guild_members
    accounts = guild_members(user) if guild else rank_accounts(user, False)
    for account in accounts:
        try:
            scores = read(account)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        for child, record in scores.items():
            if child in groups and record.eligible():
                groups[child].append(record.row(account))
    summaries = []
    for child, rows in groups.items():
        by_layer = request.get('rank_id') == 3
        rows.sort(key=lambda row: (-row['difficulty'] if by_layer else 0, -row['score'], row['user_id']))
        own = _Record().row(user)
        for place, row in enumerate(rows, 1):
            row['rank'] = place
            if row['user_id'] == user['uid']:
                own = row
        if guild:
            return dict(result=0, rank_list=rows)
        if command in (69000, 69004):
            result = dict(result=0, rank_list=rows, my_rank=own, total=len(rows))
            result['version'] = zlib.crc32(encode_message(command + 1, result)) or 1
            result['rank_list'] = rows[request['start'] - 1:request['stop']]
            return result
        summaries.append(dict(children_id=child, my_rank=own, total=len(rows)))
    return dict(result=0, children_rank_list=summaries)
