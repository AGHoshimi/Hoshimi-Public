"""新年接水管的关卡进度和信件奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


ACTIVITY = 303511


@lru_cache(maxsize=1)
def _stages() -> dict[int, dict]:
    """按关卡顺序读取子活动、前置关和信件固定奖励。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivityWaterPipeStageCfg')
        local drops=require('DropCfg')
        local stages={}
        for _,id in ipairs(cfg.all) do
            local stage=cfg[id]
            local drop=drops[stage.stage_reward]
            assert(drop.random_drop=='' and drop.weight_drop=='', '接水管奖励存在随机掉落')
            local rewards={}
            for _,item in ipairs(drop.base_drop) do
                assert(item[3]==100, '接水管奖励概率无效')
                rewards[#rewards+1]={item[1],item[2]}
            end
            stages[#stages+1]={id=id,child=stage.activity_id,previous=stage.pre_id,rewards=rewards}
        end
        return stages
    end)()""")
    return {row['id']: row for row in rows}


def _open(activities: list[dict], child: int = 0) -> bool:
    """登录检查主活动，关卡操作还需通过对应子活动的时间窗口。"""
    now = int(time.time())
    parent_open, child_open = False, child == 0
    for row in activities:
        if row['activity_id'] not in (ACTIVITY, child) or row.get('state', 1) != 1:
            continue
        if row.get('start_time', 0) <= now < row.get('stop_time', now + 1):
            if row['activity_id'] == ACTIVITY and row['template'] == 351:
                parent_open = True
            if row['activity_id'] == child and row['template'] == 357:
                child_open = True
    return parent_open and child_open


def water_pipe_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """只下发通关记录，状态 1 待领，2 已领。"""
    if not _open(activities):
        return []
    saved = user.get('water_pipe', {})
    stages = [{'finish_stage_id': stage, 'stage_reward': saved[str(stage)]}
              for stage in _stages() if saved.get(str(stage)) in (1, 2)]
    return [(86013, {'activity_id': ACTIVITY, 'stage_info_list': stages})]


def water_pipe_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """通关即可解锁下一关，重玩保留原领取状态，信件只发放一次。"""
    stage = _stages().get(request['stage_id'])
    if request['activity_id'] != ACTIVITY or not stage or not _open(build_available_activities(), stage['child']):
        raise ValueError('接水管关卡未开放')
    saved = user.setdefault('water_pipe', {})
    key = str(stage['id'])
    if command == 86014:
        if stage['previous'] and saved.get(str(stage['previous'])) not in (1, 2):
            raise ValueError('接水管前置关未通关')
        saved.setdefault(key, 1)
        return {'result': 0}, []
    if command != 86016 or saved.get(key) != 1:
        raise ValueError('接水管关卡未通关或已领信')
    gains = give_items(user, [{'id': item, 'num': num} for item, num in stage['rewards']])
    saved[key] = 2
    return {'result': 0, 'reward_list': gains}, inventory_pushes(user)
