"""薇儿丹蒂特别挑战的章节、训练进度和周末首领战."""

from dataclasses import dataclass
from functools import lru_cache

from .activity_battle import activity_battle_millis, activity_battle_team
from .battle_rewards import drop_config, roll_drops
from .gameplay_protocol import read_client_data


@lru_cache(maxsize=1)
def _battle_rules() -> dict:
    """按关卡组内顺序取训练难度, 不使用所有关卡都相同的 level 字段."""
    data = read_client_data("""(function()
        local setting=require('GameSetting')
        local main=require('ActivityHeroChallengeCfg')[242841]
        local battles=require('BattleVerthandiExclusiveCfg')
        local groups=battles.get_id_list_by_sub_type
        local data={stages={},limits={},rewards={},training={},story=#groups[1],
            daily=setting.activity_hero_challenge_max_num.value[1],
            base=setting.activity_hero_challenge_boss_basescore.value[1],
            score=setting.activity_hero_challenge_boss_timescore.value}
        for kind=1,5 do
            for rank,id in ipairs(groups[kind]) do
                local row=battles[id]
                local prior=row.pre_need_unlock_id_list
                local team=row.hero_list[1]
                assert(row.type==66 and row.sub_type==kind and team[2]>0 and row.drop_lib_id>0)
                assert(#prior<=1 and (kind==5 or (prior[1] or 0)==(groups[kind][rank-1] or 0)))
                table.insert(data.stages,{id=id,kind=kind,rank=rank,trial=team[2],
                    prior=prior[1] or 0,drop=row.drop_lib_id})
            end
        end
        for index=1,3 do
            local levels=main['affix_group_'..index]
            local grades=setting['activity_hero_challenge_train_num_'..index].value
            assert(#levels>0 and #grades>0)
            table.insert(data.limits,levels[#levels][1])
            table.insert(data.training,grades)
        end
        local pool=require('ActivityRewardPoolCfg').get_id_list_by_activity_id[242851][1]
        local items=require('ActivityRewardPoolItemCfg')
        for _,id in ipairs(items.get_id_list_by_activity_id[pool]) do
            local row=items[id]
            assert(row.activity_id==pool and row.total>0 and row.reward[2]>0)
            table.insert(data.rewards,{id=id,total=row.total,item=row.reward[1],num=row.reward[2]})
        end
        return data
    end)()""")
    data['stages'] = {stage['id']: stage for stage in data['stages']}
    return data


def _number(value, limit: int = 0xffffffff) -> bool:
    """区分布尔标记和可由协议无损表达的计数."""
    return type(value) is int and 0 <= value <= limit


def _passed(ids: list, kind: int) -> list:
    """逐关核对同一组的通关顺序, 首领关不要求互为前置."""
    if not isinstance(ids, list):
        raise ValueError('特别挑战关卡列表无效')
    stages = _battle_rules()['stages']
    seen = set()
    for key in ids:
        stage = stages.get(key) if _number(key) else None
        if (not stage or stage['kind'] != kind or key in seen
                or stage['prior'] and stage['prior'] not in seen):
            raise ValueError('特别挑战通关记录无效')
        seen.add(key)
    return list(ids)


def _boss_state(user: dict, day: int) -> dict:
    """跨日只清本日战斗记录, 旧版无日期的首领记录保留至本次业务日结束."""
    saved = user.get('sp_hero_boss', dict(activity_id=242851, stage_id_list=[], fight_cnt=0,
                                          score_info_list=[], got_award_cfg_list=[], is_start=False))
    if (not isinstance(saved, dict) or saved.get('activity_id') != 242851
            or not _number(saved.get('day', day), day) or type(saved.get('is_start')) is not bool
            or not _number(saved.get('fight_cnt')) or not isinstance(saved.get('score_info_list'), list)
            or not isinstance(saved.get('got_award_cfg_list'), list)):
        raise ValueError('首领挑战记录无效')
    daily = _passed(saved.get('stage_id_list'), 5)
    scores = {}
    for row in saved['score_info_list']:
        if not isinstance(row, dict) or not _number(row.get('stage_id')) or not _number(row.get('score')):
            raise ValueError('首领成绩无效')
        stage = row['stage_id']
        if stage in scores or _battle_rules()['stages'].get(stage, {}).get('kind') != 5:
            raise ValueError('首领成绩关卡无效或重复')
        scores[stage] = dict(stage_id=stage, score=row['score'])
    limits = {row['id']: row['total'] for row in _battle_rules()['rewards']}
    awards = saved['got_award_cfg_list']
    for award in awards:
        if not _number(award) or not limits.get(award):
            raise ValueError('首领刻印记录无效')
        limits[award] -= 1
    today = saved.get('day', day) == day
    return dict(activity_id=242851, stage_id_list=daily if today else [], fight_cnt=saved['fight_cnt'] if today else 0,
                score_info_list=list(scores.values()), got_award_cfg_list=list(awards))


@dataclass
class SPBattleState:
    """共用次数按日重置, 章节与三类训练进度独立于首领的每日挑战记录."""
    day: int
    story: list[int]
    training: dict[int, dict]
    times: int
    boss: dict

    def story_left(self) -> int:
        """只允许给尚未首通的剧情关安排日程."""
        return _battle_rules()['story'] - len(self.story)

    def stage(self, common: dict) -> dict:
        """校验关卡归属、章节前置和固定试用队, 首领另需关联子活动开放."""
        stage = _battle_rules()['stages'].get(common['dest'])
        if not stage:
            raise ValueError('特别挑战关卡不存在')
        kind = stage['kind']
        if common['activity_id'] not in (0, 242841) and not (kind == 5 and common['activity_id'] == 242851):
            raise ValueError('特别挑战活动不匹配')
        if kind != 1 and self.story_left() or kind == 5 and not self.boss['is_start']:
            raise ValueError('特别挑战章节尚未开放')
        passed = self.story if kind == 1 else self.training.get(kind, {}).get('passed_level', [])
        if stage['prior'] and stage['prior'] not in passed:
            raise ValueError('特别挑战前置关卡未完成')
        team = activity_battle_team(common, [stage['trial']])
        if len(team) != 1 or team[0].kind != 2:
            raise ValueError('特别挑战必须使用指定试用角色')
        return stage

    def _train(self, stage: dict, rewarded: bool) -> None:
        """按关卡难度和本场开始前的熟练度找第一个适用档位, 用尽次数只记通关."""
        kind = stage['kind']
        row = self.training.setdefault(kind, dict(type=kind, value=0, passed_level=[]))
        if stage['id'] not in row['passed_level']:
            row['passed_level'].append(stage['id'])
        if rewarded:
            rules = _battle_rules()
            grades = rules['training'][stage['rank'] - 1]
            gain = next((amount for limit, amount in grades if row['value'] <= limit), grades[-1][1])
            row['value'] = min(rules['limits'][kind - 2], row['value'] + gain)

    def _boss_win(self, stage: int, info: dict, rewarded: bool) -> list:
        """本地按剩余时间加分, 有奖励次数时每场按配置顺序轮取一件未耗尽的刻印."""
        rules = _battle_rules()
        rate, cap = rules['score']
        score = rules['base'] + max(0, cap - activity_battle_millis(info) * rate // 1000)
        scores = self.boss['score_info_list']
        for row in scores:
            if row['stage_id'] == stage:
                row['score'] = max(row['score'], score)
                break
        else:
            scores.append(dict(stage_id=stage, score=score))
        if not rewarded:
            return []
        self.boss['fight_cnt'] += 1
        if stage not in self.boss['stage_id_list']:
            self.boss['stage_id_list'].append(stage)
        awards = self.boss['got_award_cfg_list']
        available = [row for row in rules['rewards'] if awards.count(row['id']) < row['total']]
        if not available:
            return []
        reward = min(available, key=lambda row: awards.count(row['id']))
        awards.append(reward['id'])
        return [dict(id=reward['item'], num=reward['num'])]

    def complete(self, stage: dict, info: dict) -> list:
        """剧情只给首通奖励, 训练和首领共享每日有奖次数, 不重复走普通战斗掉落."""
        kind = stage['kind']
        extra = []
        if kind == 1:
            if stage['id'] in self.story:
                return []
            self.story.append(stage['id'])
        else:
            rewarded = self.times < _battle_rules()['daily']
            if kind == 5:
                extra = self._boss_win(stage['id'], info, rewarded)
            else:
                self._train(stage, rewarded)
            if not rewarded:
                return []
            self.times += 1
        return roll_drops(drop_config(stage['drop']), 1) + extra

    def save(self, user: dict) -> dict:
        """固定业务日并以原协议字段保存进度, 日戳不出现在下发消息中."""
        page = dict(passed_chapter_level_list=self.story, challenge_times=self.times,
                    train_list=[self.training[kind] for kind in sorted(self.training)])
        user['sp_hero_battle'] = dict(day=self.day, **page)
        user['sp_hero_boss'] = dict(day=self.day, **self.boss)
        return page


def sp_battle_state(user: dict, day: int, boss_open: bool) -> SPBattleState:
    """校验战斗记录及分组上限, 根据子活动和北京时间业务日决定首领可用性."""
    rules = _battle_rules()
    saved = user.get('sp_hero_battle', dict(day=day, challenge_times=0, passed_chapter_level_list=[], train_list=[]))
    if (not isinstance(saved, dict) or not _number(saved.get('day'), day)
            or not _number(saved.get('challenge_times'), rules['daily']) or not isinstance(saved.get('train_list'), list)):
        raise ValueError('特别挑战战斗记录无效')
    story = _passed(saved.get('passed_chapter_level_list'), 1)
    training = {}
    for row in saved['train_list']:
        kind = row.get('type') if isinstance(row, dict) else None
        if (type(kind) is not int or not 2 <= kind <= 4 or kind in training
                or not _number(row.get('value'), rules['limits'][kind - 2])):
            raise ValueError('特别挑战训练记录无效')
        training[kind] = dict(type=kind, value=row['value'], passed_level=_passed(row.get('passed_level'), kind))
    boss = _boss_state(user, day)
    boss['is_start'] = boss_open and (day + 3) % 7 >= 5
    times = saved['challenge_times'] if saved['day'] == day else 0
    return SPBattleState(day, story, training, max(times, min(rules['daily'], boss['fight_cnt'])), boss)
