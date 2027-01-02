"""已授权的菜单与兑换码 Lua 适配, 保留原模块并覆盖指定回调."""

import hashlib
import json
import re
from functools import lru_cache

from .proto_bridge import get_bridge
from .gameplay_protocol import lua_value

MENU_SOURCE = r'''
local originalRefresh = module.RefreshBtnOpen
local originalListeners = module.AddUIListeners
local originalLock = module.RefreshLock
-- 保留现有筛选结果, 追加用户选定入口并沿用原排序.
function module:RefreshBtnOpen()
    originalRefresh(self)
    local selected = {[12]=true, [17]=true, [20]=true, [21]=true}
    for _, row in ipairs(self.btnList_) do selected[row.id] = nil end
    for _, row in pairs(MenuPopConst.MenuBtnList) do
        if selected[row.id] then table.insert(self.btnList_, clone(row)) end
    end
    table.sort(self.btnList_, function(a, b)
        if (a.sort or 0) == (b.sort or 0) then return a.id < b.id end
        return (a.sort or 0) > (b.sort or 0)
    end)
end
-- 用户选定的好友入口使用现有好友页和服务端校验.
function module:RefreshLock()
    originalLock(self)
    for _, row in ipairs(self.btnList_) do
        if row.id == 21 then row.lock = false end
    end
end
-- 攻略直接使用公开地址, 联机邀请可在没有活动排期时查看.
function module:AddUIListeners()
    originalListeners(self)
    self.menuFunctionList_[20] = function()
        local url = 'https://bbs.ys4fun.com/home/23?subId=23'
        if GameToSDK.PLATFORM_ID == 1 then LuaForUtil.LinkThirdApp(url)
        else Application.OpenURL(url) end
    end
    self.menuFunctionList_[17] = function()
        JumpTools.OpenPageByJump('cooperationApply')
    end
    self.menuFunctionList_[21] = function()
        JumpTools.OpenPageByJump('/friendsUI', {friendPage=FriendsConst.FRIEND_TYPE.MY_FRIENDS})
    end
end
'''

SETTING_SOURCE = r'''
-- 复用已鉴权连接的文本请求, 专用前缀在服务端进入独立兑换分支.
function module.ExchangeCode(code)
    code = tostring(code or ''):match('^%s*(.-)%s*$')
    if not code:match('^[A-Za-z0-9_-]+$') or #code > 64 then
        OnExchangeCodeCallBack(false, '兑换码格式无效')
        return
    end
    local messages = {
        [1]='兑换码不存在', [2]='该账号已兑换', [3]='兑换码未生效, 已过期或已停用',
        [4]='兑换次数已用尽', [5]='邮箱已满或奖励暂时无法领取', [6]='保存失败, 请重试'
    }
    manager.net:SendWithLoadingNew(27014, {type=1, content='/redeem '..code}, 27015, function(reply)
        OnExchangeCodeCallBack(reply.result == 0, messages[reply.result] or '兑换失败, 请重试')
    end)
end
'''

SCRIPT_PATCHES = {
    'MenuPopView.lua': ('e85b3a23fb18cd66ec93ed4ed7aedee26f73658e578b04a7202a055a7d6700b6', MENU_SOURCE),
    'SettingAction.lua': ('b0df563add85f6b3ac44837ccafdeba208981d73ffab33149c8b4c4a50738f7d', SETTING_SOURCE),
}


def patch_menu_script(name, data):
    """校验已核对的模块, 将原字节码包装为保持返回值的兼容模块."""
    expected, source = SCRIPT_PATCHES[name]
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'{name} 构建不匹配')
    wrapper = (
        "local module=assert(loadstring(('" + data.hex()
        + "'):gsub('..',function(v)return string.char(tonumber(v,16))end)))()\n"
        + source + '\nreturn module'
    )
    return get_bridge().run_lua_expr('string.dump(assert(loadstring(' + lua_value(wrapper) + ')),true)')


@lru_cache(maxsize=2)
def menu_hotfix(manifest_raw, assets):
    """核对本机脚本包后在内存生成菜单热更和对应清单."""
    import UnityPy

    manifest = json.loads(manifest_raw)
    rows = [row.split('|') for row in manifest['assetHashList'] if row.startswith('scripts64|')]
    if len(rows) != 1 or len(rows[0]) != 3 or not re.fullmatch(r'[0-9a-f]{32}', rows[0][1]):
        raise ValueError('scripts64 清单无效')
    _, digest, size = rows[0]
    path = assets / digest[0] / digest[1] / (digest + '.ys')
    if not path.is_file():
        path = assets / (digest + '.ys')
    raw = path.read_bytes()
    if len(raw) != int(size) or hashlib.md5(raw).hexdigest() != digest:
        raise ValueError('scripts64 与本机清单不一致')
    prefix = raw.find(b'UnityFS\0')
    if prefix < 0:
        raise ValueError('scripts64 格式无效')
    env = UnityPy.load(raw[prefix:])
    found = set()
    for obj in env.objects:
        if obj.type.name != 'TextAsset':
            continue
        asset = obj.read()
        if asset.m_Name not in SCRIPT_PATCHES:
            continue
        if asset.m_Name in found:
            raise ValueError('菜单脚本重复')
        original = asset.m_Script.encode('utf-8', errors='surrogateescape')
        asset.m_Script = patch_menu_script(asset.m_Name, original).decode('utf-8', errors='surrogateescape')
        asset.save()
        obj.assets_file.mark_changed()
        found.add(asset.m_Name)
    if found != set(SCRIPT_PATCHES):
        raise ValueError('缺少菜单脚本')
    patched = raw[:prefix] + next(iter(env.files.values())).save(packer='original')
    patch_digest = hashlib.md5(patched).hexdigest()
    original_row = '|'.join(rows[0])
    manifest['assetHashList'] = [f'scripts64|{patch_digest}|{len(patched)}' if row == original_row else row
                               for row in manifest['assetHashList']]
    encoded = json.dumps(manifest, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return encoded, patch_digest, patched
