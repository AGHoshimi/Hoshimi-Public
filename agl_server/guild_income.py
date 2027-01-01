"""公会成员的任务收益与周结算, 不涉及个人背包."""

from functools import lru_cache

from .gameplay_protocol import read_client_data

_INCOME_FIELDS = ('club_exp', 'weekly_gain_exp', 'weekly_gain_coin', 'vitality',
                  'total_vitality', 'last_week_total_vitality')


@lru_cache(maxsize=1)
def _income_levels() -> list[dict]:
    """按客户端等级顺序计算各级所需的累计经验和本级周限."""
    return read_client_data("""(function()
        local cfg=require('ClubLevelCfg')
        local levels,threshold={},0
        for level=1,require('GameSetting').club_max_level.value[1] do
            local row=cfg[level]
            levels[level]={threshold=threshold,capacity=row.user_num_max,
                experience=row.max_exp_per_week,coin=row.max_currency_per_week}
            threshold=threshold+row.club_level_exp
        end
        return levels
    end)()""")


def _income_ledger(guild: dict, day: int) -> tuple[dict, int]:
    """校验完整的收益快照, 仅在副本上滚动周次, 防止残缺记录重置周限."""
    if not isinstance(guild, dict) or type(day) is not int or not 4 <= day <= 0xFFFFFFFF:
        raise ValueError('公会收益记录无效')
    week = (day - 4) // 7
    ledger = dict.fromkeys(_INCOME_FIELDS, 0)
    ledger['club_income_week'] = week
    if ledger.keys().isdisjoint(guild):
        return ledger, 1
    for key in ledger:
        value = guild.get(key)
        if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
            raise ValueError('公会收益记录无效')
        ledger[key] = value
    levels = _income_levels()
    experience = ledger['club_exp']
    level = sum(row['threshold'] <= experience for row in levels)
    rules = levels[level - 1]
    elapsed = week - ledger['club_income_week']
    if (elapsed < 0 or experience > levels[-1]['threshold']
            or ledger['weekly_gain_exp'] > min(experience, rules['experience'])
            or ledger['weekly_gain_coin'] > rules['coin']
            or ledger['vitality'] + ledger['last_week_total_vitality'] > ledger['total_vitality']):
        raise ValueError('公会收益记录无效')
    if elapsed:
        ledger.update(club_income_week=week, weekly_gain_exp=0, weekly_gain_coin=0, vitality=0,
                      last_week_total_vitality=ledger['vitality'] if elapsed == 1 else 0)
    return ledger, level


def _guild_income(guild: dict, day: int) -> dict:
    """生成公会与会长的只读收益字段, 损坏的记录按初始公会展示."""
    try:
        page, level = _income_ledger(guild, day)
        del page['club_income_week']
    except ValueError:
        page, level = dict.fromkeys(_INCOME_FIELDS, 0), 1
    return dict(page, level=level, member_count_limit=_income_levels()[level - 1]['capacity'])


class _SharedIncome:
    """请求内的会长账本副本, 只在个人奖励与回包全部就绪后提交."""
    def __init__(self, guild: dict):
        self.before = guild
        self.after = guild.copy()


def _credit_guild_income(user: dict, rewards: list[dict], day: int) -> None:
    """经验和结晶共用会长周限, 活跃度只记入完成任务的成员."""
    from .local_guild import _guild
    from .user_storage import get_user_manager
    guild = _guild(user)
    if not guild:
        raise ValueError('公会成员身份无效')
    if guild['owner_id'] == user['uid']:
        _credit_ledger(guild, rewards, day)
        return
    personal = [r for r in rewards if r['id'] == 52003]
    shared = [r for r in rewards if r['id'] != 52003]
    if shared:
        change = user.get('_guild_income')
        if change is None:
            leader = get_user_manager().read_social_user(guild['owner_id'])
            change = _SharedIncome(leader['local_guild'])
        _credit_ledger(change.after, shared, day)
        if change.after != change.before:
            user['_guild_income'] = change
    if personal:
        _credit_ledger(guild, personal, day)


def _credit_ledger(guild: dict, rewards: list[dict], day: int) -> None:
    """按本批入账前的等级封顶, 全部校验通过后同时更新收益与可用结晶."""
    from .local_guild import _welfare_balance

    ledger, level = _income_ledger(guild, day)
    balance = _welfare_balance(guild, ledger['club_income_week'])['num']
    if not isinstance(rewards, list):
        raise ValueError('公会任务奖励无效')
    if not rewards:
        return
    levels = _income_levels()
    rules = levels[level - 1]
    for reward in rewards:
        if not isinstance(reward, dict):
            raise ValueError('公会任务奖励无效')
        item, amount = reward.get('id'), reward.get('num')
        if type(item) is not int or type(amount) is not int or not 0 < amount <= 0xFFFFFFFF:
            raise ValueError('公会任务奖励无效')
        if item == 52001:
            gain = min(amount, rules['coin'] - ledger['weekly_gain_coin'])
            ledger['weekly_gain_coin'] += gain
            balance += gain
        elif item == 52002:
            gain = min(amount, rules['experience'] - ledger['weekly_gain_exp'],
                       levels[-1]['threshold'] - ledger['club_exp'])
            ledger['weekly_gain_exp'] += gain
            ledger['club_exp'] += gain
        elif item == 52003:
            ledger['vitality'] += amount
            ledger['total_vitality'] += amount
        else:
            raise ValueError('公会任务奖励无效')
        if balance > 0x7FFFFFFF or ledger['total_vitality'] > 0xFFFFFFFF:
            raise ValueError('公会收益超过上限')
    guild.update(ledger, club_welfare_crystal=balance)
