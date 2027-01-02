"""本机 Lua 发行快照、失败隔离及受约束回退, 不负责资源获取或补齐."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

from config import BASE_DIR, CLIENT_PLATFORM, STREAMING_ASSETS_DIR, TOLUA_PATH
from .client_script_patch import ENTRY_SOURCE, build_script_bundle, manifest_entry, registry_rows, resolve_patches
from .client_menu_patch import SCRIPT_PATCHES

MANIFEST_NAME = re.compile(r'^assethash_([0-9]+)_([0-9]+)(?:_([0-9a-f]{32}))?\.bytes$')
_lock = threading.RLock()
_admitted = None
_record = {}
_release = None
_transfers = {}
_checked_release = None
_checked_stamps = None


def store_root():
    """平台分别保存, 路径以配置根目录为准而非进程当前目录."""
    return Path(BASE_DIR) / 'hotfix' / CLIENT_PLATFORM


def encode(value):
    """固定 JSON 排序作为本机发行身份."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def sha256(raw):
    """计算本机完整性散列."""
    return hashlib.sha256(raw).hexdigest()


def atomic_write(path, raw):
    """同目录写完并同步后替换, 中断不改变原文件正文."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.hoshimi-write-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def artifact(raw):
    """记录客户端 MD5、SHA-256 和精确长度."""
    return {'md5': hashlib.md5(raw).hexdigest(), 'sha256': sha256(raw), 'size': len(raw)}


def read_artifact(root, identity):
    """读取时复核正文, 损坏对象不下发."""
    if (not isinstance(identity, dict) or set(identity) != {'md5', 'sha256', 'size'}
            or not isinstance(identity['md5'], str) or not re.fullmatch('[0-9a-f]{32}', identity['md5'])
            or not isinstance(identity['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', identity['sha256'])
            or type(identity['size']) is not int or identity['size'] <= 0):
        raise ValueError('产物身份无效')
    raw = (root / 'objects' / identity['md5']).read_bytes()
    if artifact(raw) != identity:
        raise ValueError('产物完整性校验失败')
    return raw


def save_artifact(root, raw):
    """正常对象不可原地改写, 损坏副本先隔离."""
    identity = artifact(raw)
    path = root / 'objects' / identity['md5']
    if path.exists():
        if artifact(path.read_bytes()) == identity:
            return identity
        quarantine = root / 'quarantine'
        quarantine.mkdir(parents=True, exist_ok=True)
        os.replace(path, quarantine / (identity['md5'] + '-' + str(time.time_ns())))
    atomic_write(path, raw)
    read_artifact(root, identity)
    return identity


def release_ids(root):
    """保留已下发历史, 未确认下载寿命前不自动删除引用资源."""
    return sorted(path.stem for path in (root / 'releases').glob('*.json'))


def read_release(root, id_):
    """仅接受完整发行 ID, 核对清单和脚本包的绑定关系."""
    if not isinstance(id_, str) or not re.fullmatch('[0-9a-f]{64}', id_):
        raise ValueError('发行 ID 无效')
    release = json.loads((root / 'releases' / (id_ + '.json')).read_bytes())
    if (not isinstance(release, dict) or not isinstance(release.get('identity'), dict)
            or not isinstance(release.get('patches'), list)
            or any(not isinstance(row, dict) or not isinstance(row.get('id'), str)
                   or not isinstance(row.get('version'), str) for row in release['patches'])):
        raise ValueError('发行记录格式无效')
    identity = dict(release, id='')
    if release['id'] != id_ or release['schema'] != 1 or sha256(encode(identity)) != id_:
        raise ValueError('发行记录身份无效')
    manifest = read_artifact(root, release['manifest'])
    read_artifact(root, release['bundle'])
    _, digest, size = manifest_entry(manifest)
    if digest != release['bundle']['md5'] or size != release['bundle']['size']:
        raise ValueError('清单与发行资源不一致')
    return release


def read_pointer(root):
    """指针缺失或损坏时由完整快照恢复, 不尝试修补半份 JSON."""
    try:
        value = json.loads((root / 'current.json').read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def activate(root, release, pinned=False):
    """写指针前验证完整发行, 当前与上一版放在同一原子记录."""
    read_release(root, release['id'])
    previous = read_pointer(root)
    pointer = {'current': release['id'], 'previous': previous.get('previous' if previous.get('current') == release['id'] else 'current', ''), 'pinned': pinned}
    atomic_write(root / 'current.json', encode(pointer))


def read_controls(root):
    """开关损坏或引用未知补丁时明确失败."""
    try:
        value = json.loads((root / 'controls.json').read_bytes())
    except FileNotFoundError:
        return {'disabled': []}
    if not isinstance(value, dict):
        raise ValueError('补丁开关格式无效')
    disabled = value.get('disabled', [])
    if not isinstance(disabled, list) or any(not isinstance(id_, str) for id_ in disabled) or len(set(disabled)) != len(disabled):
        raise ValueError('补丁开关格式无效')
    resolve_patches(CLIENT_PLATFORM, {id_: 'disabled' for id_ in disabled})
    return {'disabled': sorted(disabled)}


def build_identity(raw):
    """绑定真实源清单、平台及匹配的 tolua, 不依赖固定客户端版本."""
    manifest = json.loads(raw)
    return {'platform': CLIENT_PLATFORM, 'app': str(manifest['appVersion']), 'build': str(manifest['buildCode']),
            'source_sha256': sha256(raw), 'lua_abi': 'luajit-v2-matched-tolua',
            'compiler_sha256': sha256(Path(TOLUA_PATH).read_bytes()), 'server_capability': 'local-gameplay-v1'}


def compatible(release, identity, disabled):
    """回退核对相同基线、必需版本、依赖和完整原子组."""
    available = {row['id']: row['version'] for row in release['patches']}
    allowed, _ = resolve_patches(CLIENT_PLATFORM, {id_: 'disabled' for id_ in disabled})
    definitions = {row.id: row for row in allowed}
    return (release['identity'] == identity and len(available) == len(release['patches'])
            and all(id_ in definitions and definitions[id_].version == version for id_, version in available.items())
            and all(set(definitions[id_].dependencies) <= set(available) for id_ in available)
            and all(not definitions[id_].atomic_group or all(member.id in available for member in allowed
                    if member.atomic_group == definitions[id_].atomic_group) for id_ in available)
            and all(available.get(row.id) == row.version for row in allowed if row.required))


def current_hotfix(manifest_raw, assets):
    """构建完整快照, 可选项失败隔离, 必需项失败仅沿用兼容已验证快照."""
    global _admitted, _record, _release
    import UnityPy
    with _lock:
        root = store_root()
        _admitted = False
        try:
            identity = build_identity(manifest_raw)
            controls = read_controls(root)
        except (OSError, ValueError, KeyError, TypeError):
            _record = {'state': 'failed', 'category': 'input', 'reason': '无法核对资源清单、Lua 编译器或补丁开关'}
            raise
        key = sha256(encode({'identity': identity, 'registry': registry_rows(), 'controls': controls, 'packer': UnityPy.__version__,
                             'templates': SCRIPT_PATCHES, 'router_migration': ENTRY_SOURCE, 'channel_recipe': 2}))
        pointer = read_pointer(root)
        fallback = None
        for id_ in [pointer.get('current'), pointer.get('previous'), *release_ids(root)]:
            try:
                release = read_release(root, id_)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not compatible(release, identity, controls['disabled']):
                continue
            fallback = fallback or release
            if ((pointer.get('pinned') and id_ == pointer.get('current'))
                    or (not pointer.get('pinned') and release['build_key'] == key)):
                if id_ != pointer.get('current'):
                    activate(root, release)
                _release, _admitted = release, True
                _record = {'key': key, 'state': 'success', 'decisions': release['decisions']}
                return read_artifact(root, release['manifest']), release['bundle']['md5'], read_artifact(root, release['bundle'])
        if _record.get('key') != key:
            try:
                saved = json.loads((root / 'build.json').read_bytes())
            except (OSError, ValueError):
                saved = {}
            _record = saved if isinstance(saved, dict) and saved.get('key') == key else {'key': key, 'attempts': 0}
            if _record.get('state') == 'building':
                _record.update(state='failed', category='transient', reason='上次构建中断')
        now = datetime.now(timezone.utc)
        try:
            retry_after = datetime.fromisoformat(_record.get('retry_after', now.isoformat()))
            attempts = _record.get('attempts', 0)
            if retry_after.tzinfo is None or type(attempts) is not int or not 0 <= attempts <= 3:
                raise ValueError('构建重试记录无效')
        except (ValueError, TypeError):
            _record = {'key': key, 'attempts': 0}
            retry_after = now
        retry = (_record.get('state') != 'failed' or (_record.get('category') == 'transient'
                 and _record.get('attempts', 0) < 3 and now >= retry_after))
        if retry:
            _record.update(state='building', attempts=_record.get('attempts', 0) + 1)
            try:
                atomic_write(root / 'build.json', encode(_record))
                manifest, bundle, selected, decisions = build_script_bundle(manifest_raw, Path(assets), CLIENT_PLATFORM, controls['disabled'])
                release = {'schema': 1, 'id': '', 'build_key': key, 'identity': identity, 'patches': selected, 'decisions': decisions,
                           'bundle': save_artifact(root, bundle), 'manifest': save_artifact(root, manifest)}
                release['id'] = sha256(encode(release))
                destination = root / 'releases' / (release['id'] + '.json')
                if destination.exists() and destination.read_bytes() != encode(release):
                    raise ValueError('已有发行记录内容不一致')
                if not destination.exists():
                    atomic_write(destination, encode(release))
                activate(root, release)
                _record.update(state='success', category='', reason='', decisions=decisions)
                try:
                    atomic_write(root / 'build.json', encode(_record))
                except OSError:
                    pass
                _release, _admitted = release, True
                return manifest, release['bundle']['md5'], bundle
            except Exception as error:
                _record.update(state='failed', category='transient' if isinstance(error, OSError) else 'validation', reason=str(error),
                               retry_after=(now + timedelta(seconds=_record['attempts'] * 5)).isoformat())
                try:
                    atomic_write(root / 'build.json', encode(_record))
                except OSError:
                    pass
        if fallback:
            if pointer.get('current') != fallback['id']:
                activate(root, fallback, pointer.get('pinned', False))
            _release, _admitted = fallback, True
            return read_artifact(root, fallback['manifest']), fallback['bundle']['md5'], read_artifact(root, fallback['bundle'])
        _release = None
        raise ValueError('必需脚本补丁不可用, 请在本机 GM 检查热更新状态')


def require_hotfix():
    """持有旧脚本缓存的连接也必须通过当前服务端准入."""
    global _admitted, _checked_release, _checked_stamps
    with _lock:
        if _admitted is None:
            current_hotfix((STREAMING_ASSETS_DIR / 'AssetHash_Info.bytes').read_bytes(), STREAMING_ASSETS_DIR)
        if not _admitted:
            raise ValueError('必需脚本补丁不可用, 请在本机 GM 检查热更新状态')
        try:
            stamps = tuple((identity['md5'], (info := (store_root() / 'objects' / identity['md5']).stat()).st_size, info.st_mtime_ns)
                           for identity in (_release['manifest'], _release['bundle']))
            if _checked_release != _release['id'] or stamps != _checked_stamps:
                read_release(store_root(), _release['id'])
                _checked_release, _checked_stamps = _release['id'], stamps
        except (OSError, ValueError, KeyError, TypeError):
            _admitted = False
            raise ValueError('当前补丁资源完整性校验失败') from None


def published_manifest(filename, raw):
    """未知散列返回缺失, 无散列入口仅映射相同版本的当前发行."""
    match = MANIFEST_NAME.fullmatch(filename)
    if not match:
        raise FileNotFoundError('清单文件名无效')
    if match[3] is None:
        manifest = current_hotfix(raw, STREAMING_ASSETS_DIR)[0]
        value = json.loads(manifest)
        if str(value['appVersion']) == match[1] and str(value['buildCode']) == match[2]:
            return manifest
    else:
        root = store_root()
        for id_ in release_ids(root):
            try:
                release = read_release(root, id_)
                if (release['manifest']['md5'] == match[3] and release['identity']['app'] == match[1]
                        and release['identity']['build'] == match[2]):
                    return read_artifact(root, release['manifest'])
            except (OSError, ValueError, KeyError, TypeError):
                continue
    raise FileNotFoundError('热更新清单不存在')


def published_bundle(filename):
    """查找全部保留发行, 不用当前正文替代历史散列."""
    root = store_root()
    for id_ in release_ids(root):
        try:
            release = read_release(root, id_)
            if filename == release['bundle']['md5'] + '.ys':
                return read_artifact(root, release['bundle'])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def record_transfer(filename, method, status, sent):
    """只保存服务器写入事实, 不记录 URL 参数、会话凭据或客户端接收状态."""
    if not (MANIFEST_NAME.fullmatch(filename) or re.fullmatch(r'[0-9a-f]{32}\.ys', filename)):
        return
    with _lock:
        key = filename + '/' + method
        if key not in _transfers and len(_transfers) >= 64:
            del _transfers[min(_transfers, key=lambda id_: _transfers[id_]['last_at'])]
        row = _transfers.setdefault(key, {'filename': filename, 'method': method, 'requests': 0, 'sent_bytes': 0})
        row.update(status=status, requests=row['requests'] + 1, sent_bytes=row['sent_bytes'] + sent, last_at=datetime.now(timezone.utc).isoformat())
