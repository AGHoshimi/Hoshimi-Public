"""单人公会特殊福利邮件."""

from .communications import append_mail, check_mail_delivery, mail_brief


def _deliver_guild_welfare(user: dict, item: int, count: int, now: int) -> list[tuple]:
    """在购买事务的账号副本中投递一封未拆封的礼包邮件, 返回邮箱摘要."""
    if type(item) is not int or item != 30032:
        raise ValueError('公会特殊福利礼包无效')
    if type(now) is not int or not 0 < now <= 0xFFFFFFFF - 30 * 86400:
        raise ValueError('公会特殊福利邮件时间无效')
    rewards = [{'id': item, 'num': count}]
    check_mail_delivery(user, rewards)
    append_mail(user, '公会特殊福利', '公会特殊福利已送达, 请领取附件中的礼包.', '深空之眼', rewards, now)
    return [(30001, mail_brief(user))]
