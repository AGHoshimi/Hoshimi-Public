"""连连看三期关卡、道具消耗和按难度结算的积分奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """将前置活动与奖励难度展开成可匹配的关卡编号，保留配置顺序。"""
    data = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local levels=require('ActivityLinkGameCfg')
        local rewards=require('ActivityLinkGameRewardCfg')
        local goods=require('ActivityLinkGameGoodsCfg')
        local conditions=require('ConditionCfg')
        local result={levels={},rewards={},goods={}}
        local parents={}
        for _,id in ipairs(activities.get_id_list_by_activity_template[211]) do
            for _,child in ipairs(activities[id].sub_activity_list) do
                if activities[child].activity_template==212 then parents[child]=id end
            end
        end
        local function matches(child,difficulty)
            local ids={}
            for _,id in ipairs(levels.get_id_list_by_activity_id[child] or {}) do
                if difficulty==0 or levels[id].difficult==difficulty then table.insert(ids,id) end
            end
            assert(child==0 or #ids>0)
            return ids
        end
        for _,id in ipairs(levels.all) do
            local row=levels[id]
            table.insert(result.levels,{id=id,child=row.activity_id,parent=assert(parents[row.activity_id]),
                prior=matches(row.pre_stage,0),tools=row.property_limit,seconds=row.time_limit,maximum=row.total_score})
        end
        for _,id in ipairs(rewards.all) do
            local row=rewards[id]
            local rule=conditions[row.condition]
            assert(rule.type==2501)
            table.insert(result.rewards,{id=id,child=row.activity_id,parent=assert(parents[row.activity_id]),
                stages=matches(row.activity_id,rule.params[1]),need=rule.params[2],items=row.item_list})
        end
        for _,id in ipairs(goods.all) do
            local row=goods[id]
            table.insert(result.goods,{id=id,coin=row.coin_id,cost=row.coin_num})
        end
        return result
    end)()""")
    return {name: {row['id']: row for row in rows} for name, rows in data.items()}


def _active(activities: list[dict]) -> dict:
    """只保留当前开放的主活动和关卡活动。"""
    now = int(time.time())
    return {row['activity_id']: row for row in activities if row['template'] in (211, 212)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _entry(active: dict, group: str, key: int) -> dict:
    """要求请求与当前排期、主子活动归属及配置一致。"""
    row = _catalog()[group].get(key)
    if not row:
        raise ValueError('连连看编号无效')
    parent = active.get(row['parent'], {})
    if (parent.get('template') != 211 or active.get(row['child'], {}).get('template') != 212
            or row['child'] not in parent.get('sub_activity_id_list', [])):
        raise ValueError('连连看活动未开放')
    return row


def _records(user: dict) -> tuple[dict, dict]:
    """缺档初始化空记录，拒绝覆盖不合法的分数和领奖历史。"""
    state = user.get('dorm_link', {})
    if not isinstance(state, dict):
        raise ValueError('连连看存档无效')
    scores, claimed = state.get('scores', {}), state.get('claimed', {})
    if not isinstance(scores, dict) or not isinstance(claimed, dict):
        raise ValueError('连连看记录无效')
    for group, records in (('levels', scores), ('rewards', claimed)):
        for key, value in records.items():
            row = _catalog()[group].get(int(key))
            if not row or str(row['id']) != key or type(value) is not int:
                raise ValueError('连连看记录无效')
            if not (0 <= value <= row['maximum'] if group == 'levels' else value == 1):
                raise ValueError('连连看记录值无效')
    return scores, claimed


def dorm_link_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按主活动恢复本期已结算关卡与领取记录，零分通关也要保留。"""
    pushes = []
    for key, activity in _active(activities).items():
        if activity['template'] != 211:
            continue
        cfg = _catalog()
        if not any(row['parent'] == key for row in cfg['levels'].values()):
            continue
        scores, claimed = _records(user)
        levels = [{'id': stage, 'point': scores[str(stage)]} for stage, row in cfg['levels'].items()
                  if row['parent'] == key and str(stage) in scores]
        awards = [reward for reward, row in cfg['rewards'].items()
                  if row['parent'] == key and str(reward) in claimed]
        pushes.append((65201, {'activity_id': key, 'link_game': levels, 'receive_reward': awards}))
    return pushes


def _clear(user: dict, active: dict, scores: dict, request: dict) -> list:
    """客户端 remain_time 字段为已用秒数，按本局道具次数扣费，历史分数取最高。"""
    stage = _entry(active, 'levels', request['id'])
    if request['remain_time'] > stage['seconds'] or request['point'] > stage['maximum']:
        raise ValueError('连连看成绩超出范围')
    if stage['prior'] and not any(str(key) in scores for key in stage['prior']):
        raise ValueError('连连看前置未达成')
    costs = {}
    for item in request['item_list']:
        key = item['id']
        good = _catalog()['goods'].get(key)
        if not stage['tools'] or not good or key in costs or not item['num']:
            raise ValueError('连连看道具无效')
        costs[key] = {'id': good['coin'], 'num': good['cost'] * item['num']}
    if costs:
        spend_items(user, list(costs.values()))
    key = str(stage['id'])
    scores[key] = max(scores.get(key, 0), request['point'])
    return inventory_pushes(user) if costs else []


def dorm_link_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """同一事务内结算关卡或整批校验一个主活动的领奖资格，再一次发奖。"""
    active = _active(build_available_activities())
    scores, claimed = _records(user)
    response = {'result': 0}
    if command == 65210:
        pushes = _clear(user, active, scores, request)
    else:
        ids = [request['reward_id']] if command == 65212 else request['reward_id']
        if not ids or len(set(ids)) != len(ids):
            raise ValueError('连连看领奖列表为空或重复')
        rewards = []
        parent = None
        for key in ids:
            row = _entry(active, 'rewards', key)
            if str(key) in claimed or parent not in (None, row['parent']):
                raise ValueError('连连看奖励已领取或跨期')
            if not any(scores.get(str(stage), -1) >= row['need'] for stage in row['stages']):
                raise ValueError('连连看未达领奖分数')
            parent = row['parent']
            rewards.extend({'id': item, 'num': count} for item, count in row['items'])
        response['reward_list'] = give_items(user, rewards)
        claimed.update({str(key): 1 for key in ids})
        pushes = inventory_pushes(user)
    user.setdefault('dorm_link', {}).update(scores=scores, claimed=claimed)
    return response, pushes
