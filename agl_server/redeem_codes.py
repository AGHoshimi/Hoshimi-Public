"""GM 兑换码管理与邮件投递, 领取记录和账号通过恢复日志共同提交."""

from copy import deepcopy
import re
import time

from . import user_storage
from .communications import append_mail, check_mail_delivery
from .item_catalog import validate_rewards


def normalized_code(value):
    """兑换码统一为大写 ASCII, 限制输入长度和允许字符."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value.strip()):
        raise ValueError('兑换码须为 1 至 64 位字母, 数字, 下划线或连字符')
    return value.strip().upper()


def code_store(manager):
    """每次从磁盘读取共享次数和历史, 保留已禁用兑换码的记录."""
    store = manager._load_json(user_storage.DATA_DIR / 'redeem-codes.json', {'codes': {}})
    return validate_code_store(store)


def validate_code_store(store):
    """读取配置和恢复事务时验证全部记录, 损坏的领取历史必须中止操作."""
    if not isinstance(store, dict) or not isinstance(store.get('codes'), dict):
        raise OSError('兑换码存档无效')
    for code, row in store['codes'].items():
        if (not isinstance(code, str) or not re.fullmatch(r'[A-Z0-9_-]{1,64}', code)
                or not isinstance(row, dict) or row.get('code') != code
                or row.get('kind') not in ('account', 'single') or type(row.get('enabled')) is not bool):
            raise OSError('兑换码存档无效')
        start, end, limit = (row.get(key) for key in ('start', 'end', 'limit'))
        claims, rewards = row.get('claims'), row.get('rewards')
        if (type(start) is not int or type(end) is not int or not 0 <= start < end < 2**32
                or type(limit) is not int or not 0 <= limit <= 2147483647
                or row['kind'] == 'single' and limit != 1
                or not isinstance(claims, dict) or limit and len(claims) > limit
                or not isinstance(rewards, list) or not rewards):
            raise OSError('兑换码存档无效')
        for uid, timestamp in claims.items():
            if (not isinstance(uid, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', uid)
                    or int(uid) >= 2**63 or type(timestamp) is not int or not 0 <= timestamp < 2**32):
                raise OSError('兑换码领取记录无效')
        totals = {}
        for reward in rewards:
            if (not isinstance(reward, dict) or type(reward.get('id')) is not int
                    or not 0 < reward['id'] < 2**32 or type(reward.get('num')) is not int
                    or not 0 < reward['num'] <= 2_000_000_000):
                raise OSError('兑换码奖励记录无效')
            item = reward['id']
            totals[item] = totals.get(item, 0) + reward['num']
            if totals[item] > 2_000_000_000:
                raise OSError('兑换码奖励记录无效')
    return store


def code_rows(manager):
    """供本机 GM 查看配置, 使用次数与领取账号记录."""
    with manager._lock:
        return list(code_store(manager)['codes'].values())


def save_code(manager, values):
    """创建或编辑固定配置, 已领取记录独立保留且禁止缩减至已用次数以下."""
    code = normalized_code(values.get('code'))
    kind = values.get('kind')
    enabled = values.get('enabled')
    start, end, limit = (values.get(key) for key in ('start', 'end', 'limit'))
    if kind not in ('account', 'single') or type(enabled) is not bool:
        raise ValueError('兑换类型或启用状态无效')
    if (type(start) is not int or type(end) is not int or not 0 <= start < end < 2**32
            or type(limit) is not int or not 0 <= limit <= 2147483647):
        raise ValueError('兑换码有效期或总次数无效')
    if kind == 'single':
        limit = 1
    raw_rewards = values.get('rewards')
    if not isinstance(raw_rewards, list) or any(not isinstance(row, dict) for row in raw_rewards):
        raise ValueError('请配置兑换奖励')
    rewards = validate_rewards(raw_rewards)
    if not rewards:
        raise ValueError('请配置兑换奖励')
    with manager._lock:
        store = code_store(manager)
        previous = store['codes'].get(code, {})
        claims = previous.get('claims', {})
        if limit and limit < len(claims):
            raise ValueError('总次数不能少于已兑换次数')
        store['codes'][code] = dict(code=code, kind=kind, enabled=enabled, start=start, end=end,
                                    limit=limit, rewards=rewards, claims=claims)
        manager._save_json(user_storage.DATA_DIR / 'redeem-codes.json', store)


def redeem_code(manager, uid, value):
    """只为已鉴权会话领取, 失败不占次数, 重试不重复投递邮件."""
    try:
        code = normalized_code(value)
    except ValueError:
        return 1
    with manager._lock:
        store = code_store(manager)
        row = store['codes'].get(code)
        if row is None:
            return 1
        if str(uid) in row['claims']:
            return 2
        now = int(time.time())
        if not row['enabled'] or not row['start'] <= now < row['end']:
            return 3
        if row['limit'] and len(row['claims']) >= row['limit']:
            return 4
        user = deepcopy(manager.get_user_by_uid(uid))
        if not user:
            return 1
        try:
            check_mail_delivery(user, row['rewards'])
            append_mail(user, '兑换码奖励', '兑换成功, 请领取附件奖励.', '兑换码', row['rewards'], now)
        except ValueError:
            return 5
        row['claims'][str(uid)] = now
        # 固定路径保存完整提交意图, 恢复完成前其他读写会被存储层阻止.
        manager._save_json(user_storage.DATA_DIR / 'redeem.pending', {'user': user, 'store': store})
        manager._redeem_recovery = True
        manager._recover_redeem_change()
        return 0
