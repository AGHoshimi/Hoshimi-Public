"""风与闹剧按子活动保存最高分，专用与通用领奖共用积分档位。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .resident_points import point_reward_history, point_reward_index


@lru_cache(maxsize=1)
def _rounds() -> dict[int, list[int]]:
    """保留客户端关卡和档位的显示顺序。"""
    rows = read_client_data("""(function()
        local points=require('ActivityPointRewardCfg')
        local result={}
        for _,child in ipairs(require('ActivityCfg')[81351].sub_activity_list) do
            result[#result+1]={id=child,tiers=points.get_id_list_by_activity_id[child]}
        end
        return result
    end)()""")
    return {row['id']: row['tiers'] for row in rows}


def _opened(activities: list[dict]) -> set[int]:
    """校验主活动和每关的子活动时间窗。"""
    now = int(time.time())
    opened = {row['activity_id']: row['template'] for row in activities if row['template'] in (135, 141)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if opened.get(81351) != 135:
        return set()
    return {child for child in _rounds() if opened.get(child) == 141}


def cowboy_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """未游玩使用客户端约定的负分，逐关恢复最高分与领取标记。"""
    opened = _opened(activities)
    if not opened:
        return []
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    scores = user.get('cowboy', {})
    return [(61013, {'activity_id': child, 'activity_point': scores.get(str(child), -10000),
                     'reward_info': [{'point_id': tier, 'point_reward_state': 2 if tier in history else 1}
                                     for tier in tiers]})
            for child, tiers in _rounds().items() if child in opened]


def cowboy_score(user: dict, child: int) -> int | None:
    """通用积分领奖只使用指定关卡的有效历史分数。"""
    if not 81411 <= child <= 81418:
        return None
    if child not in _opened(build_available_activities()):
        raise ValueError('风与闹剧关卡未开放')
    return user.get('cowboy', {}).get(str(child), -10000)


def cowboy_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """成绩允许负分，重玩只提升最高分，领奖复用常驻积分事务。"""
    if command == 61014:
        child, score = request['activity_id'], request['activity_point']
        if child not in _opened(build_available_activities()) or score <= -10000 or score % 100:
            raise ValueError('风与闹剧关卡未开放或分数无效')
        scores = user.setdefault('cowboy', {})
        scores[str(child)] = max(scores.get(str(child), -10000), score)
        return {'result': 0}, []
    from .resident_data import resident_state
    from .resident_minigames import claim_point_rewards
    point = request['point_id']
    tier = point_reward_index().get(point)
    if command != 61010 or not tier or point not in _rounds().get(tier['activity_id'], []):
        raise ValueError('风与闹剧奖励编号无效')
    rewards = claim_point_rewards(user, resident_state(user), [point], board_only=False)
    return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)
