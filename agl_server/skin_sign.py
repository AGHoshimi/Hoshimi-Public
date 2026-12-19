"""换装签到的当日机会、累计解锁、付费补签及独立赠礼。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .sign_progress import business_date

SKIN_SIGN_COMMANDS = {11081, 11098, 11100, 11106}


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按当前模板区分两版签到，并读取有序奖励、补签价格和重复角色转换。"""
    return read_client_data("""(function()
        local result={games={},heroes={}}
        local activities=require('ActivityCfg')
        local signs=require('ActivityCumulativeSignCfg')
        local rewards=require('SignCfg')
        for _,id in ipairs(signs.all) do
            local row=signs[id]
            local template=activities[id].activity_template
            if template==231 or template==249 or template==340 then
                local game={id=id,legacy=template~=340,kind=row.type,minimum=row.limit_level,
                    ids=row.config_list,costs=row.cost_item_list~='' and row.cost_item_list or {},
                    gift=row.gift_item_list~='' and row.gift_item_list or {},rewards={}}
                for _,entry in ipairs(row.config_list) do
                    game.rewards[tostring(entry)]=rewards[entry].reward
                end
                result.games[tostring(id)]=game
            end
        end
        local heroes=require('HeroCfg')
        local amounts=require('GameSetting').unlock_hero_need.value
        for _,name in ipairs({'ItemCfg','ItemCfg2'}) do
            local items=require(name)
            for _,id in ipairs(items.all or {}) do
                local row=items[id]
                if row and row.type==3 then
                    local hero=tonumber(row.icon)
                    if heroes[hero] then result.heroes[tostring(hero)]={id=id,quantity=amounts[heroes[hero].rare]} end
                end
            end
        end
        return result
    end)()""")


def _active(activities: list[dict]) -> dict[int, dict]:
    """活动状态和时间窗口同时有效时才提供登录资格或接受领取。"""
    now = int(time.time())
    return {row['activity_id']: {**row, 'stop_time': row.get('stop_time', now + 5 * 365 * 86400)}
            for row in activities if row.get('state', 1) == 1
            and row.get('start_time', now - 7 * 86400) <= now < row.get('stop_time', now + 5 * 365 * 86400)}


def _state(user: dict, game: dict) -> dict:
    """迁移既有签到次数；旧版机会不过夜，新版只在实际跨业务日时解锁一次。"""
    saved = user.setdefault('sign', {}).setdefault('seven', {}).setdefault(str(game['id']), {'count': 0})
    if 'skin_day' not in saved:
        saved.update(skin_day=saved.get('date', ''), gain_reward=list(game['ids'])[:saved['count']],
                     unlock_reward=[], today_buy_num=0, unlock_times=0, gift_reward=0)
    today = business_date().isoformat()
    if saved['skin_day'] != today:
        saved['skin_day'] = today
        if game['legacy']:
            saved['today_buy_num'] = 0
            saved['unlock_reward'] = []
        released = len(saved['gain_reward']) + len(saved['unlock_reward'])
        if released < len(game['ids']):
            saved['unlock_reward'].append(game['ids'][released])
    return saved


def _page(activity: int, game: dict, saved: dict) -> dict:
    """旧版投影签到次数与当日机会，新版保留未领取的配置编号列表。"""
    if game['legacy']:
        return {'activity_id': activity, 'sign_num': saved['count'],
                'today_buy_num': saved['today_buy_num'], 'left_sign_time': len(saved['unlock_reward'])}
    return {'activity_id': activity, **{key: list(saved[key]) for key in ('unlock_reward', 'gain_reward')},
            'unlock_times': saved['unlock_times'], 'gift_reward': saved['gift_reward']}


def skin_sign_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """登录与每日刷新同步已开放且满足等级的换装签到，不补发离线错过的天数。"""
    pushes = []
    for activity, row in _active(activities).items():
        if row['template'] not in (231, 249, 340):
            continue
        game = _catalog()['games'].get(str(activity))
        if game is not None and user.get('level', 1) >= game['minimum']:
            pushes.append((11080 if game['legacy'] else 11097, _page(activity, game, _state(user, game))))
    return pushes


def grant_activity_rewards(user: dict, pairs: list) -> list[dict]:
    """逐项发放，重复角色返回实际情报和转换来源，批量领取保留请求顺序。"""
    rewards = []
    for item, amount in pairs:
        conversion = _catalog()['heroes'].get(str(item))
        if conversion and any(hero['id'] == item for hero in user.get('heroes', [])):
            reward = {'id': conversion['id'], 'num': conversion['quantity'] * amount}
            give_items(user, [reward])
            rewards.append({**reward, 'convert_from': {'id': item, 'num': amount}})
        else:
            rewards.extend(give_items(user, [{'id': item, 'num': amount}]))
    return rewards


def skin_sign_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """整批检查免费资格或末期补签配额，费用、奖励和领取标记随账号原子保存。"""
    activity = request['activity_id']
    game = _catalog()['games'].get(str(activity))
    opened = _active(build_available_activities()).get(activity)
    if (game is None or opened is None or user.get('level', 1) < game['minimum']
            or game['legacy'] != (command == 11081)):
        raise ValueError('换装签到活动未开放或协议不匹配')
    saved = _state(user, game)
    if command == 11106:
        if not game['gift'] or saved['gift_reward']:
            raise ValueError('签到赠礼不存在或已经领取')
        rewards = grant_activity_rewards(user, game['gift'])
        saved['gift_reward'] = 1
    else:
        if command == 11098:
            ids = request['id_list']
            if not ids or len(ids) != len(set(ids)) or any(entry not in saved['unlock_reward'] for entry in ids):
                raise ValueError('签到奖励未解锁或已经领取')
        elif command == 11081 and saved['unlock_reward']:
            ids = [saved['unlock_reward'][0]]
        else:
            released = len(saved['gain_reward']) + len(saved['unlock_reward'])
            paid = saved['today_buy_num'] if game['legacy'] else saved['unlock_times']
            remaining_days = (opened['stop_time'] - int(time.time()) + 86399) // 86400
            if released >= len(game['ids']) or len(game['ids']) - remaining_days <= paid or not game['costs']:
                raise ValueError('签到补签尚未开放或次数已用尽')
            ids = [game['ids'][released]]
            if command == 11100 and request['id'] != ids[0]:
                raise ValueError('补签只能领取下一项未解锁奖励')
            price = saved['today_buy_num'] if game['kind'] == 2 else 0
            spend_items(user, [{'id': game['costs'][price][0], 'num': game['costs'][price][1]}])
            saved['today_buy_num'] += 1
            saved['unlock_times'] += 1
        rewards = grant_activity_rewards(user, [game['rewards'][str(entry)] for entry in ids])
        saved['gain_reward'].extend(ids)
        saved['unlock_reward'] = [entry for entry in saved['unlock_reward'] if entry not in ids]
        saved.update(count=len(saved['gain_reward']), date=business_date().isoformat(), time=int(time.time()))
    response = {'result': 0, 'rewards': rewards}
    if game['legacy']:
        response = {**_page(activity, game, saved), 'result': 0, 'item_list': rewards}
        response.pop('activity_id')
    return response, inventory_pushes(user)
