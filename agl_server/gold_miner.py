"""荒野裂谷的捕食者选角、黄金矿工星级和累计抓取任务。"""

from functools import lru_cache
import json
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .client_text_assets import client_texts
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .regression import advance_regression_tasks


ACTIVITY = 343691


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按关卡读取前置和星级奖励，角色加成只计入提高分数的技能。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivityGodEaterGoldminerStageCfg')
        local heroes=require('ActivityGodEaterGoldminerHeroCfg')
        local props=require('GameFishCfg')
        local result={stages={},roles={},props={}}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            assert(#row.reward==#row.score, '黄金矿工星级奖励配置无效')
            result.stages[#result.stages+1]={id=id,previous=row.pre_stage,score=row.score,
                first=row.first_reward,rewards=row.reward}
        end
        for _,id in ipairs(heroes.all) do
            local boost=id==1045 and heroes[id].skill_param or 1
            result.roles[#result.roles+1]={id=id,percent=math.floor(boost*100+0.5)}
        end
        for _,id in ipairs(props.all) do
            if id>=8 and id<=17 then
                result.props[#result.props+1]={id=id,score=props[id].score}
            end
        end
        return result
    end)()""")
    return {name: {row['id']: row for row in group} for name, group in rows.items()}


def _opened(activities: list[dict]) -> dict[int, int]:
    """分开验证选角入口、关卡与联动任务的开放状态。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities if row['template'] in (367, 369, 370)
            and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def gold_miner_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """首次登录角色为零，已通过的关卡按配置顺序恢复最高星级。"""
    if _opened(activities).get(ACTIVITY) != 369:
        return []
    saved = user.get('gold_miner', {})
    stars = saved.get('stars', {})
    info = [{'stage_id': stage, 'star': stars[str(stage)]} for stage in _catalog()['stages'] if stars.get(str(stage))]
    return [(87007, {'activity_id': ACTIVITY, 'data': {'role': saved.get('role', 0), 'info': info}})]


@lru_cache(maxsize=8)
def _stage_limits(stage_id: int) -> dict[int, int]:
    """从匹配客户端的关卡文本统计可抓物件, 反弹装置不计入捕获清单."""
    assets = client_texts(f'goldminerleveldata/{stage_id}.ys')
    raw = assets.get(str(stage_id))
    if raw is None:
        raise ValueError('客户端缺少黄金矿工关卡文本')
    level = json.loads(raw)
    if (not isinstance(level, dict) or type(level.get('levelId')) is not int
            or level['levelId'] != stage_id or not isinstance(level.get('fishes'), list)
            or not level['fishes']):
        raise ValueError('黄金矿工关卡文本无效')
    limits = {}
    props = _catalog()['props']
    for item in level['fishes']:
        key = item.get('fishId') if isinstance(item, dict) else None
        if type(key) is not int or key != 7 and key not in props:
            raise ValueError('黄金矿工关卡物件无效')
        if key != 7:
            limits[key] = limits.get(key, 0) + 1
    return limits


def _catches(request: dict, stage: dict, role: dict) -> dict:
    """按关卡限制捕获数量, 星级须在无加成和全程加成的分数区间内."""
    catches = {}
    score = 0
    limits = _stage_limits(stage['id'])
    for item in request['prop_list']:
        key, amount = item['item_id'], item['num']
        prop = _catalog()['props'].get(key)
        if (not prop or type(amount) is not int or not 0 < amount <= limits.get(key, 0)
                or key in catches):
            raise ValueError('黄金矿工捕获清单无效')
        catches[key] = amount
        score += prop['score'] * amount
    star = request['star']
    minimum = sum(score >= threshold for threshold in stage['score'])
    maximum = sum(score * role['percent'] >= threshold * 100 for threshold in stage['score'])
    if not minimum <= star <= maximum:
        raise ValueError('黄金矿工星级与抓取分数不符')
    return catches


def gold_miner_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """保存选角或结算本场抓取，首通奖励和新增星级奖励随成绩一起提交。"""
    opened = _opened(build_available_activities())
    if request['activity_id'] != ACTIVITY or opened.get(ACTIVITY) != 369:
        raise ValueError('黄金矿工活动未开放')
    catalog = _catalog()
    saved = user.setdefault('gold_miner', {})
    if command == 87010:
        if request['role_id'] not in catalog['roles']:
            raise ValueError('黄金矿工角色无效')
        saved['role'] = request['role_id']
        return {'result': 0}, []
    stage_id, star = request['stage_id'], request['star']
    role = catalog['roles'].get(saved.get('role'))
    stage = catalog['stages'].get(stage_id)
    if command != 87008 or not role or not stage or opened.get(stage_id) != 370:
        raise ValueError('黄金矿工未选择角色或关卡未开放')
    stars = saved.setdefault('stars', {})
    if stage['previous'] and not stars.get(str(stage['previous'])):
        raise ValueError('黄金矿工前置关卡未完成')
    catches = _catches(request, stage, role)
    totals = saved.setdefault('catches', {})
    for item, count in catches.items():
        totals[str(item)] = min(0xffffffff, totals.get(str(item), 0) + count)
    previous = stars.get(str(stage_id), 0)
    if not 0 <= previous <= len(stage['rewards']):
        raise ValueError('黄金矿工星级记录无效')
    pairs = []
    changed = False
    if star > previous:
        stars[str(stage_id)] = star
        if not previous:
            pairs.extend(stage['first'])
            changed = advance_regression_tasks(user, 320002, 1, 0)
        for rewards in stage['rewards'][previous:star]:
            pairs.extend(rewards)
    gains = give_items(user, [{'id': item, 'num': num} for item, num in pairs]) if pairs else []
    pushes = inventory_pushes(user) if gains else []
    if changed or opened.get(340001) == 367:
        from .gameplay_data import task_data
        pushes.append((28001, task_data(user)))
    return {'result': 0, 'reward_list': gains}, pushes
