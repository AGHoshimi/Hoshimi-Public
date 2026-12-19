"""情人节答题、测谎问答与剧情照片奖励。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes, spend_items
from .gameplay_protocol import read_client_data
from .item_catalog import give_items


@lru_cache(maxsize=1)
def _catalog() -> dict[int, dict]:
    """从角色子活动读取题库、重玩费用和各剧情的固定掉落。"""
    rows = read_client_data("""(function()
        local activities=require('ActivityCfg')
        local quizzes=require('ActivityValentineCfg')
        local photos=require('ActivityValentineV3StageCfg')
        local drops=require('DropCfg')
        local rows={}
        for _,parent in ipairs({131861,212511}) do
            for _,id in ipairs(activities[parent].sub_activity_list) do
                local cfg=quizzes[id]
                rows[#rows+1]={parent=parent,id=id,questions=cfg.qa_id,choices=cfg.hero_qa_id~='' and cfg.hero_qa_id or {},
                    costs=cfg.cost_item~='' and cfg.cost_item or {},rewards=cfg.reward_item_list}
            end
        end
        for _,id in ipairs(photos.all) do
            local cfg=photos[id]
            local stories={}
            for index=1,3 do
                local pair=cfg['stage_storyid_and_dorpid_'..index]
                local drop=drops[pair[2]]
                assert(drop.random_drop=='' and drop.weight_drop=='', '情人节剧情存在随机掉落')
                local rewards={}
                for _,item in ipairs(drop.base_drop) do
                    assert(item[3]==100, '情人节剧情掉落概率无效')
                    rewards[#rewards+1]={item[1],item[2]}
                end
                stories[#stories+1]={id=pair[1],rewards=rewards}
            end
            rows[#rows+1]={id=id,parent=cfg.activity_id,stories=stories}
        end
        return rows
    end)()""")
    return {row['id']: row for row in rows}


def _opened(activities: list[dict]) -> dict[int, int]:
    """仅保留三种玩法及对应角色的有效排期。"""
    now = int(time.time())
    return {row['activity_id']: row['template'] for row in activities
            if row['template'] in (186, 187, 251, 252, 365, 366) and row.get('state', 1) == 1
            and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)}


def _quiz_open(row: dict, opened: dict) -> bool:
    """答题与测谎的角色编号、主活动和模板必须同时匹配。"""
    template = 186 if row['parent'] == 131861 else 251
    return 'questions' in row and opened.get(row['parent']) == template and opened.get(row['id']) == template + 1


def valentine_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """逐角色恢复答题记录，按剧情活动分别恢复已领列表。"""
    opened = _opened(activities)
    if not any(template in (186, 251, 365) for template in opened.values()):
        return []
    archive = user.get('valentine', {})
    pushed = set()
    pages = []
    for child, row in _catalog().items():
        parent = row['parent']
        if 'stories' in row:
            if opened.get(parent) == 365 and parent not in pushed:
                pushed.add(parent)
                pages.append((79421, {'activity_id': parent, 'got_story_reward': archive.get(str(parent), [])}))
        elif _quiz_open(row, opened):
            saved = archive.get(str(child), {})
            pages.append((64073, {'activity_id': child, 'clear_state': saved.get('clear_state', 0),
                                  'reward_state': saved.get('reward_state', 0), 'point': saved.get('point', 0),
                                  'qa_list': saved.get('qa_list', []), 'choose_list': saved.get('choose_list', [])}))
    return pages


def _answer(user: dict, row: dict, saved: dict, request: dict) -> tuple[dict, list]:
    """普通答题保存本次分数，测谎按角色轮换随机题，首次免费而后按配置扣费。"""
    point = request['point']
    question, choice = request.get('qa_id', 0), request.get('choose_id', 0)
    costs = []
    if row['choices']:
        if point or question not in row['questions'] or choice not in row['choices']:
            raise ValueError('测谎题目不属于当前角色')
        questions = saved.setdefault('qa_list', [])
        choices = saved.setdefault('choose_list', [])
        if len(questions) == len(row['questions']):
            questions.clear()
        if question in questions:
            raise ValueError('本轮已回答该题')
        if saved.get('clear_state'):
            costs = [{'id': item, 'num': amount} for item, amount in row['costs']]
            spend_items(user, costs)
        questions.append(question)
        if choice not in choices:
            choices.append(choice)
    elif point > len(row['questions']) or question or choice:
        raise ValueError('情人节答题分数或题号无效')
    saved.update(clear_state=1, point=point)
    return {'result': 0, 'cost_item_list': costs}, inventory_pushes(user) if costs else []


def valentine_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """校验活动和角色归属，按已读剧情或答题通关记录单次领奖。"""
    opened = _opened(build_available_activities())
    activity = request['activity_id']
    archive = user.setdefault('valentine', {})
    if command == 79422:
        child, story = request['id'], request['story_id']
        row = _catalog().get(child)
        if (not row or row['parent'] != activity or 'stories' not in row
                or opened.get(activity) != 365 or opened.get(child) != 366):
            raise ValueError('情人节剧情未开放')
        rewards = next((entry['rewards'] for entry in row['stories'] if entry['id'] == story), None)
        claimed = archive.setdefault(str(activity), [])
        if not rewards or story not in user.get('read_stories', []) or story in claimed:
            raise ValueError('情人节剧情无效、未读或已领取')
        claimed.append(story)
    else:
        row = _catalog().get(activity)
        if not row or not _quiz_open(row, opened):
            raise ValueError('情人节问答未开放')
        saved = archive.setdefault(str(activity), {})
        if command == 64074:
            return _answer(user, row, saved, request)
        if command != 64070 or not saved.get('clear_state') or saved.get('reward_state'):
            raise ValueError('情人节问答未完成或已领取')
        saved['reward_state'] = 1
        rewards = row['rewards']
    items = give_items(user, [{'id': item, 'num': amount} for item, amount in rewards])
    return {'result': 0, 'reward_list': items}, inventory_pushes(user)
