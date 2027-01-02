# -*- coding: utf-8 -*-
"""
Aether Gazer 用户数据与聊天持久化管理器 (UserManager)
支持：
- 多账号密码认证与独立数据持久化 (data/users/{uid}.json)
- 世界聊天历史记录持久化 (data/chat/world_chat.json)
- 好友私聊历史记录持久化 (data/chat/friend_chat.json)
- 自定义表情包配置持久化
- 线程安全读写与原子写入 (.tmp -> rename)
"""

import json
import os
from pathlib import Path
from config import BASE_DIR
import threading
import time
import secrets
import shutil
from .account_auth import password_record, password_matches
from typing import Any, Dict, List, Optional

DATA_DIR = BASE_DIR / "data"
USERS_DIR = DATA_DIR / "users"
CHAT_DIR = DATA_DIR / "chat"
META_FILE = USERS_DIR / "meta.json"
CHAT_FILE = CHAT_DIR / "world_chat.json"
FRIEND_CHAT_FILE = CHAT_DIR / "friend_chat.json"

DEFAULT_STICKERS = list(range(1, 17))


def record_login(user: dict, now: int) -> None:
    """保留最近一次跨日离线区间，避免连续认证覆盖活动开始前的登录记录。"""
    last = user.get('last_login_at')
    if type(last) is int and 0 < last <= now - 86400:
        user['login_gap'] = {'previous': last, 'returned': now}
    user['last_login_at'] = now


class UserManager:
    _instance = None
    _lock = threading.RLock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(UserManager, cls).__new__(cls)
                try:
                    cls._instance._init_storage()
                except Exception:
                    cls._instance = None
                    raise
        return cls._instance

    def _init_storage(self):
        USERS_DIR.mkdir(parents=True, exist_ok=True)
        CHAT_DIR.mkdir(parents=True, exist_ok=True)
        self._guild_recovery = False
        self._card_recovery = False
        self._account_recovery = False
        self._redeem_recovery = False
        self._recover_redeem_change()
        self._recover_account_change()
        self._recover_guild_change()
        self._recover_card_trade()

        if not META_FILE.exists():
            meta = {
                "next_uid": 10001,
                "next_msg_id": 1,
                "accounts": {},
                "tokens": {}
            }
            self._save_json(META_FILE, meta)

        if not CHAT_FILE.exists():
            self._save_json(CHAT_FILE, [])
        if not FRIEND_CHAT_FILE.exists():
            self._save_json(FRIEND_CHAT_FILE, [])

        # 确保默认账号 10001 存在
        if not any(name.casefold() == 'developer' for name in self.get_meta().get('accounts', {})):
            self.get_or_create_user(account="Developer", default_nick="Developer")

    def _load_json(self, path: Path, default: Any) -> Any:
        """仅对缺失文件使用默认值, 损坏或不可读文件必须中止当前操作."""
        if self._redeem_recovery:
            self._recover_redeem_change()
        if self._account_recovery:
            self._recover_account_change()
        if self._guild_recovery:
            self._recover_guild_change()
        if self._card_recovery:
            self._recover_card_trade()
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (OSError, ValueError) as error:
            raise OSError(f'存档无法读取, 已停止操作: {path}') from error

    def _save_json(self, path: Path, data: Any):
        """原子保存并将写入失败交给调用方，避免向客户端报告虚假成功。"""
        if self._redeem_recovery:
            self._recover_redeem_change()
        if self._account_recovery:
            self._recover_account_change()
        if self._guild_recovery:
            self._recover_guild_change()
        if self._card_recovery:
            self._recover_card_trade()
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if path.exists():
                os.replace(tmp, path)
            else:
                os.rename(tmp, path)
        except Exception as e:
            print(f"[存储错误] 保存 {path} 失败：{e}")
            raise

    def _recover_redeem_change(self):
        """恢复固定兑换日志, 邮件与全服次数全部落盘后删除日志."""
        self._redeem_recovery = False
        path = DATA_DIR / 'redeem.pending'
        try:
            journal = self._load_json(path, None)
            if journal is None:
                return
            if not isinstance(journal, dict):
                raise ValueError('兑换恢复记录无效')
            user, store = journal.get('user'), journal.get('store')
            if not isinstance(user, dict) or not isinstance(store, dict):
                raise ValueError('兑换恢复记录无效')
            uid = user['uid']
            if (type(uid) is not int or not 0 < uid < 2**63 or not isinstance(store.get('codes'), dict)
                    or not isinstance(user.get('account'), str) or not user['account']):
                raise ValueError('兑换恢复记录无效')
            from .redeem_codes import validate_code_store
            validate_code_store(store)
            self._save_json(USERS_DIR / f'{uid}.json', user)
            self._save_json(DATA_DIR / 'redeem-codes.json', store)
            path.unlink()
        except Exception as error:
            self._redeem_recovery = True
            raise OSError('兑换码事务恢复失败, 请检查存档目录') from error

    def get_meta(self) -> Dict[str, Any]:
        with self._lock:
            return self._load_json(META_FILE, {
                "next_uid": 10001,
                "next_msg_id": 1,
                "accounts": {},
                "tokens": {}
            })

    def _save_meta(self, meta: Dict[str, Any]):
        self._save_json(META_FILE, meta)

    def _save_new_account(self, user: dict, meta: dict):
        """先记录新账号与索引, 写入中断后在下一次访问或启动时继续提交."""
        self._save_json(DATA_DIR / 'account.pending', {
            'user': user, 'meta': meta, 'previous_meta': self.get_meta(),
        })
        self._account_recovery = True
        self._recover_account_change()

    def _recover_account_change(self):
        """恢复固定路径的新账号写入, 完成前禁止其他操作使用旧索引."""
        self._account_recovery = False
        path = DATA_DIR / 'account.pending'
        try:
            journal = self._load_json(path, None)
            if journal is None:
                if path.exists():
                    raise ValueError('账号恢复记录无效')
                return
            user, meta, previous = journal['user'], journal['meta'], journal['previous_meta']
            uid, account = user['uid'], user['account']
            if (type(uid) is not int or not 0 < uid < 2**63 - 1
                    or not isinstance(account, str) or not account
                    or meta['accounts'].get(account) != uid
                    or type(meta['next_uid']) is not int or meta['next_uid'] != uid + 1
                    or not isinstance(meta['tokens'], dict) or not isinstance(previous, dict)):
                raise ValueError('账号恢复记录无效')
            user_file = USERS_DIR / f'{uid}.json'
            current_meta = self._load_json(META_FILE, None)
            if current_meta != previous and current_meta != meta:
                raise ValueError('账号索引与恢复记录不一致')
            if os.path.lexists(user_file) and self._load_json(user_file, None) != user:
                raise ValueError('账号存档与恢复记录不一致')
            self._save_json(user_file, user)
            self._save_meta(meta)
            path.unlink()
        except Exception as error:
            self._account_recovery = True
            raise OSError('无法恢复未完成的账号创建, 请检查存档目录') from error

    def get_or_create_user(self, account: str, token: Optional[str] = None, default_nick: Optional[str] = None) -> Dict[str, Any]:
        """恢复已有账号或创建初始存档, 拒绝缺失的已登记存档和 UID 冲突."""
        with self._lock:
            meta = self._load_json(META_FILE, {
                "next_uid": 10001,
                "next_msg_id": 1,
                "accounts": {},
                "tokens": {}
            })
            accounts = meta.setdefault("accounts", {})
            tokens = meta.setdefault("tokens", {})

            if account in accounts:
                uid = accounts[account]
                user_file = USERS_DIR / f"{uid}.json"
                user_data = self._read_user(uid)
                if user_data:
                    if user_data.get('account') != account:
                        raise OSError('账号索引与存档不匹配')
                    changed = False
                    if token and user_data.get("token") != token:
                        old_token = user_data.get("token")
                        if old_token and old_token in tokens:
                            del tokens[old_token]
                        user_data["token"] = token
                        tokens[token] = uid
                        changed = True
                    record_login(user_data, int(time.time()))
                    changed = True
                    if changed:
                        self._save_json(user_file, user_data)
                        self._save_meta(meta)
                    return user_data
                raise OSError('已登记账号的存档缺失或为空, 请检查存档')

            uid = meta.get("next_uid", 10001)
            if type(uid) is not int or not 0 < uid < 2**63 - 1 or os.path.lexists(USERS_DIR / f'{uid}.json'):
                raise ValueError('账号 UID 分配异常, 请检查存档')
            meta["next_uid"] = uid + 1

            if not token:
                token = secrets.token_urlsafe(32)
            user_data = self._initial_account(uid, account, token, default_nick)
            accounts[account] = uid
            tokens[token] = uid
            self._save_new_account(user_data, meta)
            return user_data

    @staticmethod
    def _initial_account(uid: int, account: str, token: str, default_nick: Optional[str] = None) -> dict:
        """统一构造初始存档，伴侣建号时不签发游戏登录令牌。"""
        now_ts = int(time.time())
        nick = default_nick if default_nick else (account if account else f"User_{uid}")

        user_data = {
            "uid": uid,
            "account": account,
            "token": token,
            "nick": nick,
            "level": 80,
            "exp": 0,
            "gold": 99999999,
            "diamond": 999999,
            "stamina": 240,
            "icon": 1084,
            "icon_frame": 2001,
            "custom_stickers": list(DEFAULT_STICKERS),
            "created_at": now_ts,
            "last_login_at": now_ts
        }
        if account.casefold() != 'developer':
            from .account_defaults import new_account_defaults
            user_data.update(new_account_defaults())
        return user_data

    def read_social_user(self, uid: int) -> Optional[dict]:
        """只读独立账号副本，查询公开资料时不触发目标账号的存档修复和周期刷新。"""
        if type(uid) is not int or not 0 < uid < 2**63:
            return None
        with self._lock:
            if self._redeem_recovery:
                self._recover_redeem_change()
            if self._account_recovery:
                self._recover_account_change()
            if self._guild_recovery:
                self._recover_guild_change()
            if self._card_recovery:
                self._recover_card_trade()
            try:
                user = json.loads((USERS_DIR / f'{uid}.json').read_text(encoding='utf-8'))
            except FileNotFoundError:
                return None
        if not isinstance(user, dict) or user.get('uid') != uid:
            raise ValueError('社交账号与存档不匹配')
        return user

    def get_user_by_uid(self, uid: int) -> Optional[Dict[str, Any]]:
        """加载存档，备份修复通行证记录并补齐已保存等级对应的累计经验。"""
        with self._lock:
            user_file = USERS_DIR / f"{uid}.json"
            user = self._read_user(uid)
            if user:
                from .account_defaults import restore_player_exp
                from .passport_progress import passport_rewards
                received = passport_rewards(user)
                repaired = 'passport_rewards' in user and user['passport_rewards'] != received
                if repaired:
                    backup_dir = USERS_DIR / 'backup'
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(user_file, backup_dir / f'{uid}.passport-rewards-{time.time_ns()}.json')
                    user['passport_rewards'] = received
                restored = restore_player_exp(user)
                from .activity_periods import refresh_periods
                refreshed = refresh_periods(user, self)
                if repaired or restored or refreshed:
                    self.save_user(user)
            return user

    def _read_user(self, uid) -> Optional[dict]:
        """在刷新或写回前核对文件名与存档 UID, 防止错误索引修改其他账号."""
        text = str(uid)
        digits = text[1:] if text.startswith('+') else text
        if not digits.isascii() or not digits.isdecimal() or not 0 < int(digits) < 2**63:
            raise OSError('账号 UID 格式无效')
        user = self._load_json(USERS_DIR / f'{text}.json', None)
        if user is not None and (not isinstance(user, dict)
                or type(user.get('uid')) is not int or user['uid'] != int(digits)):
            raise OSError('账号 UID 与存档不匹配')
        return user

    @staticmethod
    def _validated_account(account: str, password: str) -> str:
        """校验电脑端登录和伴侣建号共用的账号名、密码。"""
        if not isinstance(account, str) or not account.strip() or len(account.strip()) > 64:
            raise ValueError('账号须为 1 至 64 个字符')
        account = account.strip()
        if any(ord(char) < 32 for char in account) or not isinstance(password, str) or not 1 <= len(password) <= 256:
            raise ValueError('账号或密码格式错误，密码须为 1 至 256 个字符')
        return account

    def create_local_account(self, account: str, password: str) -> int:
        """为伴侣分配普通账号, 校验 UID 范围且禁止覆盖已有文件."""
        account = self._validated_account(account, password)
        with self._lock:
            meta = self.get_meta()
            names = {name.casefold() for name in meta['accounts']}
            if account.casefold() == 'developer' or account.casefold() in names:
                raise ValueError('账号名已存在，请换一个账号名')
            uid = meta['next_uid']
            if type(uid) is not int or not 10001 < uid < 2**63 - 1 or os.path.lexists(USERS_DIR / f'{uid}.json'):
                raise ValueError('账号 UID 分配异常，请检查存档')
            user = self._initial_account(uid, account, '')
            user['password_auth'] = password_record(password)
            user['last_login_at'] = 0
            meta['accounts'][account] = uid
            meta['next_uid'] = uid + 1
            self._save_new_account(user, meta)
            return uid

    def authenticate_uid_password(self, value: str, password: str) -> dict:
        """仅允许安卓按数字 UID 登录已登记的存档，不回退到账号名注册。"""
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
            raise ValueError('请在手机号栏输入数字 UID')
        digits = value.lstrip('0')
        if not digits or len(digits) > 19 or int(digits) >= 2**63:
            raise ValueError('请在手机号栏输入数字 UID')
        if not isinstance(password, str) or not 1 <= len(password) <= 256:
            raise ValueError('密码须为 1 至 256 个字符')
        uid = int(digits)
        with self._lock:
            meta = self.get_meta()
            user = self.get_user_by_uid(uid)
            if not user or user.get('uid') != uid or str(meta['accounts'].get(user.get('account'))) != str(uid):
                raise ValueError('UID 不存在，请在 Hoshimi 伴侣中查看或新建账号')
            if not user.get('password_auth') and (uid != 10001 or user['account'].casefold() != 'developer'):
                raise ValueError('该账号尚未绑定密码')
            return self._login_with_password(meta, user, password)

    def authenticate_password(self, account: str, password: str) -> Dict[str, Any]:
        """保留电脑端按账号名登录或自动注册的行为。"""
        account = self._validated_account(account, password)
        with self._lock:
            meta = self.get_meta()
            account = next((name for name in meta['accounts'] if name.casefold() == account.casefold()), account)
            uid = meta['accounts'].get(account)
            user = self.get_user_by_uid(uid) if uid else None
            if not user:
                user = self.get_or_create_user(account)
                meta = self.get_meta()
            if user.get('account') != account:
                raise OSError('账号索引与存档不匹配')
            return self._login_with_password(meta, user, password)

    def _login_with_password(self, meta: dict, user: dict, password: str) -> dict:
        """在账号锁内验证或首次绑定密码, 保留已有昵称, 轮换令牌后先写存档再更新索引."""
        if user.get('password_auth') and not password_matches(password, user['password_auth']):
            raise ValueError('账号或密码错误')
        if not user.get('password_auth'):
            user['password_auth'] = password_record(password)
        meta['tokens'].pop(user.get('token'), None)
        user['token'] = secrets.token_urlsafe(32)
        nick = user.get('nick')
        if not isinstance(nick, str) or not nick:
            user['nick'] = user['account']
        record_login(user, int(time.time()))
        meta['tokens'][user['token']] = user['uid']
        self.save_user(user)
        self._save_meta(meta)
        return user

    def authenticate_token(self, token: str) -> Optional[Dict[str, Any]]:
        """只接受已绑定密码且与存档一致的有效随机令牌。"""
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            uid = self.get_meta().get('tokens', {}).get(token)
            user = self.get_user_by_uid(uid) if uid else None
            return user if user and user.get('password_auth') and secrets.compare_digest(user.get('token', ''), token) else None

    def revoke_token(self, token: str):
        """退出登录时撤销当前令牌，保留账号密码与游戏存档。"""
        with self._lock:
            meta = self.get_meta()
            if token in meta['tokens']:
                user = self.get_user_by_uid(meta['tokens'][token])
                if user and user.get('token') == token:
                    user['token'] = ''
                    self.save_user(user)
                del meta['tokens'][token]
                self._save_meta(meta)

    def save_user(self, user_data: Dict[str, Any]):
        """普通存档单文件替换, 公会奖励连同会长账本提交."""
        with self._lock:
            if '_guild_income' in user_data or '_guild_assist' in user_data:
                self._save_guild_income(user_data)
                return
            uid = user_data.get("uid")
            if uid:
                user_file = USERS_DIR / f"{uid}.json"
                self._save_json(user_file, user_data)

    _GUILD_FIELDS = ('local_guild', 'mails', 'next_mail_id', 'last_guild_message', 'guild_exit_at', 'guild_assists',
                     'guild_welfare_claims')

    def _save_guild_income(self, user: dict):
        """先写会长账本及助战次数, 以战果或领奖账号的原子写入为提交点."""
        from .guild_income import _SharedIncome
        from .guild_mail import _record_assist
        member = self.read_social_user(user['uid'])
        revision = user.get('guild_income_revision', 0)
        if (not member or member.get('guild_income_revision', 0) != revision
                or type(revision) is not int or not 0 <= revision < 2**63 - 1):
            raise ValueError('公会收益已变更')
        peers, entries = {}, []

        def stage(uid, field):
            """助战者也可能是会长, 同一账号仅写一次."""
            if uid not in peers:
                peers[uid] = self.read_social_user(uid)
            peer = peers[uid]
            if not peer or uid == user['uid']:
                raise ValueError('公会收益账号无效')
            before = {field: peer[field]} if field in peer else {}
            entries.append(dict(uid=uid, fields=[field], before=before, member=user['uid'], revision=revision + 1))
            return peer

        if '_guild_income' in user:
            change = user['_guild_income']
            leader = stage(user['local_guild']['owner_id'], 'local_guild')
            if not isinstance(change, _SharedIncome) or leader.get('local_guild') != change.before:
                raise ValueError('公会收益已变更')
            leader['local_guild'] = change.after
        if '_guild_assist' in user:
            if not isinstance(user['_guild_assist'], tuple):
                raise ValueError('公会助战记录无效')
            uid, week = user['_guild_assist']
            _record_assist(stage(uid, 'guild_assists'), week)
        path = DATA_DIR / 'guild.pending'
        self._save_json(path, entries)
        updated = dict(user, guild_income_revision=revision + 1)
        updated.pop('_guild_income', None)
        updated.pop('_guild_assist', None)
        try:
            for peer in peers.values():
                self.save_user(peer)
            self.save_user(updated)
        except Exception:
            self._recover_guild_change()
            raise
        user.pop('_guild_income', None)
        user.pop('_guild_assist', None)
        user['guild_income_revision'] = revision + 1
        try:
            path.unlink()
        except OSError:
            self._guild_recovery = True

    def _recover_guild_change(self):
        """成员收益以个人存档版本为提交点, 其他批量操作以删除日志为提交点."""
        path = DATA_DIR / 'guild.pending'
        self._guild_recovery = False
        try:
            if not path.exists():
                return
            entries = json.loads(path.read_bytes())
            if not isinstance(entries, list) or not entries:
                raise ValueError('公会恢复记录无效')
            for entry in entries:
                if 'member' in entry:
                    member = self.read_social_user(entry['member'])
                    if not member:
                        raise ValueError('公会收益账号缺失')
                    if member.get('guild_income_revision') == entry['revision']:
                        continue
                user = self.read_social_user(entry['uid'])
                if not user or not isinstance(entry['before'], dict):
                    raise ValueError('公会恢复账号无效')
                for field in entry['fields']:
                    if field not in self._GUILD_FIELDS:
                        raise ValueError('公会恢复字段无效')
                    if field in entry['before']:
                        user[field] = entry['before'][field]
                    else:
                        user.pop(field, None)
                self.save_user(user)
            path.unlink()
        except Exception as error:
            self._guild_recovery = True
            raise OSError('公会操作恢复失败') from error

    def save_guild_accounts(self, users: list[dict]):
        """公会批量投递或交接时只写入指定业务字段, 保留各账号其他数据."""
        with self._lock:
            entries, updates = [], []
            for changed in users:
                uid = changed['uid']
                current = self.read_social_user(uid)
                if not current:
                    raise ValueError('公会成员存档缺失')
                fields = [key for key in self._GUILD_FIELDS
                          if (key in current) != (key in changed) or current.get(key) != changed.get(key)]
                if not fields:
                    continue
                before = {key: current[key] for key in fields if key in current}
                entries.append(dict(uid=uid, fields=fields, before=before))
                for key in fields:
                    if key in changed:
                        current[key] = changed[key]
                    else:
                        current.pop(key, None)
                updates.append(current)
            if len(updates) <= 1:
                if updates:
                    self.save_user(updates[0])
                return
            path = DATA_DIR / 'guild.pending'
            self._save_json(path, entries)
            try:
                for user in updates:
                    self.save_user(user)
                path.unlink()
            except Exception:
                self._recover_guild_change()
                raise

    def reserve_card_trade_id(self) -> int:
        """频道按编号去重。先持久化序号，写入失败时允许跳号，不能复用。"""
        with self._lock:
            meta = json.loads(META_FILE.read_bytes())
            trade = meta.get('next_card_trade_id', 1)
            if type(trade) is not int or not 0 < trade < 2**35:
                raise ValueError('心愿编号超出客户端可解码范围')
            meta['next_card_trade_id'] = trade + 1
            self._save_meta(meta)
            return trade

    def _recover_card_trade(self) -> None:
        """恢复期间独占存储，内部读取两个账号时避免再次触发恢复。"""
        with self._lock:
            self._restore_card_accounts()

    def _restore_card_accounts(self) -> None:
        """第二份存档带有成交编号才算提交。中途退出只需恢复发布者的集卡字段。"""
        path = DATA_DIR / 'card-trade.pending'
        self._card_recovery = False
        try:
            try:
                journal = json.loads(path.read_bytes())
            except FileNotFoundError:
                return
            owner_id, guest_id, trade = journal['owner'], journal['guest'], journal['trade_id']
            before = journal['before']
            if (owner_id == guest_id or any(type(n) is not int or not 0 < n < 2**63
                                            for n in (owner_id, guest_id, trade)) or
                    not isinstance(before.get('cards'), dict) or
                    before['wish']['trade_id'] != trade or before['wish']['status'] != 0):
                raise ValueError('换卡恢复记录无效')
            owner = self.read_social_user(owner_id)
            guest = self.read_social_user(guest_id)
            if not owner or not guest:
                raise ValueError('换卡存档缺失')
            marker = guest.get('resident', {}).get('autochess_cards', {}).get('last_trade')
            committed = marker == {'user_id': owner_id, 'trade_id': trade}
            current = owner['resident']['autochess_cards']
            if committed or current != before:
                wish = current['wish']
                if (wish['trade_id'] != trade or wish['status'] != 1 or
                        wish['trade_user']['user_id'] != guest_id):
                    raise ValueError('换卡存档与恢复记录不一致')
                if not committed:
                    owner['resident']['autochess_cards'] = before
                    self.save_user(owner)
            path.unlink()
        except Exception as error:
            self._card_recovery = True
            raise OSError('无法恢复未完成的换卡') from error

    def save_card_trade(self, owner: dict, guest: dict, before: dict) -> None:
        """先写仅涉及卡牌的发布者，再写含奖励和成交编号的交换者。"""
        with self._lock:
            path = DATA_DIR / 'card-trade.pending'
            trade = before['wish']['trade_id']
            self._save_json(path, {'owner': owner['uid'], 'guest': guest['uid'],
                                   'trade_id': trade, 'before': before})
            try:
                self.save_user(owner)
                self.save_user(guest)
            except Exception:
                self._recover_card_trade()
                raise
            try:
                path.unlink()
            except OSError:
                # 已提交的奖励不可回滚，下次访问存档前凭成交编号清理日志。
                self._card_recovery = True

    def modify_currency(self, uid: int, gold: Optional[int] = None, diamond: Optional[int] = None,
                        stamina: Optional[int] = None, level: Optional[int] = None,
                        flower: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """修改明确的核心余额；移转之花指令设置客户端显示的三平台合计。"""
        with self._lock:
            user = self.get_user_by_uid(uid)
            if not user:
                return None
            if gold is not None:
                user['gold'] = max(0, int(gold))
                user.setdefault('currencies', {})['2'] = user['gold']
            if diamond is not None:
                user['diamond'] = max(0, int(diamond))
                user.setdefault('currencies', {})['1'] = user['diamond']
            if stamina is not None:
                user['stamina'] = max(0, int(stamina))
                user.setdefault('currencies', {})['4'] = user['stamina']
            if level is not None:
                from .account_defaults import player_levels
                levels = player_levels()
                user['level'] = max(1, min(len(levels), int(level)))
                user['total_exp'] = sum(row['exp'] for row in levels[:user['level'] - 1])
                user['exp'] = 0
            if flower is not None:
                for item, field, value in ((31, 'flower', flower), (30, 'flower_ios', 0), (32, 'flower_free', 0)):
                    user[field] = max(0, int(value))
                    user.setdefault('currencies', {})[str(item)] = user[field]
            self.save_user(user)
            return user

    def apply_gm_command(self, uid: int, cmd_str: str) -> tuple[bool, str]:
        """串行执行 GM 指令，发放与保存失败不会被报告为成功。"""
        with self._lock:
            return self._apply_gm_command(uid, cmd_str)

    def _apply_gm_command(self, uid: int, cmd_str: str) -> tuple[bool, str]:
        """解析聊天及网页共用指令，只接受完整且有效的参数。"""
        cmd_str = cmd_str.strip()
        if cmd_str.startswith('$') or cmd_str.startswith('/'):
            cmd_str = cmd_str[1:].strip()
        parts = cmd_str.split()
        if not parts:
            return False, 'GM 指令为空'

        cmd_type = parts[0].lower()
        args = parts[1:]

        user = self.get_user_by_uid(uid)
        if not user:
            return False, f'未找到用户 {uid}'

        if cmd_type == 'unlock':
            if args != ['character']:
                return False, '用法：/unlock character'
            from .account_unlocks import unlock_characters
            unlock_characters(user)
            self.save_user(user)
            return True, f"已解锁 {len(user['heroes'])} 名满配角色、全部皮肤与场景（含额外视角），配满级刻印、满阶专属钥从"

        if cmd_type == 'give':
            if len(args) != 2 or not all(arg.isdigit() for arg in args):
                return False, '用法：/give [物品ID] [数量]'
            try:
                from .item_catalog import give_items, item_catalog
                item, amount = map(int, args)
                give_items(user, [{'id': item, 'num': amount}])
                self.save_user(user)
                return True, f"已发放 {item_catalog()[item]['name']}（{item}）×{amount}"
            except (ValueError, KeyError) as error:
                return False, str(error)

        if cmd_type in ('flower', 'flowers'):
            if len(args) != 1 or not args[0].isdigit() or int(args[0]) > 2_000_000_000:
                return False, '用法：/flower [0 至 2000000000 的整数]'
            self.modify_currency(uid, flower=int(args[0]))
            return True, f'移转之花合计已设为 {args[0]}'

        if cmd_type not in ('gold', 'money', 'diamond', 'diamonds', 'level', 'lvl', 'stamina', 'energy', 'help', '?'):
            return False, f'未知 GM 指令：{cmd_type}'

        if cmd_type not in ('help', '?') and (len(args) != 1 or not args[0].isdigit() or int(args[0]) > 2_000_000_000):
            return False, '设置指令需要一个 0 至 2000000000 的整数参数'

        if cmd_type in ('gold', 'money'):
            if not args or not args[0].lstrip('-').isdigit():
                return False, '用法：$gold <整数>'
            amt = int(args[0])
            self.modify_currency(uid, gold=amt)
            return True, f'金币已设为 {max(0, amt)}'

        elif cmd_type in ('diamond', 'diamonds'):
            if not args or not args[0].lstrip('-').isdigit():
                return False, '用法：$diamond <整数>'
            amt = int(args[0])
            self.modify_currency(uid, diamond=amt)
            return True, f'移转之辉已设为 {max(0, amt)}'

        elif cmd_type in ('level', 'lvl'):
            if not args or not args[0].isdigit():
                return False, '用法：$level <1–100 的整数>'
            lvl = int(args[0])
            self.modify_currency(uid, level=lvl)
            return True, f'玩家等级已设为 {max(1, min(100, lvl))}'

        elif cmd_type in ('stamina', 'energy'):
            if not args or not args[0].isdigit():
                return False, '用法：$stamina <非负整数>'
            sta = int(args[0])
            self.modify_currency(uid, stamina=sta)
            return True, f'体力已设为 {sta}'

        elif cmd_type in ('help', '?'):
            return True, '可用 GM 指令：/unlock character、/give [物品ID] [数量]、/gold [数量]、/diamond [数量]、/flower [数量]、/level [1–100]、/stamina [数量]、/help；也支持 $ 前缀'

        return False, f'未知 GM 指令：{cmd_type}'

    def update_custom_stickers(self, uid: int, stickers: List[int]):
        """只更新已存在账号的自定义表情, 保留解锁清单并向调用方报告写入失败."""
        with self._lock:
            user_file = USERS_DIR / f"{uid}.json"
            user_data = self._load_json(user_file, None)
            if not user_data:
                raise OSError('自定义表情存档不可用')
            user_data["custom_stickers"] = stickers
            self._save_json(user_file, user_data)

    def _load_chat(self, path: Path) -> list[dict]:
        """只有缺失文件视为空历史，读取或解析失败时保留原文件。"""
        try:
            history = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        if not isinstance(history, list) or any(not isinstance(row, dict) for row in history):
            raise ValueError('聊天记录无效')
        return history

    def add_world_chat_message(self, uid: int, nick: str, icon: int, icon_frame: int,
                               msg_type: int, content: str, room_id: int = 1) -> Dict[str, Any]:
        """验证历史后分配消息编号，保留最近五百条世界消息。"""
        with self._lock:
            history = self._load_chat(CHAT_FILE)
            meta = self._load_json(META_FILE, {"next_msg_id": 1})
            msg_id = meta.get("next_msg_id", 1)
            meta["next_msg_id"] = msg_id + 1
            self._save_meta(meta)

            chat_item = {
                "msg_id": msg_id,
                "uid": uid,
                "nick": nick,
                "icon": icon,
                "icon_frame": icon_frame,
                "type": msg_type,
                "content": content,
                "timestamp": int(time.time()),
                "room_id": room_id,
                "ip_location": "本地",
                "chat_bubble": (self.get_user_by_uid(uid) or {}).get('profile', {}).get('chat_bubble', 9001)
            }

            history.append(chat_item)
            if len(history) > 500:
                history = history[-500:]
            self._save_json(CHAT_FILE, history)
            return chat_item

    def get_recent_world_chat(self, room_id: Optional[int] = 1, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            history = self._load_json(CHAT_FILE, [])
            if room_id is not None:
                history = [m for m in history if m.get('room_id') == room_id]
            return history[-limit:]

    def recall_chat(self, uid: int, request: dict) -> bool:
        """只删除本人在指定房间或私聊中发送的那条消息，同时撤销待投递状态。"""
        channel = request['channel_type']
        if uid <= 0 or request['sender_uid'] != uid or request['msg_id'] <= 0 or request['channel_id'] <= 0:
            return False
        if channel == 1 and request['channel_id'] == 1:
            path, target = CHAT_FILE, 'room_id'
        elif channel == 2:
            path, target = FRIEND_CHAT_FILE, 'receive_uid'
        else:
            return False
        with self._lock:
            history = self._load_chat(path)
            for index, row in enumerate(history):
                if (row.get('uid') == uid and row.get('msg_id') == request['msg_id']
                        and row.get(target) == request['channel_id']):
                    del history[index]
                    self._save_json(path, history)
                    return True
        return False

    def add_friend_chat_message(self, sender_uid: int, receiver_uid: int, nick: str,
                               icon: int, icon_frame: int, msg_type: int, content: str,
                               friendship: int = 0) -> Dict[str, Any]:
        """待确认消息绑定本次好友关系，删除再添加后不重放旧私聊。"""
        with self._lock:
            history = self._load_chat(FRIEND_CHAT_FILE)
            meta = self._load_json(META_FILE, {"next_msg_id": 1})
            msg_id = meta.get("next_msg_id", 1)
            meta["next_msg_id"] = msg_id + 1
            self._save_meta(meta)

            chat_item = {
                "msg_id": msg_id,
                "uid": sender_uid,
                "receive_uid": receiver_uid,
                "pending_since": friendship,
                "nick": nick,
                "icon": icon,
                "icon_frame": icon_frame,
                "type": msg_type,
                "content": content,
                "timestamp": int(time.time()),
                "ip_location": "本地",
                "chat_bubble": (self.get_user_by_uid(sender_uid) or {}).get('profile', {}).get('chat_bubble', 9001)
            }

            history.append(chat_item)
            if len(history) > 200:
                history = history[-200:]
            self._save_json(FRIEND_CHAT_FILE, history)
            return chat_item

    def get_recent_friend_chat(self, uid1: int, uid2: int, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            history = self._load_json(FRIEND_CHAT_FILE, [])
            filtered = [
                m for m in history
                if (m.get("uid") == uid1 and m.get("receive_uid") == uid2) or
                   (m.get("uid") == uid2 and m.get("receive_uid") == uid1)
            ]
            return filtered[-limit:]


def get_user_manager() -> UserManager:
    return UserManager()
