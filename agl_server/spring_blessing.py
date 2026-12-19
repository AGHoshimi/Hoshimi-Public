"""春节预热信件、祈愿选择和新禧同欢的系统信及祈福。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items
from .resident_points import activity_point_claims, point_reward_history
from .server_clock import business_day

PREHEAT, WELFARE = 212531, 222541


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """使用可选句子的真实长度、系统信顺序、首个奖池和逐次补签费用。"""
    cfg = read_client_data("""(function()
        local letters=require('ActivityBlessingLetterCfg')
        local pools=require('ActivityRewardPoolCfg')
        local items=require('ActivityRewardPoolItemCfg')
        local settings=require('GameSetting')
        local result={options={},system={},items={},limit=settings.spring_preheat_2_8_progress_max.value[1],
            score=settings.spring_preheat_2_8_letter_getscore.value[1],
            costs=settings.spring_festival_supplementary_sign.value,
            points=require('ActivityPointRewardCfg').get_id_list_by_activity_id[222541]}
        for _,id in ipairs(letters.get_id_list_by_activity_id[212531]) do
            local letter=letters[id]
            if letter.type==2 then
                result.letter=id
                for i,line in ipairs(letter.option_button_list) do
                    for j,button in ipairs(line) do
                        if button~=0 then
                            result.options[#result.options+1]=#letter.fixed_or_option_text_list[i][j]
                        end
                    end
                end
                break
            end
        end
        for _,id in ipairs(letters.get_id_list_by_activity_id[222541]) do
            if letters[id].type==1 then result.system[#result.system+1]=letters[id].reward_list end
        end
        for _,pool in ipairs(pools.all) do
            if pools[pool].activity_id==222541 then
                result.cost=pools[pool].cost_once
                for _,id in ipairs(items.get_id_list_by_activity_id[pool]) do
                    local reward=items[id].reward
                    result.items[#result.items+1]={id,reward,require('ItemCfg')[reward[1]].type}
                end
                break
            end
        end
        return result
    end)()""")
    cfg['items'] = {key: (pair, kind) for key, pair, kind in cfg['items']}
    return cfg


def _days(activities: list[dict], now: int) -> dict[int, int]:
    """与登录活动页使用相同的缺省窗口和业务日边界。"""
    result = {}
    for row in activities:
        key = row['activity_id']
        if (key, row['template']) not in ((PREHEAT, 253), (WELFARE, 254)):
            continue
        start = row.get('start_time', now - 7 * 86400)
        if row.get('state', 1) == 1 and start <= now < row.get('stop_time', now + 1):
            result[key] = business_day(now) - business_day(start) + 1
    return result


def _validate_letter(row: dict, cfg: dict) -> None:
    """信件必须填满全部可选句，两枚贴纸可以留空但不能重复。"""
    options, stickers = row.get('optional_content_index'), row.get('sticker_id_list')
    if (row.get('letter_id') != cfg['letter'] or not isinstance(options, list)
            or len(options) != len(cfg['options'])
            or any(type(key) is not int or not 1 <= key <= limit for key, limit in zip(options, cfg['options']))
            or not isinstance(stickers, list) or len(stickers) != 2
            or any(type(key) is not int or key < 0 for key in stickers)
            or stickers[0] and stickers[0] == stickers[1]):
        raise ValueError('祝福信内容无效')


def _selected(pairs: list, cfg: dict) -> set[int]:
    """校验有序的每日奖励对，同一池条目只能选择一次。"""
    selected = set()
    for pair in pairs:
        if not isinstance(pair, dict):
            raise ValueError('祈福选择记录无效')
        for field in ('first_reward_id', 'second_reward_id'):
            key = pair.get(field)
            if type(key) is not int or key not in cfg['items'] or key in selected:
                raise ValueError('祈福奖励无效或已选')
            selected.add(key)
    return selected


def _state(user: dict) -> dict:
    """按原始信件和选奖恢复进度，不为缺席的日期代选奖励。"""
    cfg = _catalog()
    saved = user.get('spring_blessing', {})
    if not isinstance(saved, dict):
        raise ValueError('春节祈福记录无效')
    letters, pairs = saved.get('letters', []), saved.get('pairs', [])
    if (not isinstance(letters, list) or not isinstance(pairs, list)
            or not len(pairs) <= len(letters) <= cfg['limit']):
        raise ValueError('祝福信数量无效')
    last = 0
    for letter in letters:
        if not isinstance(letter, dict):
            raise ValueError('祝福信记录无效')
        _validate_letter(letter, cfg)
        stamp = letter.get('time')
        if type(stamp) is not int or not 0 < stamp <= 0xffffffff or business_day(stamp) <= business_day(last):
            raise ValueError('祝福信日期无效')
        last = stamp
    _selected(pairs, cfg)
    for field, limit in (('received', len(cfg['system'])), ('prayed', len(pairs))):
        days = saved.get(field, [])
        if (not isinstance(days, list) or any(type(day) is not int or not 1 <= day <= limit for day in days)
                or len(days) != len(set(days))):
            raise ValueError('祈福领取记录无效')
    count = saved.get('resigns', 0)
    if type(count) is not int or not 0 <= count <= len(saved.get('prayed', [])):
        raise ValueError('补签次数无效')
    return saved


def _point(user: dict) -> int:
    """任务发放的爆竹是累计积分，用于解锁上上签档位。"""
    value = user.get('materials', {}).get('53089', 0)
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError('春节福利积分无效')
    return value


def spring_blessing_score(user: dict, activity: int, item: int, history: list[int]) -> int:
    """预热按已写信数计分，福利按已开放天数顺序领取每日积分档位。"""
    day = _days(build_available_activities(), int(time.time())).get(activity)
    if not day:
        raise ValueError('春节活动未开放')
    cfg = _catalog()
    if activity == PREHEAT:
        return len(_state(user).get('letters', [])) * cfg['score']
    index = len(activity_point_claims(history, WELFARE))
    if index >= min(day, len(cfg['points'])) or item != cfg['points'][index]:
        raise ValueError('春节福利积分档位未开放')
    return _point(user)


def spring_blessing_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """两期按各自窗口推送，延续已选奖励和通用积分领取历史。"""
    days = _days(activities, int(time.time()))
    if not days:
        return []
    cfg, saved = _catalog(), _state(user)
    letters, pairs = saved.get('letters', []), saved.get('pairs', [])
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    pushes = []
    if PREHEAT in days:
        pushes.append((76401, dict(activity_id=PREHEAT, letter_storage=len(letters),
                                   progress=len(letters) * cfg['score'], select_reward_list=pairs,
                                   last_write_time=letters[-1]['time'] if letters else 0,
                                   got_point_id_list=activity_point_claims(history, PREHEAT))))
    if WELFARE in days:
        day = days[WELFARE]
        system = [{'day': key, 'is_reward': int(key in saved.get('received', []))}
                  for key in range(1, min(day, len(cfg['system'])) + 1)]
        pushes.append((76411, dict(activity_id=WELFARE, day=day, point=_point(user), system_letter=system,
                                   player_letter_list=[], select_reward_list=pairs,
                                   point_reward_list=activity_point_claims(history, WELFARE),
                                   receive_reward_list=saved.get('prayed', []), re_sign_num=saved.get('resigns', 0))))
    return pushes


def _write(user: dict, saved: dict, request: dict, now: int) -> None:
    """每日只能寄出一封本地祝福信，贴纸按当前名片库存校验。"""
    from .profile_data import profile_data
    cfg = _catalog()
    letters = saved.setdefault('letters', [])
    if len(letters) >= cfg['limit'] or letters and business_day(letters[-1]['time']) >= business_day(now):
        raise ValueError('已写信或达到上限')
    _validate_letter(request, cfg)
    stickers = set(request['sticker_id_list']) - {0}
    if stickers and not stickers.issubset(profile_data(user)['all_sticker_list']):
        raise ValueError('未拥有贴纸')
    letters.append(dict(time=now, letter_id=request['letter_id'], sticker_id_list=request['sticker_id_list'],
                        optional_content_index=request['optional_content_index']))


def _pray(user: dict, saved: dict, today: int, kind: int) -> tuple[list, bool]:
    """当日用上上签，补签取最早漏签日，扣费前要求两项奖励都有明确选择。"""
    cfg = _catalog()
    prayed = saved.setdefault('prayed', [])
    pairs = saved.get('pairs', [])
    if kind == 0:
        day, cost = today, cfg['cost']
    elif kind == 1:
        day = next((key for key in range(1, min(today, cfg['limit'] + 1)) if key not in prayed), 0)
        count = saved.get('resigns', 0)
        cost = cfg['costs'][min(count, len(cfg['costs']) - 1)]
    else:
        raise ValueError('祈福类型无效')
    if not 1 <= day <= len(pairs) or day in prayed:
        raise ValueError('祈福日期无效、尚未选奖或已领取')
    pair = pairs[day - 1]
    rewards = [cfg['items'][pair[key]] for key in ('first_reward_id', 'second_reward_id')]
    spend_items(user, [{'id': cost[0], 'num': cost[1]}])
    prayed.append(day)
    if kind == 1:
        saved['resigns'] = count + 1
    return [reward for reward, _ in rewards], any(category in (12, 22, 23, 26) for _, category in rewards)


def spring_blessing_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """预热只记选择，福利领取与扣费、库存及名片更新共同提交。"""
    from .profile_likes import profile_snapshot
    now = int(time.time())
    activity = PREHEAT if command in (76402, 76404) else WELFARE
    today = _days(build_available_activities(), now).get(activity)
    if request['activity_id'] != activity or not today:
        raise ValueError('春节活动未开放')
    saved = _state(user)
    user['spring_blessing'] = saved
    if command == 76402:
        _write(user, saved, request, now)
        return {'result': 0}, []
    if command == 76404:
        pairs = saved.setdefault('pairs', [])
        if request['day'] != len(pairs) + 1 or len(pairs) >= len(saved.get('letters', [])):
            raise ValueError('未按写信顺序选择奖励')
        _selected([*pairs, request['select_reward_list']], _catalog())
        pairs.append(request['select_reward_list'])
        return {'result': 0}, []
    if command == 76412:
        day = request['day']
        received = saved.setdefault('received', [])
        system = _catalog()['system']
        if not 1 <= day <= min(today, len(system)) or day in received:
            raise ValueError('系统信未开放或已领取')
        received.append(day)
        items, profile = system[day - 1], False
    elif command == 76414:
        items, profile = _pray(user, saved, today, request['type'])
    else:
        raise ValueError('未知春节祈福请求')
    gains = give_items(user, [{'id': item, 'num': num} for item, num in items])
    pushes = inventory_pushes(user)
    if profile:
        pushes.append((32009, profile_snapshot(user)))
    return {'result': 0, 'reward_list': gains}, pushes
