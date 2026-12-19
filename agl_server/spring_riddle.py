"""宵灯谜面按题保存尝试，答对后自动结算累计档位。"""

from functools import lru_cache
import time

from .activity_data import build_available_activities
from .battle_rewards import inventory_pushes
from .gameplay_protocol import read_client_data
from .resident_minigames import reward_pairs
from .resident_points import activity_point_claims, point_reward_history, point_reward_index
from .server_clock import business_day


RIDDLE_ACTIVITY = 111781


@lru_cache(maxsize=1)
def _catalog() -> tuple[dict, dict, int]:
    """读取题目选项、累计答对档位与答错冷却秒数。"""
    data = read_client_data("""(function()
        local quizzes=require('ActivitySpringFestivalRiddleCfg')
        local points=require('ActivityPointRewardCfg')
        local settings=require('GameSetting')
        local result={questions={},tiers={},cooldown=settings.activity_spring_festival_riddle_punish_time.value[1]*60}
        for _,id in ipairs(quizzes.get_id_list_by_activity_id[111781]) do
            local quiz=quizzes[id]
            result.questions[#result.questions+1]={id=id,correct=quiz.correct_answer,count=#quiz.answer_list}
        end
        for _,id in ipairs(points.get_id_list_by_activity_id[111781]) do
            result.tiers[#result.tiers+1]={id=id,need=points[id].need}
        end
        return result
    end)()""")
    return ({row['id']: row for row in data['questions']},
            {row['need']: row['id'] for row in data['tiers']}, data['cooldown'])


def _opened(activities: list[dict], now: int) -> bool:
    """核对灯谜活动编号、模板和时间窗口。"""
    return any(row['activity_id'] == RIDDLE_ACTIVITY and row['template'] == 178
               and row.get('state', 1) == 1
               and row.get('start_time', 0) <= now < row.get('stop_time', now + 1)
               for row in activities)


def _solved(answers: dict, quiz: int) -> bool:
    """以已提交选项和题库判断该题是否已经答对。"""
    question = _catalog()[0].get(quiz)
    return bool(question and question['correct'] in answers.get(str(quiz), []))


def _today(state: dict, now: int) -> bool:
    """同一业务日最后一次答对后不能继续作答。"""
    return (business_day(state.get('last_answer_time', 0)) == business_day(now)
            and _solved(state.get('answers', {}), state.get('last_answer_quiz', 0)))


def spring_riddle_pushes(user: dict, activities: list[dict]) -> list[tuple]:
    """恢复尝试过的选项、最近答题时间和实际发放的奖励档位编号。"""
    now = int(time.time())
    if not _opened(activities, now):
        return []
    state = user.get('spring_riddle', {})
    answers = state.get('answers', {})
    history, _ = point_reward_history(user.get('resident', {}).get('point_rewards', []))
    rows = [{'quiz_id': quiz, 'answer': answers[str(quiz)], 'correct': int(_solved(answers, quiz))}
            for quiz in _catalog()[0] if answers.get(str(quiz))]
    return [(64061, {'activity_id': RIDDLE_ACTIVITY, 'is_today_answer': int(_today(state, now)),
                     'last_answer_time': state.get('last_answer_time', 0),
                     'last_answer_quiz': state.get('last_answer_quiz', 0), 'answer_history': rows,
                     'admitted_award': activity_point_claims(history, RIDDLE_ACTIVITY)})]


def spring_riddle_request(user: dict, command: int, request: dict) -> tuple[dict, list]:
    """答错也成功记录，跨业务日清除冷却，答对后只发当前累计档位一次。"""
    now = int(time.time())
    if command != 64062 or request['activity_id'] != RIDDLE_ACTIVITY or not _opened(build_available_activities(), now):
        raise ValueError('宵灯谜面未开放')
    questions, tiers, cooldown = _catalog()
    quiz, answer = request['quiz_id'], request['answer']
    question = questions.get(quiz)
    if not question or not 1 <= answer <= question['count']:
        raise ValueError('题目或选项无效')
    state = user.setdefault('spring_riddle', {})
    last = state.get('last_answer_time', 0)
    if last > now or _today(state, now) or (business_day(last) == business_day(now) and now - last < cooldown):
        raise ValueError('当日已答对或正在冷却')
    answers = state.setdefault('answers', {})
    choices = answers.setdefault(str(quiz), [])
    if answer in choices or _solved(answers, quiz):
        raise ValueError('选项已提交或题目已答对')
    choices.append(answer)
    state.update(last_answer_time=now, last_answer_quiz=quiz)
    if answer != question['correct']:
        return {'result': 0}, []
    tier = tiers[sum(_solved(answers, key) for key in questions)]
    history, valid = point_reward_history(user.setdefault('resident', {}).setdefault('point_rewards', []))
    if not valid:
        raise ValueError('灯谜领奖记录无效')
    if tier in history:
        return {'result': 0}, []
    rewards = reward_pairs(user, point_reward_index()[tier]['reward_item_list'])
    history.append(tier)
    return {'result': 0, 'reward_list': rewards}, inventory_pushes(user)
