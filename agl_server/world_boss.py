"""醒岁除夕首领查询与血量档位领奖, 只读取已保存的首领状态."""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items, item_catalog
from .profile_likes import profile_snapshot

_BOSS = 111721


@lru_cache(maxsize=1)
def world_boss_catalog() -> dict:
    """保留客户端血量档位顺序, 只解析已核实的固定掉落."""
    rules = read_client_data("""(function()
        local boss=require('ActivityWorldBossCfg')[111721]
        local drops=require('DropCfg')
        local types=require('AffixTypeCfg')
        local result={tiers={},affixes={},max_hp=boss.health_stage[1][1],stages=#boss.story_stage_id}
        for _,id in ipairs(types.all) do
            result.affixes[#result.affixes+1]={id,types[id].max_level}
        end
        for _,tier in ipairs(boss.health_reward_list) do
            local drop=drops[tier[2]]
            assert(drop.random_drop=='' and drop.weight_drop=='')
            local items={}
            for _,item in ipairs(drop.base_drop) do
                assert(item[3]==100)
                items[#items+1]={item[1],item[2]}
            end
            result.tiers[#result.tiers+1]={health=tier[1],items=items}
        end
        return result
    end)()""")
    rules['affixes'] = dict(rules['affixes'])
    return rules


def _indices(values, limit: int) -> bool:
    """校验从 1 开始的无重复档位或剧情关卡序号."""
    return (isinstance(values, list) and all(type(i) is int and 1 <= i <= limit for i in values)
            and len(values) == len(set(values)))


def _world_boss_page(user: dict, activities: list[dict]) -> dict | None:
    """缺少血量、词缀或领取记录时不下发, 避免把缺档解释为首领已击败."""
    saved = user.get('world_boss')
    row = saved.get(str(_BOSS)) if isinstance(saved, dict) else None
    if not isinstance(row, dict):
        return None
    now = int(time.time())
    if not any(a['activity_id'] == _BOSS and a['template'] == 172 and a.get('state', 1) == 1
               and a.get('start_time', 0) <= now < a.get('stop_time', now + 1) for a in activities):
        return None
    cfg = world_boss_catalog()
    hp, coins = row.get('left_health_point'), row.get('got_coin_num', 0)
    if type(hp) is not int or not 0 <= hp <= cfg['max_hp'] or type(coins) is not int or not 0 <= coins <= 0xffffffff:
        return None
    affix = row.get('affix')
    if not isinstance(affix, dict):
        return None
    key, level, target = (affix.get(field) for field in ('id', 'level', 'object'))
    if (type(key) is not int or type(level) is not int or not 1 <= level <= cfg['affixes'].get(key, 0)
            or type(target) is not int or not 0 <= target <= 0xffffffff):
        return None
    claimed, clears = row.get('got_total_damage_reward_list'), row.get('clear_index_list', [])
    if not _indices(claimed, len(cfg['tiers'])) or not _indices(clears, cfg['stages']):
        return None
    return dict(activity_id=_BOSS, left_health_point=hp, got_coin_num=coins,
                affix=dict(id=key, level=level, object=target),
                got_total_damage_reward_list=claimed, clear_index_list=clears)


def world_boss_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录仅恢复已排期且有可信状态的醒岁除夕首领."""
    page = _world_boss_page(user, activities)
    return [(61201, page)] if page else []


def world_boss_query(user: dict, request: dict) -> dict:
    """11006 当前只确认了单个首领查询, 不为其它活动返回空成功."""
    if request.get('activity_id') != [_BOSS]:
        raise ValueError('未知首领查询')
    page = _world_boss_page(user, build_available_activities())
    if not page:
        raise ValueError('首领未开放或状态无效')
    return page


def world_boss_request(user: dict, command: int, request: dict) -> tuple[dict, list, list]:
    """整批核对血量后发放, 在领奖回调前同步领取标记, 随后更新库存和头像框."""
    if command != 61202 or request['activity_id'] != _BOSS:
        raise ValueError('首领编号无效')
    page = _world_boss_page(user, build_available_activities())
    if not page:
        raise ValueError('首领未开放或状态无效')
    ids = request['damage_reward_id_list']
    tiers = world_boss_catalog()['tiers']
    history = page['got_total_damage_reward_list']
    if not ids or not _indices(ids, len(tiers)) or set(ids).intersection(history):
        raise ValueError('首领奖励编号无效或已领取')
    items = []
    for key in ids:
        tier = tiers[key - 1]
        if page['left_health_point'] > tier['health']:
            raise ValueError('未达到首领血量要求')
        items.extend(dict(id=item, num=num) for item, num in tier['items'])
    gains = give_items(user, items)
    history.extend(ids)
    pushes = inventory_pushes(user)
    if any(item_catalog()[item['id']]['type'] == 12 for item in gains):
        pushes.append((32009, profile_snapshot(user)))
    return dict(result=0, reward_list=gains), [(61201, page)], pushes
