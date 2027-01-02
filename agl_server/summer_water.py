"""盛夏水枪六期本地排期, 票券状态, 推送与 GM 覆盖."""

from functools import lru_cache
import time

from . import user_storage
from .gameplay_protocol import lua_value, read_client_data

MAIN_ACTIVITY = 282171
DEFAULT_ANCHOR = 334800  # 1970-01-05 北京时间 05:00, 周一业务日.
PERIOD_SECONDS = 7 * 86400


@lru_cache(maxsize=1)
def summer_water_catalog() -> tuple[dict, ...]:
    """按客户端配置顺序读取六期赛程, 保留真实地图, 角色, 掉落和票券配置."""
    rows = read_client_data("""(function()
        local cfg=require('ActivityWaterCfg')
        local result={}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            table.insert(result,{id=id,activity_id=row.activity_id,name=row.schedule_name,
                stages=row.stage_id_list,heroes=row.hero_id_list,
                online_stages=row.online_stage_id_list,online_heroes=row.online_hero_id_list,
                drop=row.single_drop,online_drop=row.online_drop,
                voting_activity_id=row.voting_activity_id,
                assistance_coin_id=row.assistance_coin_id,ticket_limit=row.voting_ticket_limit})
        end
        return result
    end)()""")
    if not rows:
        raise ValueError('盛夏水枪赛程配置为空')
    return tuple(rows)


@lru_cache(maxsize=1)
def summer_water_task_catalog() -> tuple[dict, ...]:
    """读取六期赛程各自的四条胜利任务, 保留真实编号和次数门槛."""
    activity_ids = [row['activity_id'] for row in summer_water_catalog()]
    rows = read_client_data(f"""(function()
        local cfg=require('AssignmentCfg')
        local allowed={{}}
        for _,id in ipairs({lua_value(activity_ids)}) do allowed[id]=true end
        local result={{}}
        for _,id in ipairs(cfg.all) do
            local row=cfg[id]
            if row and row.type==904 and row.condition==50415
                    and allowed[row.activity_id] then
                table.insert(result,{{id=id,activity_id=row.activity_id,need=row.need}})
            end
        end
        return result
    end)()""")
    return tuple(rows)


def _settings_path():
    """返回盛夏水枪 GM 覆盖配置文件路径."""
    return user_storage.DATA_DIR / 'gm' / 'summer-water.json'


def summer_water_settings(manager=None) -> dict:
    """读取 GM 期次, 阶段起点和地图覆盖, 损坏值回退为本地默认."""
    manager = manager or user_storage.get_user_manager()
    saved = manager._load_json(_settings_path(), {})
    if not isinstance(saved, dict):
        saved = {}
    rows = summer_water_catalog()
    schedule = saved.get('schedule_id', 0)
    anchor = saved.get('anchor', DEFAULT_ANCHOR)
    map_id = saved.get('map_id', 0)
    if type(schedule) is not int or schedule not in {0} | {row['id'] for row in rows}:
        schedule = 0
    if type(anchor) is not int or not 0 <= anchor < 2 ** 32:
        anchor = DEFAULT_ANCHOR
    stages = {stage for row in rows for stage in row['stages']}
    if type(map_id) is not int or map_id not in {0} | stages:
        map_id = 0
    return dict(schedule_id=schedule, anchor=anchor, map_id=map_id)


def summer_water_period(settings: dict | None = None, now: int | None = None) -> dict:
    """计算当前七日期次, 默认按配置顺序轮换并选择该期首张单人地图."""
    cfg = settings or summer_water_settings()
    now = int(time.time()) if now is None else now
    anchor = cfg.get('anchor', DEFAULT_ANCHOR)
    if type(anchor) is not int or not 0 <= anchor < 2 ** 32:
        raise ValueError('盛夏水枪阶段起点无效')
    start = anchor + max(0, (now - anchor) // PERIOD_SECONDS) * PERIOD_SECONDS
    rows = summer_water_catalog()
    schedule = cfg.get('schedule_id', 0)
    if type(schedule) is not int:
        raise ValueError('盛夏水枪期次无效')
    if schedule:
        row = next((item for item in rows if item['id'] == schedule), None)
        if not row:
            raise ValueError('盛夏水枪期次不存在')
    else:
        row = rows[((start - anchor) // PERIOD_SECONDS) % len(rows)]
    map_id = cfg.get('map_id', 0)
    if type(map_id) is not int:
        raise ValueError('盛夏水枪地图覆盖无效')
    if not map_id:
        map_id = row['stages'][0] if row['stages'] else 0
    elif map_id not in row['stages']:
        raise ValueError('盛夏水枪地图不属于当前期次')
    if not map_id:
        raise ValueError('盛夏水枪当前期次没有可用地图')
    stage_index = row['stages'].index(map_id)
    online_stages = row['online_stages']
    online_map_id = online_stages[stage_index] if stage_index < len(online_stages) else (
        online_stages[0] if online_stages else 0)
    return dict(activity_id=row['activity_id'], schedule_id=row['id'],
                start_time=start, stop_time=start + PERIOD_SECONDS,
                map_id=map_id, online_map_id=online_map_id)


def _schedule_row(schedule_id: int) -> dict:
    """返回指定赛程的真实配置, 避免在业务路径中混用另一期地图."""
    row = next((item for item in summer_water_catalog() if item['id'] == schedule_id), None)
    if row is None:
        raise ValueError('盛夏水枪期次不存在')
    return row


def _active_period(activities: list[dict], now: int | None = None) -> tuple[dict, dict] | None:
    """确认主入口和赛程子活动都处于同一开放窗口后再返回当前期次."""
    now = int(time.time()) if now is None else now
    opened = {row['activity_id']: row for row in activities
              if row.get('state', 1) == 1
              and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    period = summer_water_period(now=now)
    main = opened.get(MAIN_ACTIVITY, {})
    child = opened.get(period['activity_id'], {})
    if (main.get('template') != 217
            or period['activity_id'] not in main.get('sub_activity_id_list', [])
            or child.get('template') != 218):
        return None
    return period, _schedule_row(period['schedule_id'])


def _ticket_state(user: dict, period: dict, row: dict) -> dict:
    """恢复本期单人及联机票券累计, 跨赛程或跨期从新记录开始."""
    saved = user.get('summer_water')
    fresh = dict(cycle=period['start_time'], schedule_id=period['schedule_id'],
                 gain_num=0, online_gain_num=0)
    if saved is None:
        return fresh
    if not isinstance(saved, dict):
        raise ValueError('盛夏水枪票券记录无效')
    required = ('cycle', 'schedule_id', 'gain_num', 'online_gain_num')
    if any(type(saved.get(key)) is not int or saved[key] < 0 for key in required):
        raise ValueError('盛夏水枪票券记录无效')
    if (saved['cycle'] != period['start_time']
            or saved['schedule_id'] != period['schedule_id']):
        return fresh
    limit = row['ticket_limit']
    if (not isinstance(limit, int) or saved['gain_num'] > limit
            or saved['online_gain_num'] > limit
            or saved['gain_num'] + saved['online_gain_num'] > limit):
        raise ValueError('盛夏水枪票券记录无效')
    return {key: saved[key] for key in required}


def sync_summer_water_task_period(user: dict, period: dict) -> None:
    """按赛程和周期清理二十四条每周任务, 六期回环后重新累计."""
    marker = f"{period['schedule_id']}:{period['start_time']}"
    periods = user.setdefault('task_periods', {})
    if not isinstance(periods, dict):
        periods = user['task_periods'] = {}
    previous = periods.get('summer_water')
    if previous == marker:
        return
    tasks = user.setdefault('tasks', {})
    if not isinstance(tasks, dict):
        tasks = user['tasks'] = {}
    for row in summer_water_task_catalog():
        tasks.pop(str(row['id']), None)
    periods['summer_water'] = marker
    from .gameplay_data import client_catalog
    client_catalog.cache_clear()


def _push_payload(period: dict, state: dict, *, include_schedule: bool) -> dict:
    """仅使用 sc_68011 与 sc_68017 的真实字段构造页面恢复数据.

    客户端以总活动编号缓存当前赛程, 68017 也用该编号回查并更新地图.
    """
    payload = dict(
        activity_id=MAIN_ACTIVITY,
        gain_num=state['gain_num'],
        online_gain_num=state['online_gain_num'],
        open_stage_id=period['map_id'],
        open_online_stage_id=period['online_map_id'],
    )
    if include_schedule:
        payload['schedule_id'] = period['schedule_id']
    return payload


def summer_water_pushes(user: dict, activities: list[dict]) -> list[tuple[int, dict]]:
    """登录恢复当前赛程, 唯一单人地图与现存票券计数."""
    active = _active_period(activities)
    if active is None:
        return []
    period, row = active
    sync_summer_water_task_period(user, period)
    return [(68011, _push_payload(period, _ticket_state(user, period, row),
                                  include_schedule=True))]


def prepare_summer_water_battle(user: dict, common: dict) -> dict:
    """类型 77 只接受当前赛程子活动, 当前单人地图和单倍战斗."""
    if common.get('type') != 77:
        raise ValueError('盛夏水枪战斗类型无效')
    from .activity_data import build_available_activities

    active = _active_period(build_available_activities())
    if active is None:
        raise ValueError('盛夏水枪未开放')
    period, row = active
    if (common.get('activity_id') != period['activity_id']
            or common.get('dest') != period['map_id']):
        raise ValueError('盛夏水枪赛程或地图不属于当前期次')
    if common.get('battle_times', 1) not in (0, 1):
        raise ValueError('盛夏水枪不支持多倍')
    _ticket_state(user, period, row)
    sync_summer_water_task_period(user, period)
    return dict(
        activity_id=period['activity_id'],
        schedule_id=period['schedule_id'],
        cycle=period['start_time'],
        map_id=period['map_id'],
        online_map_id=period['online_map_id'],
        drop=row['drop'],
        ticket=row['assistance_coin_id'],
        limit=row['ticket_limit'],
    )


def validate_summer_water_battle(user: dict, battle: dict) -> dict:
    """结算复查战斗快照, 防止跨期或地图覆盖后沿用旧场次."""
    snapshot = prepare_summer_water_battle(user, battle['common'])
    if (battle.get('summer_water') != snapshot
            or battle['config'].get('id') != snapshot['map_id']):
        raise ValueError('盛夏水枪战斗快照不匹配')
    return snapshot


def limit_summer_water_rewards(user: dict, battle: dict, rewards: list[dict]) -> list[dict]:
    """裁剪票券掉落, 同时遵守本期上限与泳装票券每日共享上限."""
    from .swimsuit_battle import reserve_swimsuit_tickets

    snapshot = validate_summer_water_battle(user, battle)
    period = dict(activity_id=snapshot['activity_id'], schedule_id=snapshot['schedule_id'],
                  start_time=snapshot['cycle'], map_id=snapshot['map_id'],
                  online_map_id=snapshot['online_map_id'])
    row = _schedule_row(snapshot['schedule_id'])
    state = _ticket_state(user, period, row)
    remaining = snapshot['limit'] - state['gain_num'] - state['online_gain_num']
    result = []
    for reward in rewards:
        amount = reward['num']
        if reward['id'] == snapshot['ticket']:
            amount = min(amount, remaining)
            amount = reserve_swimsuit_tickets(user, snapshot['limit'], amount)
            state['gain_num'] += amount
            remaining -= amount
        if amount > 0:
            result.append({**reward, 'num': amount})
    user['summer_water'] = state
    return result


def _settlement_statistics(battle: dict) -> list[dict]:
    """汇总原生角色战报中的水枪击杀, 防反和终结技统计."""
    info = battle['reported']['info']
    characters = info.get('characters')
    if not isinstance(characters, list):
        raise ValueError('盛夏水枪战报缺少角色统计')
    totals = {key: 0 for key in (43, 44, 45, 59)}
    for character in characters:
        if not isinstance(character, dict):
            raise ValueError('盛夏水枪角色统计无效')
        for key in totals:
            value = character.get(str(key), 0)
            if type(value) is not int or value < 0 or totals[key] + value > 0xffffffff:
                raise ValueError('盛夏水枪角色统计无效')
            totals[key] += value
    return [{'key': key, 'value': value} for key, value in totals.items()]


def summer_water_result_pushes(user: dict, battle: dict) -> list[tuple[int, dict]]:
    """单人胜利后返回战果统计并同步当前地图和已获票数."""
    snapshot = validate_summer_water_battle(user, battle)
    period = dict(activity_id=snapshot['activity_id'], schedule_id=snapshot['schedule_id'],
                  start_time=snapshot['cycle'], map_id=snapshot['map_id'],
                  online_map_id=snapshot['online_map_id'])
    row = _schedule_row(snapshot['schedule_id'])
    settle = {
        'main_activity_id': MAIN_ACTIVITY,
        'settle_player_list': [{
            'uid': user['uid'],
            'data_list': _settlement_statistics(battle),
        }],
    }
    return [(68013, settle),
            (68017, _push_payload(period, _ticket_state(user, period, row),
                                  include_schedule=False))]


def complete_summer_water_tasks(user: dict, battle: dict) -> None:
    """单人胜利推进当前赛程的四条每周任务, 已领奖任务不再累计."""
    validate_summer_water_battle(user, battle)
    from .task_progress import update_task_progress
    update_task_progress(user, 50415, 1)


def save_summer_water_settings(manager, values: dict) -> None:
    """校验并保存 GM 覆盖, 仅接受期次, 非负阶段起点和 0 或当前期地图."""
    if not isinstance(values, dict) or not values.keys() <= {'schedule_id', 'anchor', 'map_id'}:
        raise ValueError('盛夏水枪覆盖字段无效')
    with manager._lock:
        settings = summer_water_settings(manager)
        candidate = dict(settings, **values)
        rows = summer_water_catalog()
        if type(candidate['schedule_id']) is not int:
            raise ValueError('盛夏水枪期次无效')
        if candidate['schedule_id'] not in {0} | {row['id'] for row in rows}:
            raise ValueError('盛夏水枪期次无效')
        if type(candidate['anchor']) is not int or not 0 <= candidate['anchor'] < 2 ** 32:
            raise ValueError('盛夏水枪阶段起点无效')
        if type(candidate['map_id']) is not int:
            raise ValueError('盛夏水枪地图覆盖无效')
        now = max(int(time.time()), candidate['anchor'])
        period = summer_water_period(candidate, now=now)
        if type(candidate['map_id']) is not int or candidate['map_id'] not in {0, period['map_id']}:
            raise ValueError('盛夏水枪地图覆盖无效')
        _settings_path().parent.mkdir(parents=True, exist_ok=True)
        manager._save_json(_settings_path(), candidate)
