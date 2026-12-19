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
