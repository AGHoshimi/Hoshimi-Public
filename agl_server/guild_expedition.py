"""本机公会普通远征和 SP 远征的报名, 节点, 编队与收益."""

from functools import lru_cache
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time

from .account_defaults import hero_initial_config
from .activity_data import build_available_activities
from .battle_rewards import drop_config, inventory_pushes, roll_drops, spend_items
from .gameplay_protocol import read_client_data
from .guild_boss import _grant_guild_rewards
from .hero_oath import owned_hero
from .friends import friend_book
from .local_guild import _guild, _valid_chat
from .guild_members import _visible, club_id
from .local_social import local_users, public_profile

EXPEDITION_COMMANDS = {
    36010, 36012, 36014, 36016, 36018, 36020, 36022, 36024, 36026, 36028, 36030, 36032, 36034, 36036,
    70010, 70012, 70014, 70016, 70018, 70020, 70022, 70024, 70026, 70028, 70032, 70034, 70036,
}

_NORMAL_GRID = ('id', 'occupied_timestamp', 'processing_timestamp', 'processing_type', 'elite_health_rate')
_SP_GRID = ('id', 'is_occupied', 'dispatch_cat_id', 'dispatch_time', 'elite_health_rate')


@lru_cache(maxsize=3)
def _rules(activity: int) -> dict:
    """仅取该期地图, 评级条件和天赋, 避免跨期混用货币与节点."""
    rules = read_client_data('''(function()
    local aid=ACTIVITY
    local sp=aid~=91551
    local settings=require('GameSetting')
    local prefix=sp and 'activity_club_sp_' or 'activity_club_'
    local function value(name) return settings[prefix..name].value[1] end
    local channels=require('ChatToggleCfg')
    local channel
    for _,id in ipairs(channels.all) do
        if channels[id].activity_id==aid then channel=id break end
    end
    local r={channel=channel,chatLevel=channels[channel].open_condition[1][2],
        limit=value('user_level_limit'),fatigue=value('hero_fatigue_max'),
        minimum=value('register_user_num_min'),maximum=value('register_user_num_max'),clubs=value('register_club_num_max'),
        tick=value('coin_calculate_time')*60,lock=settings.activity_club_point_prepare_lock_time.value[1]*60,
        battleLock=settings.activity_club_point_battle_lock_time.value[1]*60,
        eliteLock=settings.activity_club_elite_point_lock_time.value[1]*60,
        recovery=value('hero_fatigue_recovery')*60,params=settings.activity_club_point_cal.value,
        nodes={},levels={},talents={}}
    if sp then
        local scores=require('ActivityClubSpPointCfg')
        for _,id in ipairs(scores.all) do
            if scores[id].activity==aid then r.params=scores[id].boss_point_cal end
        end
    end
    local nodes=require(sp and 'ActivityClubSPCfg' or 'ActivityClubCfg')
    for _,id in ipairs(nodes.all) do
        local g=nodes[id]
        if g.activity==aid then
            local row={id=id,zone=g.map_id,kind=g.type,rate=g.token_get,hp=g.boss_score,level=g.level}
            row.stage,row.cost,row.health=g.stage_id,g.vitality_cost,g.boss_stage_hp
            if sp and g.boss_reward_exchange[1] then
                row.exchange={}
                for _,tier in ipairs(g.boss_reward_exchange[1]) do
                    row.exchange[#row.exchange+1]={tier[1],tier[2][1],tier[2][2]}
                end
            end
            if #g.neighbours>0 then row.adjacent=g.neighbours end
            if not r.spawn and g.type==0 then r.spawn=id end
            r.nodes[#r.nodes+1]=row
        end
    end
    local levels=require(sp and 'ActivityClubSPLevelSettingCfg' or 'ActivityClubLevelSettingCfg')
    local conditions=require('ConditionCfg')
    for _,id in ipairs(levels.all) do
        local l=levels[id]
        if l.activity==aid then
            local row={heroes=l.max_hero,domains=l.max_domain,cats=l.dispatch}
            if #l.condition>0 then
                row.conditions={}
                for _,cid in ipairs(l.condition) do
                    local c=conditions[cid]
                    row.conditions[#row.conditions+1]={kind=c.type,params=c.params}
                end
            end
            if #l.reward_item_list>0 then row.rewards=l.reward_item_list end
            r.levels[l.user_level]=row
        end
    end
    local talents=require('TalentTreeCfg')
    for _,id in ipairs(talents.get_id_list_by_activity_id[aid]) do
        local t=talents[id]
        local talent={cost=t.cost,cap=t.max_level,race=t.race,reduction=0}
        for _,condition in ipairs(t.formula_condition) do
            if condition[1]==1 then talent.reduction=condition[2] end
        end
        r.talents[tostring(id)]=talent
        r.coin=t.cost[1][1]
    end
    return r
end)()'''.replace('ACTIVITY', str(activity)))
    rules['nodes'] = {row['id']: row for row in rules['nodes']}
    return rules


def _week_window(now: int) -> tuple[int, int]:
    """按北京时间周一 05:00 计算本地远征周期及其结束时间."""
    from .server_clock import refresh_hour

    local = datetime.fromtimestamp(now, timezone(timedelta(hours=8))) - timedelta(hours=refresh_hour())
    monday = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=local.weekday())
    start = monday + timedelta(hours=refresh_hour())
    return int(start.timestamp()), int((start + timedelta(days=7)).timestamp())


def _window(activities: list, sp: bool, now: int) -> tuple:
    """普通和 SP 远征按本地周开放, 同一周日切到新期并隔离进度."""
    rows = {a['activity_id']: a for a in activities}
    if sp:
        aid = next((key for key in (212291, 192291) if key in rows or key - 10 in rows), 212291)
    else:
        aid = 91551
    start, end = _week_window(now)
    return aid, start, start <= now < end


def _progress_record(user: dict, create: bool = False) -> dict:
    """按公会编号和建会批次把远征进度保存在账号顶层, 换会不会转移或丢弃旧进度."""
    guild = user.get('local_guild')
    if not isinstance(guild, dict):
        raise ValueError('远征所属公会无效')
    key = _club_key(guild)
    progress = user.get('expedition_progress', {})
    if not isinstance(progress, dict):
        raise ValueError('远征账号存档无效')
    record = progress.get(key)
    if record is None:
        record = dict(
            expeditions=deepcopy(guild.get('expeditions', {})),
            expedition_archives=deepcopy(guild.get('expedition_archives', [])),
        )
        if create:
            progress = deepcopy(progress)
            progress[key] = record
            user['expedition_progress'] = progress
    if (not isinstance(record, dict) or not isinstance(record.get('expeditions'), dict)
            or not isinstance(record.get('expedition_archives'), list)):
        raise ValueError('远征账号存档无效')
    return record


def _read(user: dict, aid: int, cycle: int) -> dict | None:
    """恢复本期报名, 无效或重复行拒绝续写, 防止覆盖已领记录."""
    archive = _progress_record(user)['expeditions']
    if not isinstance(archive, dict):
        raise ValueError('远征存档无效')
    if str(aid) not in archive:
        return None
    state = archive[str(aid)]
    if not isinstance(state, dict) or type(state.get('cycle')) is not int:
        raise ValueError('远征期次无效')
    if state['cycle'] != cycle:
        return None
    rules = _rules(aid)
    for key in ('start', 'received', 'coins', 'initialized', 'stay'):
        if type(state.get(key)) is not int or not 0 <= state[key] < 2**32:
            raise ValueError('远征进度无效')
    if 'group' in state and (not isinstance(state['group'], str) or not state['group']):
        raise ValueError('远征分组无效')
    bank = state.get('bank', 0)
    if type(bank) is not int or not 0 <= bank < 2**32 * 3600:
        raise ValueError('远征收益无效')
    if state['stay'] not in rules['nodes'] or state['initialized'] > 1:
        raise ValueError('远征位置无效')
    for key in ('spawns', 'dead', 'claimed', 'history'):
        rows = state.get(key)
        if (not isinstance(rows, list) or any(type(i) is not int or i <= 0 for i in rows)
                or len(set(rows)) != len(rows)):
            raise ValueError('远征清单无效')
    for key in ('grids', 'heroes', 'talents'):
        rows = state.get(key)
        if (not isinstance(rows, list) or any(not isinstance(r, dict) or type(r.get('id')) is not int
                or any(type(v) is not int or not 0 <= v < 2**32 for v in r.values()) for r in rows)
                or len({r['id'] for r in rows}) != len(rows)):
            raise ValueError('远征记录无效')
    if any(i not in rules['nodes'] for key in ('spawns', 'dead', 'history') for i in state[key]):
        raise ValueError('远征地图无效')
    fields = set(_NORMAL_GRID if aid == 91551 else _SP_GRID)
    if any(g['id'] not in rules['nodes'] or not fields.issubset(g) or g.get('is_occupied', 0) > 1
           or g.get('processing_type', 0) > 3 or g['elite_health_rate'] > 100 for g in state['grids']):
        raise ValueError('远征节点无效')
    if any(h['id'] <= 0 or 'last_update_time' not in h or not 0 <= h.get('fatigue', -1) <= rules['fatigue']
           for h in state['heroes']):
        raise ValueError('远征角色无效')
    for row in state['talents']:
        talent = rules['talents'].get(str(row['id']))
        if not talent or not 1 <= row.get('level', 0) <= talent['cap']:
            raise ValueError('远征天赋无效')
    chat = state.get('chat', [])
    if not isinstance(chat, list) or len(chat) > 50:
        raise ValueError('远征聊天记录无效')
    for row in chat:
        if (not isinstance(row, dict) or not _valid_chat(row.get('type'), row.get('content'))
                or type(row.get('msg_id')) is not int or not 0 < row['msg_id'] < 2**32
                or type(row.get('timestamp')) is not int or not 0 < row['timestamp'] < 2**32):
            raise ValueError('远征聊天消息无效')
    if not isinstance(state.get('records', []), list):
        raise ValueError('远征战报列表无效')
    if 'pending' in state:
        pending = state['pending']
        if (not isinstance(pending, dict) or not isinstance(pending.get('heroes'), list) or not pending['heroes']
                or any(type(pending.get(k)) is not int or not 0 <= pending[k] < 2**32 for k in ('id', 'remaining'))
                or any(type(pending[k]) is not int or not 0 <= pending[k] < 2**32
                       for k in ('score', 'timestamp') if k in pending)
                or any(not isinstance(h, dict) or any(type(h.get(k)) is not int or not 0 <= h[k] < 2**32
                       for k in ('id', 'fatigue')) for h in pending['heroes'])):
            raise ValueError('精英战斗记录无效')
    for record in state.get('records', []):
        if (not isinstance(record, dict) or not isinstance(record.get('heroes'), list)
                or any(type(i) is not int or i <= 0 for i in record['heroes'])
                or any(type(record.get(k)) is not int or not 0 <= record[k] < 2**32
                       for k in ('id', 'timestamp', 'damage')) or record['id'] not in rules['nodes']):
            raise ValueError('远征战报无效')
    return state


def _club_key(guild: dict) -> str:
    """旧期次未记录分组时以公会及创建批次为组, 转让后不变."""
    return f"{club_id(guild)}:{guild.get('generation', 0)}"


def _participants(user: dict, aid: int, cycle: int, group: str = ''):
    """只返回本期有效报名, 无关或损坏的其他账号不影响本人地图."""
    for member in local_users(user):
        guild = member.get('local_guild')
        if not isinstance(guild, dict) or type(guild.get('owner_id')) is not int:
            continue
        try:
            state = _read(member, aid, cycle)
        except (ValueError, TypeError, KeyError):
            continue
        if not state or not _guild(member):
            continue
        key = _club_key(guild)
        assigned = state.get('group', key)
        if not group or group == assigned:
            yield member, state, key, assigned


def _assign_group(user: dict, aid: int, cycle: int, late: bool) -> str:
    """报名优先同会, 小团合组. 补报避开同会并选人数最少的可用组."""
    rules = _rules(aid)
    own = _club_key(user['local_guild'])
    sizes, clubs = {}, {}
    for _, _, key, group in _participants(user, aid, cycle):
        sizes[group] = sizes.get(group, 0) + 1
        clubs.setdefault(group, set()).add(key)
    for group in sorted(sizes, key=lambda g: (sizes[g], g)):
        if not late and own in clubs[group] and sizes[group] < rules['maximum']:
            return group
    limit = rules['maximum'] if late else rules['minimum']
    available = [g for g in sizes if own not in clubs[g] and len(clubs[g]) < rules['clubs'] and sizes[g] < limit]
    if available:
        return min(available, key=lambda g: (sizes[g], g))
    return f"{own}:{user['uid']}"


def _expire_locks(state: dict, now: int) -> None:
    """处理截止时刻, 仅丢弃尚未确认的战果, 保留已保存的精英进度."""
    for grid in state['grids']:
        if grid['processing_type'] and grid['processing_timestamp'] <= now:
            grid.update(processing_type=0, processing_timestamp=0)
            if state.get('pending', {}).get('id') == grid['id']:
                del state['pending']


def _rating(state: dict, rules: dict) -> int:
    """按服务端累计占领, 收币, 天赋与首领记录逐级核算攻坚评级."""
    talents = [row['level'] for row in state['talents']]
    history = [rules['nodes'][i] for i in state['history']]
    zones = sorted({n['zone'] for n in rules['nodes'].values()})

    def achieved(condition: dict) -> bool:
        kind, p = condition['kind'], condition['params']
        if kind in (9001, 9011):
            return sum(n['kind'] == p[2] and n['level'] >= p[1] for n in history) >= p[0]
        if kind in (9002, 9012):
            return state['coins'] >= p[-1]
        if kind in (9003, 9013):
            return sum(v >= p[1] for v in talents) >= p[0]
        if kind in (9004, 9014):
            boss = 3 if kind == 9004 else 4
            return any(rules['nodes'][i]['zone'] == zones[p[0] - 1] and rules['nodes'][i]['kind'] == boss
                       for i in state['dead'])
        if kind == 9005:
            return len(talents) == len(rules['talents']) and min(talents) >= p[0]
        if kind == 9016:
            return sum(rules['nodes'][i]['kind'] == 3 for i in state['dead']) >= p[0]
        return False

    level = 1
    for row in rules['levels'][1:]:
        if not all(achieved(c) for c in row.get('conditions', [])):
            break
        level += 1
    return level


def _grid_list(state: dict, aid: int) -> list:
    """存档可带两套节点字段, 协议仅使用对应玩法的字段."""
    fields = _NORMAL_GRID if aid == 91551 else _SP_GRID
    return [{name: row[name] for name in fields} for row in state['grids']]


def _page(state: dict, aid: int) -> dict:
    """生成客户端完整远征页, SP 使用父活动编号初始化界面."""
    page = dict(grid_list=_grid_list(state, aid), died_bosses=state['dead'], talent_list=state['talents'],
                receive_list=state['claimed'], last_receive_time=state['received'], is_init_hero_list=state['initialized'],
                hero_list=state['heroes'], spawn_id_list=state['spawns'], stay_id=state['stay'], benchmark_time=state['start'])
    if aid != 91551:
        page['activity_id'] = aid + 10
    return page


def expedition_pushes(user: dict, activities: list) -> list:
    """登录恢复本期报名和个人地图, 合并同组已击破首领."""
    guild = _guild(user)
    if not guild:
        return []
    pages = []
    now = int(time.time())
    for base in (36000, 70000):
        aid, cycle, running = _window(activities, base == 70000, now)
        if not aid:
            continue
        try:
            state = _read(user, aid, cycle)
            if state and running:
                state = deepcopy(state)
                if base == 36000:
                    _expire_locks(state, now)
                _guild_status(user, state, _rules(aid), base == 70000, aid, cycle, now)
        except (KeyError, ValueError):
            continue
        flag = dict(is_sign=int(state is not None))
        if base == 70000:
            flag['activity_id'] = aid + 10
        pages.append((base + 9, flag))
        if state and running:
            pages.append((base + 1, _page(state, aid)))
    return pages


def _status(state: dict, rules: dict, sp: bool) -> list:
    """投影一名成员的节点状态, 未交战的首领使用配置初始血量."""
    rows = []
    grids = {g['id']: g for g in state['grids']}
    scores = {}
    for record in state.get('records', []):
        key = record['id']
        scores[key] = scores.get(key, 0) + record['damage']
    for node in rules['nodes'].values():
        key = node['id']
        grid = grids.get(key, {})
        health = 0 if key in state['dead'] else max(0, node['hp'] - scores.get(key, 0))
        row = dict(id=key, health=health, occupied_num=int(bool(grid.get('is_occupied') or grid.get('occupied_timestamp'))))
        if sp:
            row['dispatch_num'] = int(bool(grid.get('dispatch_cat_id')))
        else:
            row.update(processing_num=int(bool(grid.get('processing_type'))), history_occupied_num=int(key in state['history']))
        rows.append(row)
    return rows


def _guild_status(user: dict, state: dict, rules: dict, sp: bool, aid: int, cycle: int, now: int) -> list:
    """合并同一战斗期的占领、准备、派遣人数与伤害, 过期锁不占人数."""
    rows = _status(state, rules, sp)
    group = state.get('group', _club_key(user['local_guild']))
    for member, other, _, _ in _participants(user, aid, cycle, group):
        if member['uid'] == user['uid']:
            continue
        if not sp:
            _expire_locks(other, now)
        for row, peer in zip(rows, _status(other, rules, sp)):
            maximum = rules['nodes'][row['id']]['hp']
            row['health'] = max(0, row['health'] - (maximum - peer['health']))
            row['occupied_num'] += peer['occupied_num']
            if sp:
                row['dispatch_num'] += peer['dispatch_num']
            else:
                row['processing_num'] += peer['processing_num']
                row['history_occupied_num'] += peer['history_occupied_num']
    for row in rows:
        node = rules['nodes'][row['id']]
        if node['kind'] >= 3 and node['hp'] > 0 and not row['health'] and row['id'] not in state['dead']:
            state['dead'].append(row['id'])
    return rows


def _reachable(state: dict, rules: dict, status: list, node: dict, sp: bool) -> bool:
    """按客户端节点规则沿共享占领走到本人出生点, 已占领或已击破节点或节点."""
    bases = set(state['spawns'] + state['dead'])
    if sp:
        bases.update(g['id'] for g in state['grids'] if g.get('is_occupied'))
        traversable = bases
    else:
        bases.update(g['id'] for g in state['grids'] if g.get('occupied_timestamp'))
        traversable = bases | {row['id'] for row in status if row.get('occupied_num')}
    stack = list(node.get('adjacent', []))
    seen = {node['id']}
    while stack:
        key = stack.pop()
        if key in seen or key not in rules['nodes']:
            continue
        seen.add(key)
        if key in bases:
            return True
        if key in traversable:
            stack.extend(rules['nodes'][key].get('adjacent', []))
    return False


def _team(user: dict, state: dict, request: dict, limit: int, fatigue: int, now: int) -> None:
    """首次满体力, 撤下后重新加入从零恢复. 整批校验后保留未变更队员."""
    up, down = request.get('up_hero_id_list', []), request.get('down_hero_id_list', [])
    current = {row['id'] for row in state['heroes']}
    if (not up and not down or len(set(up + down)) != len(up) + len(down) or not set(down) <= current
            or any(i in current or not owned_hero(user, i) for i in up) or len(current) + len(up) - len(down) > limit):
        raise ValueError('远征编队无效')
    heroes = [r for r in state['heroes'] if r['id'] not in down]
    heroes.extend(dict(id=i, fatigue=0 if state['initialized'] else fatigue, last_update_time=now) for i in up)
    state.update(heroes=heroes, initialized=1)


def _grid_action(state: dict, rules: dict, rank: dict, action: int, req: dict, sp: bool, now: int,
                 status: list) -> int:
    """普通节点仅锁定相邻目标, SP 猫只可派遣至已占领资源点."""
    key = req['id']
    node = rules['nodes'].get(key)
    if not node or node['kind'] not in (1, 2):
        return 5
    row = next((item for item in status if item['id'] == key), None)
    if not row:
        return 5
    grids = state['grids']
    grid = next((g for g in grids if g['id'] == key), None)
    if sp:
        if not grid or not grid['is_occupied']:
            return 5
        if action == 16:
            cat = req['cat_id']
            if grid['dispatch_cat_id']:
                return 5
            if row['dispatch_num'] >= 10:
                return 300203
            if cat not in rank['cats'] or any(g['dispatch_cat_id'] == cat for g in grids):
                return 5
            grid.update(dispatch_cat_id=cat, dispatch_time=now)
        elif grid['dispatch_cat_id']:
            _bank_coins(state, rules, sp, now)
            grid.update(dispatch_cat_id=0, dispatch_time=0)
        else:
            return 5
    elif action == 16:
        if grid and grid['occupied_timestamp']:
            return 5
        if row['occupied_num'] + row['processing_num'] >= 10:
            return 300103
        occupied = [g['id'] for g in grids if g['occupied_timestamp']]
        if len(occupied) >= rank['domains']:
            return 300103
        if (any(g['processing_type'] and (g is not grid or g['processing_type'] != 3) for g in grids)
                or not _reachable(state, rules, status, node, False)):
            return 5
        if not grid:
            grid = dict(id=key, occupied_timestamp=0, elite_health_rate=0)
            grids.append(grid)
        grid.update(processing_type=1, processing_timestamp=now + rules['lock'])
    elif action == 18 and grid and grid['processing_type'] in (1, 3):
        grid.update(processing_type=0, processing_timestamp=0)
    elif action == 30 and grid and grid['occupied_timestamp']:
        _bank_coins(state, rules, sp, now)
        grid['occupied_timestamp'] = 0
    else:
        return 5
    return 0


def _bank_coins(state: dict, rules: dict, sp: bool, now: int) -> None:
    """以服务端基准时间对齐完整收益周期, 保留未满周期的余量."""
    start, tick = state['start'], rules['tick']
    end = (now - start) // tick
    if end <= 0:
        return
    total = state.get('bank', 0)
    for row in state['grids']:
        stamp = row['dispatch_time'] if sp else row['occupied_timestamp']
        if stamp and (not sp or row['dispatch_cat_id'] and row['is_occupied']):
            first = (max(stamp, state['received'], start) - start) // tick
            total += max(0, end - first) * rules['nodes'][row['id']]['rate'] * tick
    if total >= 2**32 * 3600:
        raise ValueError('远征收益超限')
    state.update(received=start + end * tick, bank=total)


def _coins(state: dict, rules: dict, sp: bool, now: int) -> int:
    """转出整币, 保留撤回派遣或放弃节点前已产生的收益及余数."""
    _bank_coins(state, rules, sp, now)
    amount, remainder = divmod(state.get('bank', 0), 3600)
    if state['coins'] + amount >= 2**32:
        raise ValueError('远征累计收益超限')
    state.update(coins=state['coins'] + amount, bank=remainder)
    return amount


def _battle_target(user: dict, common: dict, now: int) -> tuple:
    """按战斗期, 可达节点和当前占领数复核出战资格."""
    sp = common['type'] == 46
    aid, cycle, running = _window(build_available_activities(), sp, now)
    if not running or common['activity_id'] != aid:
        raise ValueError('远征战斗期无效')
    state = _read(user, aid, cycle)
    if not state or not state['initialized'] or state['start'] > now:
        raise ValueError('远征尚未编队')
    _progress_record(user, create=True)
    state = _read(user, aid, cycle)
    if not sp:
        _expire_locks(state, now)
    rules, key = _rules(aid), common['dest']
    status = _guild_status(user, state, rules, sp, aid, cycle, now)
    node = rules['nodes'].get(key)
    if (not node or not node['kind'] or not node['stage'] or key in state['dead'] or 'pending' in state
            or not any(rules['nodes'][i]['zone'] == node['zone'] for i in state['spawns'])):
        raise ValueError('远征节点不可挑战')
    occupied = {g['id'] for g in state['grids'] if g.get('is_occupied') or g.get('occupied_timestamp')}
    if key in occupied or not _reachable(state, rules, status, node, sp):
        raise ValueError('远征节点已占领或不可达')
    if node['kind'] == 4 and any(n['zone'] == node['zone'] and n['kind'] == 3 and n['id'] not in state['dead']
                                 for n in rules['nodes'].values()):
        raise ValueError('尚有突变节点未击败')
    if not sp and node['kind'] <= 2 and len(occupied) >= rules['levels'][_rating(state, rules) - 1]['domains']:
        raise ValueError('远征占领数已满')
    grid = next((g for g in state['grids'] if g['id'] == key), None)
    return state, rules, node, grid


def _battle_roster(state: dict, team: list) -> list:
    """只读取本期在编的实际出战成员, 以原顺序保留体力快照."""
    by_id = {h['id']: h for h in state['heroes']}
    if any(i not in by_id for i in team):
        raise ValueError('出战角色未编入远征')
    return [by_id[i].copy() for i in team]


def _remaining_fatigue(roster: list, cost: int, start: int, rules: dict, now: int) -> list:
    """以活动基准时间对齐自然恢复, 费用由非空出战位平分并向下取整."""
    cost //= len(roster)
    tick = rules['recovery']
    heroes = []
    for hero in roster:
        stamp = hero['last_update_time']
        if not start <= stamp <= now:
            raise ValueError('远征体力时间无效')
        recovered = (now - start) // tick - (stamp - start) // tick
        available = min(rules['fatigue'], hero['fatigue'] + recovered)
        if available < cost:
            raise ValueError('远征体力不足')
        heroes.append(dict(id=hero['id'], fatigue=available - cost, last_update_time=now))
    return heroes


def prepare_expedition(user: dict, common: dict, team: list, now: int) -> dict:
    """固定本期节点, 角色体力与首领减伤, 普通资源点从准备转为战斗锁."""
    state, rules, node, grid = _battle_target(user, common, now)
    roster = _battle_roster(state, team)
    _remaining_fatigue(roster, node['cost'], state['start'], rules, now)
    reduction = 0
    if node['kind'] >= 3:
        races = [hero_initial_config(i)['race'] for i in team]
        for row in state['talents']:
            talent = rules['talents'][str(row['id'])]
            reduction += talent['reduction'] * row['level'] * races.count(talent['race'])
        if not 0 <= reduction < 100 or node['health'] <= 0:
            raise ValueError('远征首领配置无效')
    if common['type'] == 37 and node['kind'] <= 2:
        if not grid or grid['processing_type'] not in (1, 3):
            raise ValueError('远征节点未准备')
        grid.update(processing_type=2, processing_timestamp=now + rules['battleLock'])
    return dict(activity=common['activity_id'], cycle=state['cycle'], stage=node['stage'], start=state['start'],
                roster=roster, reduction=reduction)


def _elite_remaining(info: dict, grid: dict | None) -> int:
    """原生战报 14/15 分别是统计项和值, 项 27 是本场相对剩余百分比."""
    ids, values = info.get('14', []), info.get('15', [])
    if not isinstance(ids, list) or not isinstance(values, list) or len(ids) != len(values) or ids.count(27) != 1:
        raise ValueError('远征精英战报缺少进度')
    rate = values[ids.index(27)]
    if type(rate) is not int or not 0 <= rate <= 100:
        raise ValueError('远征精英进度无效')
    previous = (grid or {}).get('elite_health_rate') or 100
    return max(1, (rate * previous + 99) // 100)


def _boss_score(node: dict, rules: dict, reduction: int, damage: int, seconds: int, win: bool) -> int:
    """将修正后的伤害折算为分数, 胜利额外计入限时分."""
    if type(reduction) is not int or not 0 <= reduction < 100 or node['health'] <= 0:
        raise ValueError('远征首领参数无效')
    base, bonus, penalty = rules['params']
    adjusted = min(damage * 100 // (100 - reduction), node['health'])
    return int(adjusted / node['health'] * base) + (max(0, bonus - seconds * penalty) if win else 0)


def _commit_outcome(state: dict, rules: dict, pending: dict, sp: bool, now: int) -> list:
    """一次提交编队体力与节点进度, 首领战报按本场分数查奖励档位."""
    key, rate = pending['id'], pending['remaining']
    node = rules['nodes'].get(key)
    if (not node or not node['kind'] or key in state['dead'] or not 0 <= rate <= 100
            or not 1 <= len(pending['heroes']) <= 3):
        raise ValueError('无效的远征战果')
    team = {h['id']: h for h in state['heroes']}
    ids = []
    for h in pending['heroes']:
        if h['id'] in ids or h['id'] not in team or not 0 <= h['fatigue'] <= rules['fatigue']:
            raise ValueError('远征战果编队无效')
        ids.append(h['id'])
        team[h['id']].update(fatigue=h['fatigue'], last_update_time=now)
    if node['kind'] >= 3:
        score = pending.get('score')
        timestamp = pending.get('timestamp')
        if (type(score) is not int or not 0 < score <= sum(rules['params'][:2]) or rate != 0
                or type(timestamp) is not int or not 0 < timestamp <= now or timestamp < state['start']):
            raise ValueError('远征首领战果无效')
        records = state.setdefault('records', [])
        total = sum(r['damage'] for r in records if r['id'] == key) + score
        if total >= 2**32 or total - score >= node['hp']:
            raise ValueError('远征首领累计分数无效')
        records.append(dict(id=key, timestamp=timestamp, heroes=ids, damage=score))
        if total >= node['hp']:
            state['dead'].append(key)
        for threshold, item, amount in reversed(node.get('exchange', [])):
            if score >= threshold and amount:
                return [dict(id=item, num=amount)]
        return []
    grid = next((g for g in state['grids'] if g['id'] == key), None)
    if not grid:
        grid = dict(id=key)
        state['grids'].append(grid)
    if grid.get('occupied_timestamp') or grid.get('is_occupied'):
        raise ValueError('节点已占领')
    grid['elite_health_rate'] = rate
    if sp:
        grid.update(is_occupied=int(rate == 0), dispatch_cat_id=0, dispatch_time=0)
    elif rate:
        grid.update(occupied_timestamp=0, processing_type=3, processing_timestamp=now + rules['eliteLock'])
    else:
        grid.update(occupied_timestamp=now, processing_type=0, processing_timestamp=0)
    if not rate and key not in state['history']:
        state['history'].append(key)
    return []


def _resolve_outcome(state: dict, rules: dict, save: int, sp: bool, now: int) -> list:
    """只确认服务端暂存的精英或首领战果, 放弃时保留之前的进度."""
    pending = state.pop('pending', None)
    if save not in (0, 1) or not pending or rules['nodes'].get(pending['id'], {}).get('kind', 0) < 2:
        raise ValueError('没有待确认的远征战果')
    if save:
        return _commit_outcome(state, rules, pending, sp, now)
    if not sp:
        for grid in state['grids']:
            if grid['id'] == pending['id']:
                grid.update(processing_type=0, processing_timestamp=0)
    return []


def _node_pushes(user: dict, state: dict, rules: dict, aid: int, heroes: bool, now: int) -> list:
    """先刷新有变化的编队, 再推本人节点和地图汇总."""
    sp = aid != 91551
    base = 70000 if sp else 36000
    extra = dict(activity_id=aid + 10) if sp else {}
    status = _guild_status(user, state, rules, sp, aid, state['cycle'], now)
    pushes = [(base + 5, dict(hero_list=state['heroes'], **extra))] if heroes else []
    pushes.append((base + 7, dict(type=1, grid_list=_grid_list(state, aid), died_bosses=state['dead'],
                                  spawn_id_list=state['spawns'], **extra)))
    pushes.append((base + 3, dict(grid_status=status, **extra)))
    return pushes


def finish_expedition(user: dict, battle: dict, result: int, seconds: int, damage: int, now: int) -> tuple:
    """胜利直接结算, 精英残血与首领失败分数等待确认, 退出不扣费."""
    common, ctx = battle['common'], battle['guild_battle']
    state, rules, node, grid = _battle_target(user, common, now)
    sp, aid = common['type'] == 46, common['activity_id']
    roster = _battle_roster(state, ctx['team'])
    if (ctx.get('activity') != aid or ctx.get('cycle') != state['cycle'] or ctx.get('start') != state['start']
            or ctx.get('stage') != node['stage'] or ctx.get('roster') != roster or not state['start'] <= battle['started'] <= now):
        raise ValueError('远征战斗或编队已变更')
    win, kind = result == 1, node['kind']
    if not sp and kind <= 2:
        if not grid or grid['processing_type'] != 2:
            raise ValueError('远征节点战斗锁失效')
        grid.update(processing_type=0, processing_timestamp=0)
    awards = []
    if win or result == 2 and kind >= 2:
        heroes = _remaining_fatigue(roster, node['cost'], state['start'], rules, now)
        outcome = dict(id=node['id'], remaining=0, heroes=heroes, timestamp=now)
        if kind >= 3:
            outcome['score'] = _boss_score(node, rules, ctx.get('reduction', 0), damage, seconds, win)
        elif not win:
            outcome['remaining'] = _elite_remaining(battle['reported']['info'], grid)
        if win:
            first = node['id'] not in state['history']
            awards = _commit_outcome(state, rules, outcome, sp, now)
            if sp and kind <= 2 and first:
                awards = roll_drops(drop_config(battle['config'].get('drop_lib_id', 0)), 1)
        elif kind == 2 or outcome['score']:
            state['pending'] = outcome
            if not sp and kind == 2:
                grid.update(processing_type=3, processing_timestamp=now + rules['eliteLock'])
    return awards, _node_pushes(user, state, rules, aid, win, now)


def _member_records(user: dict, aid: int, cycle: int, node: int, rank: bool) -> list:
    """同一期同一节点的公会战报按时间展示, 排行按成员累计并保留最高伤害阵容."""
    rows = []
    guild = user['local_guild']
    group = _read(user, aid, cycle).get('group', _club_key(guild))
    for member, state, _, _ in _participants(user, aid, cycle, group):
        records = [r for r in state.get('records', []) if r['id'] == node]
        if records and rank:
            total = sum(r['damage'] for r in records)
            records = [dict(max(records, key=lambda r: r['damage']), damage=min(total, 0xffffffff))]
        for record in records:
            rows.append(dict(uid=member['uid'], base_info=public_profile(member), damage=record['damage'],
                             hero_list=record['heroes'], timestamp=record['timestamp']))
    order = 'damage' if rank else 'timestamp'
    return sorted(rows, key=lambda row: (-row[order], row['uid']))


def _chat_message(user: dict, row: dict) -> dict:
    """按发送者当前名片组装活动频道消息."""
    return dict(room_id=1, msg=dict(row, id=user['uid'], user_profile_base=public_profile(user),
                                    ip_location='本地', chat_bubble=user.get('profile', {}).get('chat_bubble', 9001)))


def expedition_chat(user: dict, command: int, request: dict) -> tuple:
    """仅向本期同组且双向可见的账号收发文本和表情, 各发送者保留最近 50 条."""
    now = int(time.time())
    channel = request['channel_type']
    # 两期 SP 可同时排期, 按频道定位所属活动, 避免读取另一张地图的报名记录.
    activity = next((row for row in build_available_activities()
                     if row['activity_id'] in (91551, 192291, 212291)
                     and _rules(row['activity_id'])['channel'] == channel), None)
    if not activity:
        raise ValueError('未知远征频道')
    minimum = _rules(activity['activity_id'])['chatLevel']
    aid, cycle, running = _window([activity], activity['activity_id'] != 91551, now)
    guild = _guild(user)
    if not running or not guild or user['level'] < minimum:
        raise ValueError('远征频道未开放')
    state = _read(user, aid, cycle)
    if not state:
        raise ValueError('未参加本期远征')
    group = state.get('group', _club_key(guild))
    book = friend_book()
    messages, recipients = [], []
    # 客户端编码器按 uint32 计算嵌套消息长度, 同秒发送按组递增.
    last = now - 1
    for member, other, _, _ in _participants(user, aid, cycle, group):
        visible = _visible(book, user, member)
        if visible and member['uid'] != user['uid'] and member.get('level', 0) >= minimum:
            recipients.append(member['uid'])
        for row in other.get('chat', []):
            last = max(last, row['msg_id'])
            if command == 27500 and visible and request['timestamp'] < row['timestamp'] <= now:
                messages.append(_chat_message(member, row))
    if command == 27500:
        messages.sort(key=lambda entry: entry['msg']['msg_id'])
        return dict(result=0, msg_list=messages[-50:]), None, []
    if request.get('jump_link') or not _valid_chat(request['type'], request['content']) or last + 1 >= 2**32:
        raise ValueError('远征消息无效')
    row = dict(type=request['type'], content=request['content'], timestamp=now, msg_id=last + 1)
    state['chat'] = [*state.get('chat', []), row][-50:]
    return dict(result=0), dict(channel_type=channel, msg=_chat_message(user, row)), recipients


def expedition_request(user: dict, command: int, request: dict) -> tuple:
    """普通与 SP 共用期次, 资格和奖励事务, 只在有效战斗期处理节点操作."""
    guild = _guild(user)
    if not guild:
        return dict(result=6001), [], []
    now = int(time.time())
    base = 70000 if command >= 70000 else 36000
    action, sp = command - base, base == 70000
    aid, cycle, running = _window(build_available_activities(), sp, now)
    if not aid or not running and action != 10:
        return dict(result=12000), [], []
    rules = _rules(aid)
    state = _read(user, aid, cycle)
    record = _progress_record(user, create=True) if state is not None or action == 10 else None
    if state and not sp:
        _expire_locks(state, now)
    extra = dict(activity_id=aid + 10) if sp else {}
    result, before, after = dict(result=0), [], []
    if action == 10:
        if user.get('level', 0) < rules['limit']:
            return dict(result=300102), [], []
        if not state:
            old = record['expeditions'].get(str(aid))
            if isinstance(old, dict) and old.get('cycle') != cycle:
                if not any(row.get('activity_id') == aid and row.get('cycle') == old.get('cycle')
                           for row in record['expedition_archives'] if isinstance(row, dict)):
                    record['expedition_archives'].append(dict(
                        activity_id=aid, cycle=old.get('cycle'), state=deepcopy(old)))
            start = cycle or now
            group = _assign_group(user, aid, cycle, running)
            state = dict(cycle=cycle, group=group, start=start, received=start, initialized=0, stay=rules['spawn'],
                         spawns=[rules['spawn']], dead=[], heroes=[], talents=[], grids=[], claimed=[], history=[], coins=0)
            record['expeditions'][str(aid)] = state
        before.append((base + 9, dict(is_sign=1, **extra)))
        if running:
            _guild_status(user, state, rules, sp, aid, cycle, now)
            before.append((base + 1, _page(state, aid)))
        return result, before, []
    if not state:
        return dict(result=300128), [], []
    if sp and action == 30:
        return dict(result=5), [], []
    if 'pending' in state and action in (16, 18, 22, 28, 30):
        return dict(result=1), [], []
    if action in (12, 16, 18, 22, 26, 28, 30, 36):
        status = _guild_status(user, state, rules, sp, aid, cycle, now)
    level = _rating(state, rules)
    rank = rules['levels'][level - 1]
    key = request.get('id')
    if action == 12:
        result['grid_status'] = status
        before.append((base + 1, _page(state, aid)))
    elif action == 14:
        if not sp:
            for grid in state['grids']:
                if grid['processing_type'] == 1:
                    grid.update(processing_type=0, processing_timestamp=0)
    elif action in (16, 18, 30):
        code = _grid_action(state, rules, rank, action, request, sp, now, status)
        if code:
            return dict(result=code), [], []
    elif action in (20, 32):
        if key not in rules['nodes']:
            return dict(result=5), [], []
        result['records'] = _member_records(user, aid, cycle, key, action == 32)
    elif action == 22:
        _team(user, state, request, rank['heroes'], rules['fatigue'], now)
        before.append((base + 5, dict(hero_list=state['heroes'], **extra)))
    elif action == 24:
        talent = rules['talents'].get(str(key))
        row = next((r for r in state['talents'] if r['id'] == key), None)
        current = row['level'] if row else 0
        if not talent or current >= min(talent['cap'], len(talent['cost'])):
            return dict(result=5), [], []
        item, count = talent['cost'][current]
        spend_items(user, [dict(id=item, num=count)])
        if row:
            row['level'] += 1
        else:
            state['talents'].append(dict(id=key, level=1))
        after = inventory_pushes(user)
    elif action == 26:
        rewards = _resolve_outcome(state, rules, request['is_save'], sp, now)
        if rewards:
            result['reward'] = rewards
            after = _grant_guild_rewards(user, [(r['id'], r['num']) for r in rewards], now)
    elif action == 28:
        node = rules['nodes'].get(key)
        if not node or node['kind'] != (4 if sp else 3) or key not in state['dead']:
            return dict(result=300109), [], []
        spawn = next((n['id'] for n in rules['nodes'].values() if not n['kind'] and n['zone'] == node['zone'] + 1), None)
        if not spawn:
            return dict(result=5), [], []
        if spawn not in state['spawns']:
            state['spawns'].append(spawn)
        state['stay'] = spawn
        before.append((base + 1, _page(state, aid)))
    elif action == 34:
        amount = _coins(state, rules, sp, now)
        if not amount:
            return dict(result=6026), [], []
        result['last_receive_time'] = state['received']
        after = _grant_guild_rewards(user, [(rules['coin'], amount)], now)
    elif action == 36:
        target = request['level']
        if target in state['claimed']:
            return dict(result=6027), [], []
        if not 1 <= target <= level or not rules['levels'][target - 1].get('rewards'):
            return dict(result=6026), [], []
        after = _grant_guild_rewards(user, rules['levels'][target - 1]['rewards'], now)
        state['claimed'].append(target)
    if action in (14, 16, 18, 26, 30):
        before.extend(_node_pushes(user, state, rules, aid, action == 26 and request['is_save'], now))
    return result, before, after
