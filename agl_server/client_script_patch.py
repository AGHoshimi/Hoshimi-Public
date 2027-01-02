"""普通 Lua 补丁的稳定注册、依赖选择和只读原包构建."""

from dataclasses import asdict, dataclass
import hashlib
import json
import re

from .client_menu_patch import SCRIPT_PATCHES, patch_menu_script, unwrap_script
from .client_battle_patch import patch_bytecode
from .client_skin_patch import patch_skin_bytecode


ENTRY_SOURCE = r'''
local stages = {
    'OnLoadAndUnloadAssert', 'OnPlayExitAnimationAndCommonAnimation',
    'OnPlayExitAnimation', 'OnExitOldRoutes', 'OnUpdateCoincideRoutes',
    'OnEnterNewRoutes', 'OnPlayEnterAnimation'
}
local sequence = 0
local function clock()
    return UnityEngine.Time.realtimeSinceStartup
end
local function record(self, phase)
    local trace = rawget(self, '_hoshimiEntryTrace')
    if trace and #trace.rows < 32 then
        trace.rows[#trace.rows+1] = {phase, clock() - trace.start}
    end
end
local function begin(self, kind)
    sequence = sequence + 1
    rawset(self, '_hoshimiEntryTrace', {start=clock(), kind=kind, rows={}, sequence=sequence})
end
local function pack(...)
    return {n=select('#', ...), ...}
end
local function finish(self)
    local trace = rawget(self, '_hoshimiEntryTrace')
    if not trace then return end
    rawset(self, '_hoshimiEntryTrace', nil)
    if trace.sequence > 64 then return end
    local parts = {'[HoshimiEntry]', 'kind='..trace.kind,
        'total_ms='..string.format('%.3f', (clock()-trace.start)*1000)}
    for _, row in ipairs(trace.rows) do
        parts[#parts+1] = row[1]..'='..string.format('%.3f', row[2]*1000)
    end
    print(table.concat(parts, ' '))
end
for _, name in ipairs({'Open', 'Back'}) do
    local original = module[name]
    assert(type(original)=='function', 'entry route method unavailable')
    module[name] = function(self, ...)
        begin(self, name)
        return original(self, ...)
    end
end
for _, name in ipairs(stages) do
    local original = module[name]
    assert(type(original)=='function', 'entry phase method unavailable')
    module[name] = function(self, ...)
        record(self, name)
        return original(self, ...)
    end
end
for _, name in ipairs({'OnOpenOver', 'OnBackOver'}) do
    local original = module[name]
    assert(type(original)=='function', 'entry completion method unavailable')
    module[name] = function(self, ...)
        record(self, name)
        local result = pack(original(self, ...))
        finish(self)
        return unpack(result, 1, result.n)
    end
end
'''


@dataclass(frozen=True)
class PatchDefinition:
    """补丁元数据不含外部代码或可变路径."""
    id: str
    version: str
    target: str
    accepted_inputs: tuple
    required: bool = False
    dependencies: tuple = ()
    conflicts: tuple = ()
    atomic_group: str = ''
    platforms: tuple = ('pc', 'android')
    client_build: str = 'per-target-verified-input'
    lua_abi: str = 'luajit-v2-matched-tolua'
    apply_phase: str = 'module-load'
    restart_required: bool = True
    server_capabilities: tuple = ('local-gameplay-v1',)
    client_capabilities: tuple = ('luajit-v2',)
    recipe_version: str = '2'
    migration_version: str = '1'
    validation: str = 'verified-input, deterministic-output, byte-idempotence'


REGISTRY = tuple(sorted((
    PatchDefinition('battle.callback-guard', '1', 'BattleCallLua.lua', ('luajit-goToResult-original-v1', 'luajit-goToResult-guard-v1'), True),
    PatchDefinition('router.restore-context', '1', 'VueRouter.lua', ('868e2c5f1d606959c135f73222c59720301e57b62b3d9711292c168a578663f9', 'entry-trace-wrapper-v1'), True),
    PatchDefinition('skin.dlc-preview', '1', 'NewHeroSkinView.lua', ('6f0c4cea44b0549db45cb01c8667e4feb7135160dc9aa9fe676e820552745941', '66e1b201d8628947c62e0afe4aae66ee6d0d2e6d5045e9407588ddbf69df6a1e')),
    PatchDefinition('polyhedron.extra-heroes', '2', 'PolyhedronHeroCfg.lua',
                    (SCRIPT_PATCHES['PolyhedronHeroCfg.lua'][0], 'wrapper-v2'), True),
    PatchDefinition('polyhedron.all-leaders', '1', 'PolyhedronData.lua',
                    (SCRIPT_PATCHES['PolyhedronData.lua'][0], 'wrapper-v2'), dependencies=('polyhedron.extra-heroes',)),
    *(PatchDefinition(id_, '2', target, (SCRIPT_PATCHES[target][0], 'wrapper-v1', 'wrapper-v2')) for id_, target in (
        ('menu.local-entries', 'MenuPopView.lua'), ('settings.local-redeem', 'SettingAction.lua'), ('chat.world-only', 'ChatMainView.lua'))),
), key=lambda patch: patch.id))


def registry_rows(registry=REGISTRY):
    """生成可审阅并参与缓存身份的固定元数据."""
    return [dict(asdict(row), atomic_group=row.atomic_group or row.id) for row in registry]


def resolve_patches(platform, excluded, registry=REGISTRY):
    """稳定解析依赖和原子组, 在解包前拒绝循环、冲突或未声明的目标覆盖."""
    if platform not in ('pc', 'android'):
        raise ValueError('不支持的客户端平台')
    rows = {row.id: row for row in registry}
    if len(rows) != len(registry) or any(id_ not in rows for id_ in excluded):
        raise ValueError('补丁 ID 重复或开关引用未知补丁')
    skipped = {row.id: 'platform' for row in registry if platform not in row.platforms}
    skipped.update(excluded)
    for row in registry:
        if row.lua_abi != 'luajit-v2-matched-tolua' or row.client_build != 'per-target-verified-input':
            raise ValueError('补丁客户端约束不受支持')
        if set(row.server_capabilities) - {'local-gameplay-v1'} or set(row.client_capabilities) - {'luajit-v2'}:
            raise ValueError('补丁前置能力不满足')
        if any(id_ not in rows for id_ in row.dependencies + row.conflicts):
            raise ValueError('补丁引用未知依赖或冲突')
    changed = True
    while changed:
        changed = False
        for id_, row in sorted(rows.items()):
            if id_ in skipped:
                continue
            reasons = ['dependency: ' + dep for dep in row.dependencies if dep in skipped]
            reasons += ['atomic_group: ' + other for other in sorted(skipped)
                        if row.atomic_group and row.atomic_group == rows[other].atomic_group]
            if reasons:
                skipped[id_] = reasons[0]
                changed = True
    decisions = [{'id': id_, 'state': 'skipped' if id_ in skipped else 'selected', **({'reason': skipped[id_]} if id_ in skipped else {})}
                 for id_ in sorted(rows)]
    if any(row.required and row.id in skipped and platform in row.platforms for row in registry):
        raise ValueError('必需补丁不可用')
    result, visiting, visited, targets = [], set(), set(), set()

    def visit(id_):
        """拓扑排序与目标唯一性校验共享同一状态."""
        if id_ in skipped or id_ in visited:
            return
        if id_ in visiting:
            raise ValueError('补丁依赖循环')
        row = rows[id_]
        if any(conflict not in skipped for conflict in row.conflicts):
            raise ValueError('补丁冲突')
        visiting.add(id_)
        for dependency in sorted(row.dependencies):
            visit(dependency)
        if row.target in targets:
            raise ValueError('目标脚本缺少显式组合适配器')
        targets.add(row.target)
        visiting.remove(id_)
        visited.add(id_)
        result.append(row)

    for id_ in sorted(rows):
        visit(id_)
    return result, decisions


def patch_entry_script(data):
    """仅移除精确识别的旧路由包装, 保留相对导入上下文."""
    expected = '868e2c5f1d606959c135f73222c59720301e57b62b3d9711292c168a578663f9'
    if hashlib.sha256(data).hexdigest() == expected:
        return data
    return unwrap_script('VueRouter.lua', data, expected, ENTRY_SOURCE)


def restore_optional(row, data):
    """停用时从已知历史包装恢复原文, 未知内容拒绝猜测."""
    if row.target in SCRIPT_PATCHES:
        expected, source = SCRIPT_PATCHES[row.target]
        return data if hashlib.sha256(data).hexdigest() == expected else unwrap_script(row.target, data, expected, source)
    if row.id == 'skin.dlc-preview':
        original, fixed = row.accepted_inputs
        digest = hashlib.sha256(data).hexdigest()
        if digest == original:
            return data
        if digest != fixed:
            raise ValueError('NewHeroSkinView 构建不匹配')
        restored = bytearray(data)
        restored[28264:28266] = b'\xa6\x02'
        offset = 28459
        if restored[offset:offset + 11] != b'\x0fdlcItemID_':
            raise ValueError('NewHeroSkinView 已知字段位置不匹配')
        restored[offset:offset + 11] = b'\x11dlcItemID_ss'
        if hashlib.sha256(restored).hexdigest() != original:
            raise ValueError('NewHeroSkinView 还原自检失败')
        return bytes(restored)
    return data


def apply_script(row, data):
    """按注册身份分发已审阅的处理, 不提供通用脚本执行器."""
    if row.target in SCRIPT_PATCHES:
        return patch_menu_script(row.target, data)
    if row.id == 'battle.callback-guard':
        try:
            return patch_bytecode(data)[0]
        except (IndexError, StopIteration, OverflowError) as error:
            raise ValueError('BattleCallLua 字节码结构无效') from error
    if row.id == 'skin.dlc-preview':
        return patch_skin_bytecode(data)
    if row.id == 'router.restore-context':
        return patch_entry_script(data)
    raise ValueError('补丁处理未登记')


def manifest_entry(manifest_raw):
    """核对脚本条目唯一性和散列格式."""
    manifest = json.loads(manifest_raw)
    rows = [row.split('|') for row in manifest['assetHashList'] if row.startswith('scripts64|')]
    if len(rows) != 1 or len(rows[0]) != 3 or not re.fullmatch(r'[0-9a-f]{32}', rows[0][1]) or int(rows[0][2]) <= 0:
        raise ValueError('scripts64 清单无效')
    return manifest, rows[0][1], int(rows[0][2])


def build_script_bundle(manifest_raw, assets, platform, disabled):
    """只读原包并批量改写唯一目标, 可选失败在保存前排除依赖闭包."""
    import UnityPy
    excluded = {id_: 'disabled' for id_ in disabled}
    resolve_patches(platform, excluded)
    manifest, digest, size = manifest_entry(manifest_raw)
    path = assets / digest[0] / digest[1] / (digest + '.ys')
    if not path.is_file():
        path = assets / (digest + '.ys')
    raw = path.read_bytes()
    if len(raw) != size or hashlib.md5(raw).hexdigest() != digest:
        raise ValueError('scripts64 与源清单不一致')
    prefix = raw.find(b'UnityFS\0')
    if prefix < 0:
        raise ValueError('scripts64 格式无效')
    env = UnityPy.load(raw[prefix:])
    targets = {row.target for row in REGISTRY}
    found = {}
    for obj in env.objects:
        if obj.type.name != 'TextAsset':
            continue
        asset = obj.read()
        if asset.m_Name not in targets:
            continue
        if asset.m_Name in found:
            raise ValueError('热更目标重复')
        found[asset.m_Name] = (obj, asset, asset.m_Script.encode('utf-8', errors='surrogateescape'))
    for _ in range(len(REGISTRY) + 1):
        selected, decisions = resolve_patches(platform, excluded)
        outputs = {}
        for row in selected:
            try:
                if row.target not in found:
                    raise ValueError('缺少目标脚本')
                output = apply_script(row, found[row.target][2])
                if apply_script(row, output) != output:
                    raise ValueError('补丁重复应用不幂等')
                from .proto_bridge import get_bridge
                get_bridge().run_lua_expr("(function() assert(loadstring(('" + output.hex()
                                          + "'):gsub('..',function(v)return string.char(tonumber(v,16))end)));return 'ok' end)()")
                outputs[row.target] = output
            except (ValueError, KeyError, RuntimeError, IndexError, OverflowError) as error:
                if row.required:
                    raise ValueError(f'必需补丁 {row.id} 失败: {error}') from error
                excluded[row.id] = str(error)
                break
        else:
            for row in REGISTRY:
                if row.target in outputs or row.required or row.target not in found:
                    continue
                try:
                    outputs[row.target] = restore_optional(row, found[row.target][2])
                except ValueError:
                    if row.id in disabled:
                        raise
            for name, output in outputs.items():
                obj, asset, _ = found[name]
                asset.m_Script = output.decode('utf-8', errors='surrogateescape')
                asset.save()
                obj.assets_file.mark_changed()
            bundle = raw[:prefix] + next(iter(env.files.values())).save(packer='original')
            patch_digest = hashlib.md5(bundle).hexdigest()
            manifest['assetHashList'] = [f'scripts64|{patch_digest}|{len(bundle)}' if item.startswith('scripts64|') else item
                                       for item in manifest['assetHashList']]
            encoded = json.dumps(manifest, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            return encoded, bundle, registry_rows(selected), decisions
    raise ValueError('补丁失败排除未收敛')
