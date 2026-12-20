"""《江胡》本地卡组管理, 对战和匹配独立处理."""

from collections import Counter
from functools import lru_cache
import re
import time

from .activity_data import build_available_activities
from .gameplay_protocol import read_client_data

_ACTIVITY = 313431
_VISIBLE = 6
_NAME = re.compile(r'[0-9A-Za-z一-龥ぁ-ヿㇰ-ㇿ가-힯ᄀ-ᇏ㄰-㆏]*')


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """按配置读取初始牌组, 卡牌限制和本活动的解锁物品."""
    return read_client_data("""(function()
        local g=require('GameSetting')
        local c=require('BloodCardGameCardCfg')
        local r=require('BloodCardGameRecommendCardSetCfg')
        local items=require('ItemCfg')
        local out={initial=g.card_game_init_card_group.value,slots=g.card_game_group_num_limit.value[1],
            size=g.card_game_group_card_num_limit.value[1],gold=g.card_game_gold_card_limit.value[1],
            cards={},recommend=r.all}
        local sources={}
        for _,id in ipairs(items.get_id_list_by_type and items.get_id_list_by_type[27] or items.all) do
            local item=items[id]
            if item and item.type==27 and item.param[1]==313431 then sources[item.param[2]]=id end
        end
        for _,id in ipairs(c.all) do
            table.insert(out.cards,{id=id,limit=c[id].limit,gold=c[id].kind==99,item=sources[id] or 0})
        end
        return out
    end)()""")


def _open(activities: list) -> bool:
    """仅在模板和排期均匹配时接入卡组."""
    now = int(time.time())
    return any(row['activity_id'] == _ACTIVITY and row['template'] == 343 and row['state'] == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1) for row in activities)


def _owned(user: dict, rules: dict) -> dict:
    """初始牌按种类解锁, 额外卡牌由对应的 27 类物品解锁."""
    items = user.get('materials', {})
    if not isinstance(items, dict):
        raise ValueError('卡牌物品存档无效')
    owned = {}
    for card in rules['cards']:
        amount = items.get(str(card['item']), 0)
        if card['id'] in rules['initial'] or card['item'] and type(amount) is int and amount > 0:
            owned[card['id']] = card
    return owned


def _check_group(group: dict, rules: dict, owned: dict, slots: int) -> None:
    """检查槽位, 名称长度, 组内数量和金卡上限. 空名称代表客户端默认名."""
    if not isinstance(group, dict):
        raise ValueError('卡组格式无效')
    index, name, cards = group.get('index'), group.get('name'), group.get('card_id_list')
    if type(index) is not int or not 1 <= index <= slots:
        raise ValueError('卡组槽位无效')
    if (not isinstance(name, str) or len(name) > 16 or not _NAME.fullmatch(name)
            or sum(1 if c.isascii() else 2 for c in name) > 16):
        raise ValueError('卡组名称无效')
    if (not isinstance(cards, list) or len(cards) != rules['size']
            or any(type(i) is not int or i not in owned for i in cards)
            or any(n > owned[i]['limit'] for i, n in Counter(cards).items())
            or sum(owned[i]['gold'] for i in cards) > rules['gold']):
        raise ValueError('卡牌未解锁或超出上限')


def _restore(user: dict, rules: dict, owned: dict) -> tuple[dict, int]:
    """校验存档, 只在缺档时生成初始牌组. 保留配置范围内的隐藏槽位."""
    data = user.get('blood_card', {'activity_id': _ACTIVITY, 'current_group_index': 1,
                                   'card_group_list': [{'index': 1, 'name': '', 'card_id_list': list(rules['initial'])}]})
    if (not isinstance(data, dict) or data.get('activity_id') != _ACTIVITY
            or not isinstance(data.get('card_group_list'), list)):
        raise ValueError('卡组存档无效')
    groups = {}
    for group in data['card_group_list']:
        _check_group(group, rules, owned, rules['slots'])
        if group['index'] in groups:
            raise ValueError('卡组槽位重复')
        groups[group['index']] = group
    current = data.get('current_group_index')
    if type(current) is not int or current not in groups:
        raise ValueError('当前卡组不存在')
    return groups, current


def _state(groups: dict, current: int) -> dict:
    """按槽位排序, 保留清空后不连续的编号."""
    return {'activity_id': _ACTIVITY, 'current_group_index': current,
            'card_group_list': [groups[i] for i in sorted(groups)]}


def blood_card_pushes(user: dict, activities: list) -> list:
    """登录恢复首通记录并补齐空槽, 让客户端 ipairs 能遍历中间有空位的卡组."""
    if not _open(activities):
        return []
    from .blood_card_duel import _cleared
    rules = _catalog()
    try:
        owned = _owned(user, rules)
        groups, current = _restore(user, rules, owned)
        stages = [{'stage_id': stage, 'is_clear': True} for stage in _cleared(user)]
    except ValueError:
        return []
    for index in range(1, min(_VISIBLE, rules['slots']) + 1):
        groups.setdefault(index, {'index': index, 'name': '', 'card_id_list': []})
    return [(68051, dict(_state(groups, current), card_id_list=sorted(owned), stage_list=stages))]


def blood_card_request(user: dict, command: int, request: dict) -> tuple:
    """保存, 清空或启用卡组. 清空当前组时选取剩余最小可见编号."""
    if request.get('activity_id') != _ACTIVITY or not _open(build_available_activities()):
        raise ValueError('江胡活动未开放')
    rules = _catalog()
    owned = _owned(user, rules)
    groups, current = _restore(user, rules, owned)
    slots = min(_VISIBLE, rules['slots'])
    response = {'result': 0}
    if command == 68080:
        group = request['card_group']
        _check_group(group, rules, owned, slots)
        if request['recommend_id'] and request['recommend_id'] not in rules['recommend']:
            raise ValueError('推荐卡组不存在')
        groups[group['index']] = group
    else:
        index = request['group_index']
        if index not in groups or index > slots:
            raise ValueError('未保存该卡组')
        if command == 68082:
            del groups[index]
            if not groups or min(groups) > slots:
                raise ValueError('不能清空最后一组')
            if index == current:
                current = min(groups)
            response['current_group_index'] = current
        elif command == 68084:
            current = index
        else:
            raise ValueError('未知卡组操作')
    user['blood_card'] = _state(groups, current)
    return response, [], []
