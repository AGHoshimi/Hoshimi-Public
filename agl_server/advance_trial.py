"""能力增幅测试: 按活动和分区绑定编队、词缀、个人历史和当期榜单."""

from functools import lru_cache
import time

from .activity_battle import activity_battle_millis, activity_battle_team
from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data
from .hero_collection import owned_characters
from .resident_catalog import resident_rows


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """保持客户端按活动索引的分区顺序, 给两种可选词缀分别附上数量或费用限制."""
    settings = read_client_data('''(function()
        local cfg=require('GameSetting')
        return {score=cfg.adv_role_test_score_param.value,
                count=cfg.test_challenge_core_mode1_affix_num.value[1],
                cost=cfg.test_challenge_core_mode2_cost_num.value[1]}
    end)()''')
    games = {}
    for row in resident_rows('AdvanceTestCfg'):
        mode = row['stage_type']
        affixes = {}
        fields = ('affix_buff', 'affix_debuff') if mode in (4, 5) else ()
        for field in fields:
            for key, bonus in row[field]:
                cost = 1
                if mode == 5:
                    cost = read_client_data(f"require('ActivityAffixPoolCfg')[{key}].point")
                    bonus = 10 * cost if field == 'affix_debuff' else 0
                affixes[key] = cost, bonus
        limit = settings['count'] if mode == 4 else settings['cost'] if mode == 5 else 0
        games.setdefault(row['activity_id'], {})[row['id']] = dict(row, affixes=affixes, limit=limit,
                                                                    factors=settings['score'])
    return games


def _start(row: dict) -> int:
    """没有固定窗口的常驻配置按活动编号隔离, 不把滚动默认窗口当成新一期."""
    return row.get('start_time', 0) if 'stop_time' in row else 0


def _state(user: dict, activity: int, start: int) -> dict:
    """只读取本期个人成绩, 缺档不从共享关卡的通关次数猜分."""
    root = user.get('advance_trial', {})
    state = root.get(str(activity), {}) if isinstance(root, dict) else {}
    if not isinstance(state, dict) or state.get('start') != start:
        return {}
    return state


def _score_at(scores: dict, key: int) -> int:
    """未挑战的分区仍需按顺序下发零分占位."""
    score = scores.get(str(key)) if isinstance(scores, dict) else None
    return score if type(score) is int and 0 < score <= 0xffffffff else 0


def advance_trial_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """客户端按列表下标而非分区编号读取历史, 不能省略未挑战的分区."""
    now = int(time.time())
    pages = []
    for row in activities:
        if (row['template'] != 224 or row.get('state', 1) != 1
                or not row.get('start_time', 0) <= now < row.get('stop_time', now + 1)):
            continue
        activity = row['activity_id']
        games = _catalog().get(activity)
        if games:
            scores = _state(user, activity, _start(row)).get('scores', {})
            stages = [dict(id=key, history_max_score=_score_at(scores, key)) for key in games]
            pages.append((65029, dict(activity_id=activity, stage_list=stages)))
    return pages


def _allows(game: dict, heroes: list[int]) -> bool:
    """区分队长、队友、整队和禁用名单. 固定神格由出战副本覆盖, 不要求大厅已装备."""
    if not 1 <= len(heroes) <= 3:
        return False
    for kind, ids in game['limit_hero']:
        if kind == 1:
            valid = heroes[0] in ids
        elif kind in (2, 3):
            valid = any(key in ids for key in (heroes[1:] if kind == 2 else heroes))
        elif kind == 5:
            valid = not set(ids).intersection(heroes)
        elif kind in (6, 7):
            valid = set(ids).issubset(heroes[1:] if kind == 6 else heroes)
        else:
            valid = kind in (4, 8)
        if not valid:
            return False
    return True


def _rate(game: dict, options: list) -> int:
    """只接受本分区可选的唯一词缀, 固定词缀不参与选项或加分."""
    if len(options) > 1 or options and options[0]['key'] != 1:
        raise ValueError('能力增幅测试战斗选项无效')
    selected = options[0]['value'] if options else []
    if len(set(selected)) != len(selected) or not set(selected).issubset(game['affixes']):
        raise ValueError('能力增幅测试词缀无效')
    if sum(game['affixes'][key][0] for key in selected) > game['limit']:
        raise ValueError('能力增幅测试词缀超限')
    return 100 + sum(game['affixes'][key][1] for key in selected)


def _entry(common: dict, stage: int) -> tuple[dict, dict]:
    """核对关卡与活动归属, 按客户端顺序选第一个开放的子榜, 无榜不妨碍个人挑战."""
    activity = common['activity_id']
    now = int(time.time())
    opened = {row['activity_id']: row for row in build_available_activities() if row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    parent = opened.get(activity, {})
    game = _catalog().get(activity, {}).get(common['dest'])
    if parent.get('template') != 224 or not game or game['stage_id'] != stage:
        raise ValueError('能力增幅测试未开放或关卡不匹配')
    heroes = [member.hero for member in activity_battle_team(common, [])]
    if not _allows(game, heroes):
        raise ValueError('未满足能力增幅测试的编队限制')
    board = next((opened[key] for key in parent.get('sub_activity_id_list', [])
                  if opened.get(key, {}).get('template') == 225), {})
    return game, dict(start=_start(parent), rate=_rate(game, common.get('opts', [])), heroes=heroes,
                      board=board.get('activity_id', 0), board_start=_start(board))


def prepare_advance_trial(user: dict, common: dict, stage: int, team: list) -> dict:
    """只在开战副本上固定超越等级、已装备钥从阶数及指定神格, 大厅配装不变."""
    game, snapshot = _entry(common, stage)
    if not set(snapshot['heroes']).issubset(hero['id'] for hero, _ in owned_characters(user)):
        raise ValueError('能力增幅测试角色未解锁')
    for member in team:
        base = member['hero_base_info']
        base['star'] = game['character']
        if base['servant']['id']:
            base['servant']['stage'] = game['weapon']
        for kind, ids in game['limit_hero']:
            if kind == 8 and ids[0] == base['id']:
                base['using_astrolabe'] = read_client_data(
                    f"require('HeroAstrolabeCfg').get_id_list_by_hero_astrolabe_suit_id"
                    f"[require('HeroCfg')[{ids[0]}].astrolabe[{ids[1]}]]")
    return snapshot


def validate_advance_trial(battle: dict) -> tuple[dict, dict]:
    """重放前复核主活动和开战队伍. 子榜切换后不把上一期的战果记到新榜."""
    game, current = _entry(battle['common'], battle['config']['id'])
    saved = battle.get('advance_trial')
    if not isinstance(saved, dict) or any(saved.get(key) != current[key] for key in ('start', 'rate', 'heroes')):
        raise ValueError('能力增幅测试期次或开战记录不一致')
    if any(saved.get(key) != current[key] for key in ('board', 'board_start')):
        current['board'] = 0
    return game, current


def finish_advance_trial(user: dict, context: tuple, info: dict) -> tuple:
    """普通分区按本地用时衰减, 特殊分区复用对应迭代校验规则. 分开保存个人与当期榜最佳成绩."""
    from .core_challenge import _score
    game, snapshot = context
    activity, key, mode = game['activity_id'], game['id'], game['stage_type']
    seconds = activity_battle_millis(info) // 1000
    if mode <= 3:
        base, rate = game['factors']
        score = max(1, base - rate * seconds)
    else:
        score = _score(mode - 3, True, seconds, snapshot['rate'])
    root = user.setdefault('advance_trial', {})
    state = _state(user, activity, snapshot['start'])
    if not isinstance(root, dict) or not isinstance(state.get('scores', {}), dict):
        raise ValueError('能力增幅测试成绩存档无效')
    root[str(activity)] = state
    state['start'] = snapshot['start']
    scores = state.setdefault('scores', {})
    best = max(score, _score_at(scores, key))
    scores[str(key)] = best
    if snapshot['board']:
        board = (snapshot['board'], snapshot['board_start'])
        if (state.get('board'), state.get('board_start')) != board:
            state.update(board=board[0], board_start=board[1], ranked={})
        ranked = state.get('ranked')
        if not isinstance(ranked, dict) or not isinstance(ranked.get(str(key), {}), dict):
            raise ValueError('能力增幅测试榜单存档无效')
        previous = ranked.get(str(key), {}).get('score', 0)
        if type(previous) is not int or not 0 <= previous <= best:
            raise ValueError('能力增幅测试榜单成绩无效')
        if score > previous:
            ranked[str(key)] = dict(score=score, seconds=seconds, heroes=snapshot['heroes'])
    return 65031, dict(activity_id=activity, id=key, score=score, history_max_score=best)


def advance_trial_board(parent: dict, board: dict) -> tuple:
    """按实际分区类型分组, 仅展示同一子榜内留存的最佳队伍."""
    from .local_rank import _Record
    activity = parent['activity_id']
    games = _catalog().get(activity, {})

    def scores(account: dict) -> dict:
        """检查两层期次、个人成绩上限与历史阵容, 不从当前编队补位."""
        state = _state(account, activity, _start(parent))
        if state.get('board') != board['activity_id'] or state.get('board_start') != _start(board):
            return {}
        ranked = state.get('ranked')
        if not isinstance(ranked, dict):
            return {}
        records = {}
        for key, game in games.items():
            row = ranked.get(str(key))
            if not isinstance(row, dict) or type(row.get('seconds')) is not int:
                continue
            score, heroes = row.get('score'), row.get('heroes')
            if (type(score) is not int or not 0 < score <= _score_at(state.get('scores'), key)
                    or not isinstance(heroes, list) or not 1 <= len(heroes) <= 3
                    or not all(type(hero) is int and 0 < hero <= 0xffffffff for hero in heroes)
                    or len(set(heroes)) != len(heroes) or not _allows(game, heroes)):
                continue
            records[game['stage_type']] = _Record(score, seconds=row.get('seconds'), heroes=tuple(heroes))
        return records

    return tuple(game['stage_type'] for game in games.values()), scores
