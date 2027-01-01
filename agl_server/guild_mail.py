"""公会特殊福利邮件."""

from .communications import append_mail, check_mail_delivery, mail_brief
from .server_clock import business_day


def _assist_counts(user: dict) -> dict:
    """校验按周归档的个人助战次数, 退会后仍可领取已获得的奖励."""
    from .guild_boss import _rules
    counts = user.get('guild_assists', {})
    limit = _rules()['assistCap']
    if not isinstance(counts, dict) or any(
            not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 9
            or str(int(key)) != key or type(count) is not int or not 1 <= count <= limit
            for key, count in counts.items()):
        raise ValueError('公会助战次数无效')
    return counts.copy()


def _record_assist(user: dict, week: int) -> None:
    """在提供者副本上累计本周有效借用, 每周单独封顶."""
    from .guild_boss import _rules
    counts = _assist_counts(user)
    key = str(week)
    counts[key] = min(_rules()['assistCap'], counts.get(key, 0) + 1)
    user['guild_assists'] = counts


def _settle_assists(user: dict, now: int) -> bool:
    """周一刷新后合并补发已结束周次, 邮箱满时保留待发次数供下次读档重试."""
    if not user.get('guild_assists'):
        return False
    from .guild_boss import _rules
    try:
        counts = _assist_counts(user)
        week = (business_day(now) - 4) // 7
        due = [key for key in counts if int(key) < week]
        if not due:
            return False
        item, amount = _rules()['assist']
        rewards = [dict(id=item, num=amount * sum(counts.pop(key) for key in due))]
        check_mail_delivery(user, rewards)
        append_mail(user, '联合攻坚助战奖励', '感谢为公会成员提供助战, 请领取附件中的奖励.', '深空之眼', rewards, now)
    except (ValueError, TypeError, KeyError):
        return False
    user['guild_assists'] = counts
    user['guild_assist_mail_id'] = user['next_mail_id'] - 1
    return True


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
