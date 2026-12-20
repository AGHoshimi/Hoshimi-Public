"""义体缉查的分区战绩、重置、词缀选择和累计挑战奖励."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items, item_catalog
from .profile_likes import profile_snapshot


@lru_cache(maxsize=1)
def area_battle_catalog() -> dict[int, dict]:
    """保留分区顺序和真实难度编号, 兼容仅有第二难度的版本."""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local areas=require('ActivityAreaBattleCfg')
        local result={}
        for _,id in ipairs(areas.all) do
            local row=areas[id]
            local parent=activities.get_id_list_by_sub_activity_list[id][1]
            local stages={}
            for difficulty,group in ipairs(row.stage_id) do
                for _,stage in ipairs(group) do
                    stages[#stages+1]={stage,difficulty}
                end
            end
            local rewards=type(row.reward_list)=='table' and row.reward_list or {}
            result[#result+1]={id=id,parent=parent,stages=stages,buffs=row.buff_list,rewards=rewards}
        end
        return result
    end)()""")
    return {row['id']: dict(parent=row['parent'], stages=dict(row['stages']),
                            buffs=dict(row['buffs']), rewards=dict(row['rewards'])) for row in rows}


def _active(activities: list[dict]) -> dict:
    """只索引开放的主活动和无模板的分区, 具体归属再按客户端目录核对."""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities
            if row['template'] in (0, 342) and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _number(value) -> bool:
    """战绩仅接受协议范围内的非负整数."""
    return type(value) is int and 0 <= value <= 0xffffffff


def _ids(values) -> bool:
    """校验编号数组, 禁止重复和隐式转换."""
    return (isinstance(values, list) and all(_number(i) and i for i in values)
            and len(values) == len(set(values)))


def _page(user: dict, key: int, cfg: dict) -> tuple[dict, dict]:
    """从存档投影当前分区, 校验难度与关卡归属并建立关卡索引."""
    root = user.get('area_battle', {})
    saved = root.get(str(key), {}) if isinstance(root, dict) else None
    if not isinstance(saved, dict):
        raise ValueError('分区存档无效')
    page = {name: saved.get(name, 0) for name in ('challenge_value', 'max_challenge_value', 'acc_challenge_value')}
    history = saved.get('got_challenge_reward_list', [])
    if not all(map(_number, page.values())) or not _ids(history) or not set(history) <= cfg['rewards'].keys():
        raise ValueError('分区成绩或领取历史无效')
    groups = saved.get('difficult_info_list', [])
    if not isinstance(groups, list):
        raise ValueError('分区难度存档无效')
    seen, stages = set(), {}
    for group in groups:
        level = group.get('difficult_level') if isinstance(group, dict) else None
        if (not _number(level) or level not in cfg['stages'].values() or level in seen
                or not isinstance(group.get('stage_info_list'), list)):
            raise ValueError('分区难度无效')
        seen.add(level)
        for row in group['stage_info_list']:
            stage = row.get('stage_id') if isinstance(row, dict) else None
            if (not _number(stage) or cfg['stages'].get(stage) != level or stage in stages
                    or not _number(row.get('point', 0)) or not _ids(row.get('used_hero_list', []))):
                raise ValueError('分区关卡记录无效')
            stages[stage] = row
    page.update(activity_id=key, difficult_info_list=groups, got_challenge_reward_list=history)
    return page, stages


def area_battle_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """按每个主活动下发所属分区, 关闭或损坏的分区不暴露成绩."""
    if not any(row['template'] == 342 for row in activities):
        return []
    opened = _active(activities)
    groups = {}
    for key, cfg in area_battle_catalog().items():
        parent = cfg['parent']
        if opened.get(parent) != 342:
            continue
        try:
            page, _ = _page(user if opened.get(key) == 0 else {}, key, cfg)
        except ValueError:
            page, _ = _page({}, key, cfg)
        groups.setdefault(parent, []).append(page)
    return [(83221, dict(activity_id=parent, area_battle_data_list=pages)) for parent, pages in groups.items()]


def _reset(cfg: dict, stages: dict, affixes: dict, ids: list) -> None:
    """重置同难度的一个或多个关卡, 清除该难度最后一关的词缀, 保留累计挑战值."""
    if not ids or not _ids(ids) or any(i not in stages for i in ids):
        raise ValueError('重置关卡未记录或编号重复')
    level = cfg['stages'][ids[0]]
    if any(cfg['stages'][i] != level for i in ids):
        raise ValueError('不能跨难度重置')
    for stage in ids:
        stages[stage].update(point=0, used_hero_list=[])
    for stage in cfg['buffs']:
        if cfg['stages'][stage] == level:
            affixes.pop(str(stage), None)


def _select(cfg: dict, stages: dict, affixes: dict, request: dict) -> None:
    """每个词缀消耗一点, 排除当前关及其它难度, 允许清空选择."""
    stage, ids = request['stage_id'], request['affix_list']
    if stage not in cfg['buffs'] or not _ids(ids) or not set(ids).issubset(cfg['buffs'][stage]):
        raise ValueError('分区词缀归属无效')
    budget = sum(row.get('point', 0) for key, row in stages.items()
                 if key != stage and cfg['stages'][key] == cfg['stages'][stage])
    if len(ids) > budget:
        raise ValueError('分区词缀点数不足')
    affixes[str(stage)] = list(ids)


def area_battle_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """分区请求只修改对应存档, 根据累计挑战值整批发奖并登记历史."""
    key = request['activity_id']
    cfg = area_battle_catalog().get(key)
    opened = _active(build_available_activities())
    if not cfg or opened.get(key) != 0 or opened.get(cfg['parent']) != 342:
        raise ValueError('分区未开放')
    page, stages = _page(user, key, cfg)
    saved = user.setdefault('area_battle', {}).setdefault(str(key), {})
    if command in (83222, 83228):
        affixes = saved.setdefault('affixes', {})
        if not isinstance(affixes, dict):
            raise ValueError('分区词缀存档无效')
        if command == 83222:
            _reset(cfg, stages, affixes, request['stage_id_list'])
        else:
            _select(cfg, stages, affixes, request)
        return {'result': 0}, []
    ids = request['target_score_list']
    history = page['got_challenge_reward_list']
    if command != 83224 or not ids or not _ids(ids) or set(ids).intersection(history):
        raise ValueError('分区领奖列表无效或已领取')
    items = []
    for target in ids:
        if target not in cfg['rewards'] or page['acc_challenge_value'] < target:
            raise ValueError('分区奖励不存在或累计挑战值不足')
        items.extend(dict(id=item, num=num) for item, num in cfg['rewards'][target])
    gains = give_items(user, items)
    saved['got_challenge_reward_list'] = history + ids
    pushes = inventory_pushes(user)
    if any(item_catalog()[item['id']]['type'] == 13 for item in gains):
        pushes.append((32009, profile_snapshot(user)))
    return dict(result=0, reward_list=gains), pushes
