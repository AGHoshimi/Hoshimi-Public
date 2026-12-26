"""本机评价、预约与关注奖励邮件。"""

from functools import lru_cache
import time

from .communications import append_mail, check_mail_delivery
from .gameplay_protocol import read_client_data
from .item_catalog import validate_rewards


@lru_cache(maxsize=1)
def follow_gifts() -> dict:
    """按平台顺序读取完整的邮件和附件配置，微博与微信的模板编号顺序相反。"""
    rows = read_client_data('''(function()
        local settings=require('GameSetting')
        local templates=require('MailTemplateCfg')
        local names={'weibo','wechat','bilibili','twitter','facebook','discord','youtube'}
        local ids={4002,4001,4003,4004,4005,4006,4007}
        local result={}
        for platform,name in ipairs(names) do
            local row=templates[ids[platform]]
            local gift=settings[name..'_follow_reward']
            if row and row.mail_title and row.mail_desc and row.mail_sender and gift and #gift.value>0 then
                result[#result+1]={platform=platform,title=row.mail_title,content=row.mail_desc,
                    sender=row.mail_sender,items=gift.value}
            end
        end
        return result
    end)()''')
    return {row['platform']: row for row in rows}


def deliver_follow_gift(user: dict, platform: int) -> int:
    """本地按平台投递一次，删除或过期的邮件不清除投递记录。"""
    gift = follow_gifts().get(platform)
    if gift is None:
        raise ValueError('关注平台未开放')
    delivered = user.get('follow_gifts', [])
    if platform in delivered:
        return 6903
    rewards = validate_rewards([{'id': item, 'num': count} for item, count in gift['items']])
    check_mail_delivery(user, rewards)
    append_mail(user, gift['title'], gift['content'], gift['sender'], rewards, int(time.time()))
    user['follow_gifts'] = [*delivered, platform]
    return 0


def reservation_data(user: dict) -> dict:
    """登录时只恢复明确保存的预约，未操作的旧档保持未预约。"""
    state = user.get('survey_reservation')
    return {'state': 1 if type(state) is int and state == 1 else 0}


def update_survey(user: dict, command: int, request: dict) -> bool:
    """按评价界面和预约回调校验选择，重复上报无需再次保存。"""
    if command == 40012:
        key, value = 'survey_praise_button', request['btn']
        if value not in (1, 2, 3):
            raise ValueError('评价按钮无效')
    elif command == 40024:
        key, value = 'survey_reservation', request['state']
        if value != 1:
            raise ValueError('预约状态无效')
    else:
        raise ValueError('未知评价或预约指令')
    if type(user.get(key)) is int and user[key] == value:
        return False
    user[key] = value
    return True


def survey_data(user: dict, now: int) -> dict:
    """只展示有效期内且编号唯一的服务端问卷, 领奖复用相同的资格和附件."""
    rows = user.get('survey_list', [])
    result = []
    seen = set()
    if not isinstance(rows, list):
        return {'survey_list': []}
    for row in rows:
        if not isinstance(row, dict):
            return {'survey_list': []}
        fields = ('id', 'type', 'start_time', 'stop_time', 'status', 'chapter', 'chapter_type')
        if (any(type(row.get(k)) is not int or not 0 <= row[k] < 2**32 for k in fields)
                or not row['id'] or row['id'] in seen or row['status'] not in (0, 1, 2)):
            return {'survey_list': []}
        seen.add(row['id'])
        if not row['start_time'] <= now < row['stop_time']:
            continue
        texts = ('question_num', 'url', 'name')
        items = row.get('attachment_list', [])
        if (any(not isinstance(row.get(k), str) for k in texts) or not isinstance(items, list)
                or any(not isinstance(item, dict) or any(type(item.get(k)) is not int for k in ('id', 'num'))
                       for item in items)):
            continue
        try:
            attachments = validate_rewards(items) if items else []
        except ValueError:
            continue
        result.append({**{key: row[key] for key in fields + texts}, 'attachment_list': attachments})
    return {'survey_list': result}


def claim_survey(user: dict, command: int, request: dict) -> tuple:
    """按客户端的完成状态 1 领取一次附件, 领取标记 2 和库存一起提交."""
    from .battle_rewards import inventory_pushes
    from .item_catalog import give_items

    rows = survey_data(user, int(time.time()))['survey_list']
    row = next((entry for entry in rows if entry['id'] == request['id']), None)
    if row is None or not row['attachment_list']:
        return dict(result=6902), [], []
    if row['status'] != 1:
        return dict(result=6901 if row['status'] == 2 else 6900), [], []
    rewards = give_items(user, row['attachment_list'])
    saved = next(entry for entry in user['survey_list'] if entry['id'] == row['id'])
    saved['status'] = 2
    return dict(result=0, item_list=rewards), [], inventory_pushes(user)
