"""常规素材与轮盘活动扫荡，复用战斗队伍校验、消耗和奖励结算。"""

from .battle_data import start_battle, settle_battle
from .activity_pt_scroll import activity_pt_scroll_push


SWEEP_STAGE_TYPES = (2, 8, 9, 61)
MAX_SWEEP_TIMES = 10


def sweep_battle(user: dict, request: dict) -> tuple[dict, list[tuple]]:
    """校验扫荡资格，结算允许的关卡并返回前置状态推送。"""
    common = request['common_info']
    stage_type = common['type']
    if stage_type not in SWEEP_STAGE_TYPES:
        raise ValueError('该玩法不支持扫荡')
    if stage_type == 8:
        from .battle_progress import progress
        if not progress(user, 8, common['dest']).get('clear_times'):
            raise ValueError('联合特勤关卡通关后才能扫荡')
    battle, player = start_battle(user, request, max_times=MAX_SWEEP_TIMES)
    battle['reported'] = {'result': 1, 'info': {}}
    values = settle_battle(user, battle, battle['id'])
    pushes = []
    if stage_type == 61:
        pushes.append(activity_pt_scroll_push(user, common['activity_id']))
    return {**values, **player}, pushes
