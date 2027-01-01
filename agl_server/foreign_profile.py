"""本机玩家的公开名片及展示角色。"""

import time

from .battle_heroes import owned_battle_hero
from .battle_rewards import equipment_data
from .hero_oath import oath_state
from .hero_preferences import hero_info_data
from .loadout_storage import servant_data
from .local_social import public_profile, visible_player
from .profile_likes import profile_snapshot
from .profile_notices import profile_notices


def _brief(info: dict) -> dict:
    """从角色当前有效外观提取名片简表。"""
    base = info['hero_base_info']
    return {'hero_id': base['id'], 'star': base['star'], 'using_skin': base['using_skin']}


def foreign_loadouts(target: dict, heroes: list[dict]) -> list[dict]:
    """复用实际配装，外部客户端按模板编号查找刻印，忽略背包和预览字段。"""
    equipment = equipment_data(target)['equip_list']
    servants = servant_data(target)['servant_list']
    chips = {row['hero_id']: row['secondary'] for row in target.get('chips', {}).get('hero_chip_state', [])}
    rows = []
    for info in heroes:
        member = owned_battle_hero(info, equipment, servants)
        base = member['hero_base_info']
        base['weapon'].pop('servant_uid', None)
        equips = [{'equip_id': item['prefab_id'], 'exp': item['exp'], 'race': item['race'],
                   'now_break_level': item['now_break_level'], 'enchant_slot_list': item['enchant_slot_list']}
                  for item in member['equip_list']]
        rows.append({'hero_base_info': base, 'equip_list': equips, 'using_hero_chip': chips.get(base['id'], []),
                     'dorm_level': member['dorm_level'], 'trust': member['trust']})
    return rows


def foreign_profile(user: dict, command: int, request: dict, online: bool) -> dict:
    """只在查询副本上整理到期装饰，按展示顺序返回已解锁角色及其誓约。"""
    if command == 32020 and request['type'] != 1:
        raise ValueError('不支持的展示类型')
    uid = request['user_id']
    target = visible_player(user, uid)
    profile_notices(target, int(time.time()))
    profile = profile_snapshot(target)
    owned = {h['hero_base_info']['id']: h for h in hero_info_data(target)['hero_info_list'] if h['unlock']}
    ids = [i for i in dict.fromkeys(profile['heroes']) if i in owned]
    heroes = [owned[i] for i in ids]
    oaths = []
    for hero_id in ids:
        state = oath_state(target, hero_id)
        oaths.append({'hero_id': hero_id, 'oath': state['oath'], 'nick': state['nick']})
    result = {'result': 0, 'user_id': uid, 'hero_oath_display': oaths}
    if command == 32020:
        result['hero_list'] = foreign_loadouts(target, heroes)
        return result

    result.update(base_info=public_profile(target), sign=profile['sign'], level=target.get('level', 1),
                  is_online=int(online), hero_list=[_brief(h) for h in heroes], hero_id_list=ids,
                  birthday=target.get('birthday', {'month': 0, 'day': 0}), likes=profile['likes'],
                  used_tag_list=profile['used_tag_list'], information_background_id=profile['information_background_id'],
                  post_background_id=profile['poster_background_id'])
    if profile['poster_girl'] in owned:
        result['poster_hero'] = _brief(owned[profile['poster_girl']])
    for sticker in profile['sticker_show_info']:
        if sticker['page_id'] == profile['sticker_background']:
            result['sticker_show_info'] = sticker
            break
    return result
