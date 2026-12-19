"""单人生存的限定阵容、最长生存秒数和逐档奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_progress import progress
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """按关卡机制或攻击属性选出自有角色候选，试用角色仅使用指定模板。"""
    rows = read_client_data("""(function()
        local cfg=require('ActivitySoloSlayerCfg')
        local heroes=require('HeroCfg')
        local rows={}
        for _,id in ipairs(cfg.all) do
            local game=cfg[id]
            local kind,required=game.limit_type[1],game.limit_type[2]
            assert(kind==1 or kind==2)
            local allowed={}
            for _,hero in ipairs(heroes.all) do
                local fields=heroes[hero]
                local values=kind==1 and fields.mechanism_type or fields.ATK_attribute
                if type(values)=='table' then
                    for _,value in ipairs(values) do
                        if value==required then allowed[#allowed+1]=hero break end
                    end
                end
            end
            rows[#rows+1]={child=id,parent=game.main_activity_id,stage=game.stage_id,
                trials=game.hero_standard_system_id_list,heroes=allowed,tiers=game.reward_item_list}
        end
        return rows
    end)()""")
    for row in rows:
        row['tiers'] = dict(row['tiers'])
    return {row['child']: row for row in rows}


def _opened(activities: list[dict]) -> dict[int, dict]:
    """主子活动都在开放期且归属一致时显示关卡。"""
    now = int(time.time())
    active = {row['activity_id']: row for row in activities if row['template'] in (157, 158)
              and row.get('state', 1) == 1 and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}
    if not active:
        return {}
    games = {}
    for child, game in _catalog().items():
        parent = active.get(game['parent'])
        if (parent and parent['template'] == 157 and child in parent['sub_activity_id_list']
                and active.get(child, {}).get('template') == 158):
            games[child] = game
    return games


def _state(user: dict, game: dict) -> tuple[dict, int, list]:
    """未参与时返回负一，旧档的最短通关时间不作为生存记录。"""
    row = progress(user, 39, game['stage'])
    best = row.get('survival_time', -1)
    claims = row.get('got_reward_list', [])
    if (type(best) is not int or not -1 <= best <= 0xffffffff // 1000
            or not isinstance(claims, list) or any(type(seconds) is not int or seconds not in game['tiers']
            or seconds > best for seconds in claims) or len(set(claims)) != len(claims)):
        raise ValueError('单人生存成绩或领取记录无效')
    return row, best, claims


def survive_solo_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """每个开放的子活动单独推送最高秒数和已领取的时间档位。"""
    pages = []
    for child, game in _opened(activities).items():
        _, best, claims = _state(user, game)
        pages.append((61053, {'activity_info': {'activity_id': child, 'survival_time': best,
                                                'got_reward_list': claims}}))
    return pages


def prepare_survive_solo(user: dict, common: dict) -> int:
    """客户端目标是实际关卡，活动编号是子活动，允许队伍空位。"""
    game = _opened(build_available_activities()).get(common.get('activity_id'))
    team = [member for member in common['hero_list'] if member['hero_id']]
    if (not game or common['dest'] != game['stage'] or common.get('battle_times', 1) not in (0, 1)
            or len(team) != 1):
        raise ValueError('单人生存关卡或人数无效')
    hero = team[0]['hero_id']
    if team[0]['hero_type'] == 2:
        valid = hero in game['trials']
    else:
        valid = (team[0]['hero_type'] == 1 and hero in game['heroes']
                 and any(row['id'] == hero and row.get('unlock', 1) for row in user.get('heroes', [])))
    if not valid:
        raise ValueError('单人生存角色不符合关卡限制')
    _state(user, game)
    return game['stage']


def validate_survive_solo(user: dict, battle: dict) -> None:
    """复核战斗快照和完赛计时，拒绝以服务端等待时间替代原生战报。"""
    if prepare_survive_solo(user, battle['common']) != battle['config']['id']:
        raise ValueError('单人生存关卡与快照不符')
    report = battle.get('reported')
    if report and report['result'] in (1, 2):
        elapsed = report['info'].get('2')
        if type(elapsed) is not int or not 0 < elapsed <= 0xffffffff:
            raise ValueError('单人生存战报缺少有效计时')


def survive_solo_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """按秒数而非档位序号领取，奖励与领取历史共用事务。"""
    game = _opened(build_available_activities()).get(request['id'])
    if command != 61054 or not game:
        raise ValueError('单人生存关卡未开放')
    row, best, claims = _state(user, game)
    seconds = request['time']
    if seconds not in game['tiers'] or seconds > best or seconds in claims:
        raise ValueError('单人生存奖励未达成或已领取')
    gains = give_items(user, [{'id': item, 'num': count} for item, count in game['tiers'][seconds]])
    row.setdefault('got_reward_list', []).append(seconds)
    return {'result': 0, 'give': gains}, inventory_pushes(user)
