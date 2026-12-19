"""雪球大作战的入场券、单局结算和最高分。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


ACTIVITY = 202341


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按行解析单位编号，初始雪人和各类随机目标分别计算数量上限。"""
    catalog = read_client_data("""(function()
        local stages,units=require('SnowballGameCfg'),require('SnowballGameUnitCfg')
        local settings=require('GameSetting')
        local scores=settings.activity_snowball_score.value
        local lanes=settings.activity_snowball_score_row_bonus.value
        local accuracy=settings.activity_snowball_score_acc_bonus.value
        local result={players=units.get_id_list_by_unit_type[0],stages={},
            bonus=settings.activity_snowball_score_countdown_bonus.value[1],step=accuracy[2]-accuracy[1]}
        for _,id in ipairs(stages.all) do
            local row=stages[id]
            local stage={id=id,child=row.activity_id,previous=row.level_unlock,time=row.time_limit,
                costs=row.level_cost,guests=row.hero_id,limits={},targets={},thresholds=row.level_score,
                rewards=row.level_reward,factor=math.floor(settings.activity_snowball_score_difficulty_factor.value[row.level_mode]*100+0.5)}
            local function target(base,lane,group)
                local unit=units[base*100+lane] or units[base]
                stage.targets[#stage.targets+1]={id=unit.id,group=group,
                    points=scores[unit.unit_type]+lanes[lane]+accuracy[1]}
            end
            for group,pool in ipairs({row.enemy_normal,row.enemy_reward,row.enemy_punish}) do
                stage.limits[group]=row.enemy_set[group][1]
                for _,base in ipairs(pool) do
                    for lane=1,3 do target(base,lane,group) end
                end
            end
            for lane,positions in ipairs(row.snowman_pos) do
                local counts={}
                for _,pos in ipairs(positions) do counts[pos[1]]=(counts[pos[1]] or 0)+1 end
                for base,count in pairs(counts) do
                    stage.limits[#stage.limits+1]=count
                    target(base,lane,#stage.limits)
                end
            end
            assert(result.step>0 and (#stage.rewards==#stage.thresholds+1 or #stage.rewards==0), '雪球积分配置无效')
            result.stages[#result.stages+1]=stage
        end
        return result
    end)()""")
    catalog['stages'] = {stage['id']: stage for stage in catalog['stages']}
    for stage in catalog['stages'].values():
        stage['targets'] = {target['id']: target for target in stage['targets']}
    return catalog


def _opened(activities: list[dict], child: int = 0) -> bool:
    """主活动开放时恢复历史，操作另校验本关的子活动。"""
    now = int(time.time())
    main, available = False, not child
    for row in activities:
        if row['activity_id'] not in (ACTIVITY, child) or row.get('state', 1) != 1:
            continue
        if row.get('start_time', 0) <= now < row.get('stop_time', now + 1):
            main |= row['activity_id'] == ACTIVITY and row['template'] == 234
            available |= row['activity_id'] == child and row['template'] == 248
    return main and available


def snowball_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """零分也算已玩，允许客户端解锁对应的困难关卡。"""
    if not _opened(activities):
        return []
    scores = user.get('snowball', {}).get('scores', {})
    rows = [{'stage_id': key, 'max_score': scores[str(key)]}
            for key in _catalog()['stages'] if str(key) in scores]
    return [(65427, {'activity_id': ACTIVITY, 'stage_list': rows})]


def _check_score(stage: dict, request: dict) -> None:
    """用命中行、剩余秒数和难度反算爆头次数，嘉宾命中不计分。"""
    catalog = _catalog()
    elapsed = request['use_seconds']
    if request['hero_id'] not in catalog['players'] or not 0 <= elapsed <= stage['time']:
        raise ValueError('雪球角色或用时无效')
    limits = stage['limits'].copy()
    points = (stage['time'] - elapsed) * catalog['bonus']
    hits, guest = 0, False
    seen = set()
    for row in request['enemy_list']:
        key, count = row['id'], row['count']
        if key in seen:
            raise ValueError('雪球命中记录重复')
        seen.add(key)
        if key in stage['guests']:
            if guest:
                raise ValueError('雪球嘉宾重复')
            guest = True
            continue
        target = stage['targets'].get(key)
        if not target or not 0 < count <= limits[target['group'] - 1]:
            raise ValueError('雪球命中目标或数量无效')
        limits[target['group'] - 1] -= count
        points += target['points'] * count
        hits += count
    if not guest or not any((stage['factor'] * (points + heads * catalog['step']) + 99) // 100 == request['score']
                            for heads in range(hits + 1)):
        raise ValueError('雪球积分与命中记录不符')


def snowball_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """入场扣券并替换放弃的对局，每局只结算一次，按本场分数发放对应档奖励。"""
    key = request['stage_id']
    stage = _catalog()['stages'].get(key)
    if request['activity_id'] != ACTIVITY or not stage or not _opened(build_available_activities(), stage['child']):
        raise ValueError('雪球关卡未开放')
    saved = user.setdefault('snowball', {})
    scores = saved.setdefault('scores', {})
    if stage['previous'] and str(stage['previous']) not in scores:
        raise ValueError('雪球前置关卡未完成')
    if command == 65422:
        costs = [{'id': item, 'num': num} for item, num in stage['costs']]
        if costs:
            spend_items(user, costs)
        saved['playing'] = key
        return {'result': 0}, inventory_pushes(user) if costs else []
    if command != 65424 or saved.get('playing') != key:
        raise ValueError('雪球对局不存在')
    _check_score(stage, request)
    del saved['playing']
    score = request['score']
    scores[str(key)] = max(scores.get(str(key), 0), score)
    pushes = []
    if stage['rewards']:
        tier = sum(score > limit for limit in stage['thresholds'])
        item, num = stage['rewards'][tier]
        give_items(user, [{'id': item, 'num': num}])
        pushes.extend(inventory_pushes(user))
    from .gameplay_data import task_data
    pushes.append((28001, task_data(user)))
    return {'result': 0}, pushes
