"""剧情插画、图鉴奖励和加载图选择。"""

from functools import lru_cache

from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> tuple[int, dict, dict]:
    """首次使用时读取当前版本的插画奖励和已读剧情条件。"""
    data = read_client_data('''(function()
        local c = require('CollectPictureCfg')
        local rows = {}
        for _, id in ipairs(c.all) do
            local v = c[id]
            local story = v.unlock_condition == 800 and v.additional_parameter[1] or 0
            rows[#rows+1] = {id=id, story=story, reward=v.reward}
        end
        return {limit=require('GameSetting').loading_pic_max.value[1], rows=rows}
    end)()''')
    rewards, stories = {}, {}
    for row in data['rows']:
        rewards[row['id']] = row['reward']
        if row['story']:
            stories.setdefault(row['story'], []).append(row['id'])
    return data['limit'], rewards, stories


def _owned(user: dict) -> dict[int, dict]:
    """按编号索引当前账号的插画，重复存档不能用于二次领奖。"""
    rows = user.get('illustrated', {}).get('inbetweening_info', [])
    owned = {row['id']: row for row in rows}
    if len(owned) != len(rows):
        raise ValueError('插画存档编号重复')
    return owned


def unlock_story_pictures(user: dict, stories: list) -> list:
    """按已读顺序补齐旧档或本次新读的剧情插画，保留原领取和阅读状态。"""
    if not stories:
        return []
    by_story = _catalog()[2]
    owned = set(_owned(user))
    added = []
    for story in stories:
        for picture in by_story.get(story, ()):
            if picture not in owned:
                added.append({'id': picture, 'is_receive': 0, 'is_view': 0})
                owned.add(picture)
    if added:
        user.setdefault('illustrated', {}).setdefault('inbetweening_info', []).extend(added)
    return added


def claim_pictures(user: dict, request: dict) -> dict:
    """整批校验已解锁的插画，在同一账号副本上发奖并记录已领。"""
    ids = request.get('id_list', [])
    owned = _owned(user)
    if not ids or len(ids) != len(set(ids)) or len(ids) > len(owned):
        raise ValueError('插画列表无效')
    catalog = _catalog()[1]
    rewards = []
    for picture in ids:
        if picture not in owned or owned[picture].get('is_receive') != 0 or not catalog.get(picture):
            raise ValueError('插画不可领取')
        rewards.extend({'id': item, 'num': count} for item, count in catalog[picture])
    items = give_items(user, rewards)
    for picture in ids:
        owned[picture]['is_receive'] = 1
    return {'result': 0, 'item_list': items, 'inventory': inventory_pushes(user)}


def loading_pictures(user: dict) -> list:
    """过滤旧版本已失效的加载图，保留首次出现的顺序。"""
    limit, catalog, _ = _catalog()
    owned = _owned(user)
    return [i for i in dict.fromkeys(user.get('loading_pictures', [])) if i in catalog and i in owned][:limit]


def set_loading_pictures(user: dict, cmd: int, request: dict) -> bool:
    """全量和单项修改均校验最终列表，失败时不改变原选择。"""
    if cmd == 52016:
        ids = request.get('all_id_list', [])
    else:
        ids = loading_pictures(user)
        if request['type']:
            ids.append(request['id'])
        else:
            ids.remove(request['id'])
    limit, catalog, _ = _catalog()
    owned = _owned(user)
    if len(ids) > limit or len(ids) != len(set(ids)) or any(i not in catalog or i not in owned for i in ids):
        raise ValueError('加载图列表无效')
    if user.get('loading_pictures') == ids:
        return False
    user['loading_pictures'] = ids
    return True
