"""义体缉查的分区战斗、队伍锁定、词缀和累计挑战奖励."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .activity_battle import activity_battle_hero, activity_battle_millis, activity_battle_team
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items, item_catalog
from .profile_likes import profile_snapshot


@lru_cache(maxsize=1)
def area_battle_catalog() -> dict[int, dict]:
    """读取分区、关卡前置、试用模板与计分参数, 保留仅有第二难度的版本."""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local areas=require('ActivityAreaBattleCfg')
        local battles=require('BattleAreaBattleCfg')
        local conditions=require('ConditionCfg')
        local setting=require('GameSetting')
        local args={}
        for index=1,5 do args[index]=tonumber(setting['activity_area_battle_challenge_arg'..index].value) end
        local result={}
        for _,id in ipairs(areas.all) do
            local row=areas[id]
            local parent=activities.get_id_list_by_sub_activity_list[id][1]
            local stages={}
            for difficulty,group in ipairs(row.stage_id) do
                for _,stage in ipairs(group) do
                    local game=battles[stage]
                    local required={}
                    if type(game.unlock_condition)=='table' then
                        for _,key in ipairs(game.unlock_condition) do
                            local condition=conditions[key]
                            required[#required+1]=condition.type==12501 and condition.params[1]==parent and condition.params[2] or -1
                        end
                    end
                    stages[#stages+1]={stage,difficulty,required}
                end
            end
            local rewards=type(row.reward_list)=='table' and row.reward_list or {}
            result[#result+1]={id=id,parent=parent,stages=stages,buffs=row.buff_list,rewards=rewards,
                trials=row.hero,points=setting.activity_area_battle_point_arg.value,args=args}
        end
        return result
    end)()""")
    return {row['id']: dict(parent=row['parent'], stages={stage: level for stage, level, _ in row['stages']},
                            required={stage: deps for stage, _, deps in row['stages']}, trials=row['trials'],
                            points=row['points'], args=row['args'], buffs=dict(row['buffs']),
                            rewards=dict(row['rewards'])) for row in rows}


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


def _check_affixes(cfg: dict, stages: dict, stage: int, ids: list) -> None:
    """每个词缀消耗一点, 排除当前关及其它难度, 允许清空选择."""
    if stage not in cfg['buffs'] or not _ids(ids) or not set(ids).issubset(cfg['buffs'][stage]):
        raise ValueError('分区词缀归属无效')
    budget = sum(row.get('point', 0) for key, row in stages.items()
                 if key != stage and cfg['stages'][key] == cfg['stages'][stage])
    if len(ids) > budget:
        raise ValueError('分区词缀点数不足')


def _active_area(user: dict, key: int) -> tuple[dict, dict, dict]:
    """核对分区和主活动的开放窗口并读取同一份分区状态."""
    cfg = area_battle_catalog().get(key)
    opened = _active(build_available_activities())
    if not cfg or opened.get(key) != 0 or opened.get(cfg['parent']) != 342:
        raise ValueError('分区未开放')
    page, stages = _page(user, key, cfg)
    return cfg, page, stages


def _battle_context(user: dict, common: dict) -> tuple:
    """按实际角色核对同难度占用, 已通关关卡只能沿用原队或重置后重组."""
    key, stage = common['activity_id'], common['dest']
    cfg, page, stages = _active_area(user, key)
    level = cfg['stages'].get(stage)
    if not level or any(prev not in stages for prev in cfg['required'][stage]):
        raise ValueError('分区关卡不属于当前分区或前置未通过')
    team = activity_battle_team(common, cfg['trials'])
    used = [member.selected for member in team]
    identities = {member.hero for member in team}
    for other, row in stages.items():
        if cfg['stages'][other] != level:
            continue
        locked = row.get('used_hero_list', [])
        if other == stage:
            if locked and set(locked) != set(used):
                raise ValueError('分区关卡必须重置后才能更换队伍')
        elif any(activity_battle_hero(hero, 2 if hero > 10000 else 1, cfg['trials']) in identities
                 for hero in locked):
            raise ValueError('修正者已在同难度的其他关卡锁定')
    saved = user.get('area_battle', {}).get(str(key), {})
    revision = saved.get('revision', 0)
    if not _number(revision):
        raise ValueError('分区重置序号无效')
    if stage in cfg['buffs']:
        affixes = saved.get('affixes', {})
        if not isinstance(affixes, dict):
            raise ValueError('分区词缀存档无效')
        _check_affixes(cfg, stages, stage, affixes.get(str(stage), []))
    return cfg, page, stages, team, revision


def prepare_area_battle(user: dict, common: dict) -> int:
    """固定开战时的分区版本, 队伍和词缀在结算前不得重置."""
    return _battle_context(user, common)[-1]


def _area_points(cfg: dict, stage: int, elapsed: int) -> int:
    """普通关按配置毫秒边界给点, 终关本地按难度基分减秒数并使用配置下限."""
    if stage not in cfg['buffs']:
        return next((value for limit, value in cfg['points'] if elapsed <= limit * 1000), 3)
    normal, slow, minimum, hard, fast = cfg['args']
    base, decay = (normal, slow) if cfg['stages'][stage] == 1 else (hard, fast)
    return max(minimum, base - elapsed * decay // 1000)


def settle_area_battle(user: dict, battle: dict, won: bool, info: dict) -> tuple[bool, list]:
    """胜利锁定队伍并更新本关最高及终关累计, 重置过的记录不能再次取得首通掉落."""
    common = battle['common']
    cfg, page, stages, team, revision = _battle_context(user, common)
    stage = common['dest']
    if battle.get('area_revision') != revision or battle['config']['id'] != stage:
        raise ValueError('分区战斗已重置或关卡不匹配')
    if not won:
        return False, []
    points = _area_points(cfg, stage, activity_battle_millis(info))
    level = cfg['stages'][stage]
    saved = user.setdefault('area_battle', {}).setdefault(str(common['activity_id']), {})
    groups = page['difficult_info_list']
    row = stages.get(stage)
    first = row is None
    if first:
        group = next((entry for entry in groups if entry['difficult_level'] == level), None)
        if group is None:
            group = dict(difficult_level=level, stage_info_list=[])
            groups.append(group)
        row = dict(stage_id=stage)
        group['stage_info_list'].append(row)
    row.update(point=max(row.get('point', 0), points), used_hero_list=[member.selected for member in team])
    if stage in cfg['buffs']:
        if points > page['max_challenge_value']:
            saved['best_heroes'] = [member.hero for member in team]
        page.update(challenge_value=points, max_challenge_value=max(page['max_challenge_value'], points),
                    acc_challenge_value=min(0xffffffff, page['acc_challenge_value'] + points))
    saved.update({name: value for name, value in page.items() if name != 'activity_id'})
    return first, [(83227, dict(area_battle_data=page))]


def area_battle_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """重置或改选时使旧战斗失效, 领奖只按分区累计挑战值整批发放."""
    key = request['activity_id']
    cfg, page, stages = _active_area(user, key)
    saved = user.setdefault('area_battle', {}).setdefault(str(key), {})
    if command in (83222, 83228):
        affixes = saved.setdefault('affixes', {})
        if not isinstance(affixes, dict):
            raise ValueError('分区词缀存档无效')
        if command == 83222:
            _reset(cfg, stages, affixes, request['stage_id_list'])
        else:
            stage, ids = request['stage_id'], request['affix_list']
            _check_affixes(cfg, stages, stage, ids)
            affixes[str(stage)] = list(ids)
        revision = saved.get('revision', 0)
        if not _number(revision) or revision == 0xffffffff:
            raise ValueError('分区重置序号无效')
        saved['revision'] = revision + 1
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
