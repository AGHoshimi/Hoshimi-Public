"""弹幕躲避的活动入口、单人试用队伍、原生成绩与通关积分任务."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def dodge_barrage_catalog() -> dict:
    """仅登记活动选关表实际引用的地图, 保留前置及试用模板配对."""
    return read_client_data('''(function()
        local result={entries={},tasks={}};local parents={}
        local c=require('ActivityDodgeBarrageCfg');local battles=require('BattleDodgeBarrageCfg')
        for _,id in ipairs(c.all) do
            local row=c[id];local b=battles[row.stage_id];local trials={}
            for i=2,#b.hero_list[1],2 do trials[#trials+1]=b.hero_list[1][i] end
            parents[row.activity_id]=true
            result.entries[#result.entries+1]={stage=row.stage_id,child=row.sub_activity_id,
                parent=row.activity_id,previous=row.pre,trials=trials}
        end
        c=require('AssignmentCfg')
        for _,id in ipairs(c.all) do local row=c[id]
            if row and row.condition==50421 and parents[row.activity_id] then
                result.tasks[#result.tasks+1]={id=id,activity=row.activity_id,
                    stage=row.additional_parameter[1],score=row.additional_parameter[2],need=row.need}
            end
        end
        return result
    end)()''')


def _progress(user: dict, stage: int) -> dict:
    """只读指定地图的有效存档, 不把损坏数据当成未通关."""
    records = user.get('battle_progress', {})
    if not isinstance(records, dict):
        raise ValueError('弹幕躲避记录无效')
    saved = records.get(f'81:{stage}', {})
    if not isinstance(saved, dict):
        raise ValueError('弹幕躲避记录无效')
    for field in ('clear_times', 'max_point', 'clear_point'):
        value = saved.get(field, 0)
        if type(value) is not int or not 0 <= value < 2**32:
            raise ValueError('弹幕躲避记录无效')
    if saved.get('clear_point', 0) > saved.get('max_point', 0):
        raise ValueError('弹幕躲避记录无效')
    if type(saved.get('last_battle', 0)) is not int or not 0 <= saved.get('last_battle', 0) < 2**63:
        raise ValueError('弹幕躲避记录无效')
    return saved


def _opened(activities: list[dict]) -> set[int]:
    """按本次活动排期检查主子活动, 不缓存开放结果."""
    now = int(time.time())
    return {a['activity_id'] for a in activities if a.get('state', 1) == 1
            and a.get('start_time', 0) <= now < a.get('stop_time', now + 1)}


def prepare_dodge_barrage(user: dict, common: dict) -> dict:
    """校验活动、顺序前置以及唯一可用位置上的配置试用角色."""
    row = next((r for r in dodge_barrage_catalog()['entries']
                if r['stage'] == common['dest'] and r['parent'] == common.get('activity_id')), None)
    if row is None or common['type'] != 81:
        raise ValueError('弹幕躲避活动或关卡不匹配')
    opened = _opened(build_available_activities())
    if row['parent'] not in opened or row['child'] not in opened:
        raise ValueError('弹幕躲避活动未开放')
    if (common.get('battle_times') or 1) != 1:
        raise ValueError('弹幕躲避不支持多倍')
    _progress(user, row['stage'])
    if row['previous']:
        previous = _progress(user, row['previous'])
        if not previous.get('clear_times') or not previous.get('max_point'):
            raise ValueError('弹幕躲避前置关卡未通关')
    heroes = common.get('hero_list')
    if (not isinstance(heroes, list) or not 1 <= len(heroes) <= 3
            or any(not isinstance(h, dict) for h in heroes)
            or heroes[0].get('hero_type') != 2 or heroes[0].get('hero_id') not in row['trials']
            or any(h.get('hero_id', 0) != 0 for h in heroes[1:])):
        raise ValueError('弹幕躲避队伍不符合试用规则')
    return row


def dodge_barrage_score(report: dict) -> int:
    """从原生记录 78 读取本局分数, 退出返回零且不产生通关成绩."""
    if report.get('result') not in (1, 2):
        return 0
    info = report.get('info')
    if not isinstance(info, dict):
        raise ValueError('弹幕躲避原生分数无效')
    ids, values = info.get('14', []), info.get('15', [])
    if (not isinstance(ids, list) or not isinstance(values, list) or len(ids) != len(values)
            or any(type(n) is not int or not 0 <= n <= 2147483647 for n in ids + values)
            or len(ids) != len(set(ids))):
        raise ValueError('弹幕躲避原生分数无效')
    return dict(zip(ids, values)).get(78, 0)


def validate_dodge_barrage(user: dict, battle: dict) -> dict:
    """结算和重放均校验真实地图, 写入前验证原生分数结构."""
    row = prepare_dodge_barrage(user, battle['common'])
    if battle['config'].get('id') != row['stage']:
        raise ValueError('弹幕躲避战斗快照不匹配')
    if battle.get('reported') is not None:
        dodge_barrage_score(battle['reported'])
    return row


def complete_dodge_barrage(user: dict, battle: dict, progress: dict) -> None:
    """分别保存单局最高与胜利最高分, 避免失败高分拼接通关任务."""
    validate_dodge_barrage(user, battle)
    progress['last_battle'] = battle['id']
    if battle['reported']['result'] in (1, 2):
        progress['max_point'] = max(progress.get('max_point', 0), dodge_barrage_score(battle['reported']))
    if battle['reported']['result'] == 1:
        progress['clear_point'] = max(progress.get('clear_point', 0), dodge_barrage_score(battle['reported']))


def update_dodge_barrage_tasks(user: dict) -> None:
    """按各地图的胜利成绩恢复 50421 任务, 已领取任务保持原标记."""
    from .task_progress import advance_activity_task
    opened = _opened(build_available_activities())
    for task in dodge_barrage_catalog()['tasks']:
        if task['activity'] not in opened:
            continue
        saved = _progress(user, task['stage'])
        if saved.get('clear_times') and saved.get('clear_point', 0) >= task['score']:
            advance_activity_task(user.setdefault('tasks', {}), task['id'], task['need'])


def dodge_barrage_pushes(user: dict, activities: list[dict], battle: dict | None = None) -> list[tuple]:
    """登录本局分为零, 结算传入本场战斗后在 54033 之前推送成绩."""
    opened = _opened(activities)
    pages = {}
    latest = {}
    for row in dodge_barrage_catalog()['entries']:
        if row['parent'] not in opened or row['child'] not in opened:
            continue
        page = pages.setdefault(row['parent'], dict(activity_id=row['parent'],
            finish_stage=[],last_stage=0,point_stage_list=[],current_score=0))
        saved = _progress(user, row['stage'])
        if saved.get('last_battle', 0) > latest.get(row['parent'], 0):
            latest[row['parent']] = saved['last_battle']
            page['last_stage'] = row['stage']
        if saved.get('clear_times'):
            page['finish_stage'].append(row['stage'])
        page['point_stage_list'].append(dict(stage_id=row['stage'],score=saved.get('max_point', 0)))
        if battle and battle['common']['dest'] == row['stage']:
            page['last_stage'] = row['stage']
            page['current_score'] = dodge_barrage_score(battle['reported'])
    return [(79201, page) for page in pages.values()]
