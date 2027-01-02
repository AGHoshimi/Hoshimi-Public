"""菜单, 聊天与多维选人 Lua 适配, 保留原模块并覆盖指定回调."""

import hashlib

from .proto_bridge import get_bridge
from .gameplay_protocol import lua_value
from .polyhedron_roster import extra_hero_lua_source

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

CHAT_SOURCE = r'''
local originalInitUI = module.InitUI
local originalOnEnter = module.OnEnter
local originalPublicTab = module.UpdatePublicMainTab
local originalRefreshToggle = module.RefreshToggle

-- 聊天页只显示世界入口, 同时隐藏已有的活动子频道.
local function hideOtherTabs(self)
    for _, name in ipairs({
        'guildTabBtn_', 'recruitTabBtn_', 'cooperTabBtn_',
        'friendsTabBtn_', 'addFriendChatBtn_'
    }) do
        local button = self[name]
        if button then SetActive(button.gameObject, false) end
    end
    for _, item in pairs(self.activityTabItemList_ or {}) do item:Show(false) end
    if self.activityTabGo_ then SetActive(self.activityTabGo_, false) end
    SetActive(self.worldTabBtn_.gameObject, true)
end

-- 旧页面参数和其他入口统一回到世界, 避免隐藏后仍停留在其他频道.
local function selectWorld(self)
    self.params_.chatToggleID = ChatConst.CHAT_CHANNEL_WORLD
    self.params_.friendID = nil
    self.params_.soloHeartChange = nil
end

-- 完成原界面初始化后收起其他频道按钮.
function module:InitUI()
    originalInitUI(self)
    hideOtherTabs(self)
end

-- 进入或返回聊天页时沿用原生命周期, 并恢复世界频道.
function module:OnEnter()
    selectWorld(self)
    originalOnEnter(self)
    hideOtherTabs(self)
end

-- 复用原世界频道初始化和入房请求.
function module:UpdatePublicMainTab()
    selectWorld(self)
    originalPublicTab(self)
    hideOtherTabs(self)
end

-- 活动刷新不再创建或显示额外聊天频道.
function module:InitActivitySubTab()
    hideOtherTabs(self)
end

-- 所有频道切换请求均使用世界频道的原有收发逻辑.
function module:RefreshToggle()
    originalRefreshToggle(self, ChatConst.CHAT_CHANNEL_WORLD)
    hideOtherTabs(self)
end

-- 兼容仍指向旧私聊页签的调用.
function module:UpdateFriendsMainTab()
    self:UpdatePublicMainTab()
end
'''

POLYHEDRON_SOURCE = r'''
-- 所有多维角色均可作为队长, 名单按当前客户端配置生成.
function module:GetHeroIDList()
    local ids = {}
    for _, id in ipairs(PolyhedronHeroCfg.all) do ids[#ids+1] = id end
    return ids
end
'''

SCRIPT_PATCHES = {
    'ChatMainView.lua': ('8f56b666e64d0df1b210bff4e8a1706ae3f04451ce24bc091eced2eda301ce60', CHAT_SOURCE),
    'MenuPopView.lua': ('e85b3a23fb18cd66ec93ed4ed7aedee26f73658e578b04a7202a055a7d6700b6', MENU_SOURCE),
    'PolyhedronData.lua': ('1104af0bf8cac3a76eacac2bd3e69bd3eff2969ab17a5f6ea8878df569b8e04b', POLYHEDRON_SOURCE),
    'PolyhedronHeroCfg.lua': ('6b2dfd49631409c8e4af461a1cc03355ba9efb36895a6d291a3ecd0ff14d6131', extra_hero_lua_source()),
    'SettingAction.lua': ('b0df563add85f6b3ac44837ccafdeba208981d73ffab33149c8b4c4a50738f7d', SETTING_SOURCE),
}


def patch_menu_script(name, data):
    """把原文或已知旧包装迁移到 v2, 保留原模块参数且避免重复包装."""
    expected, source = SCRIPT_PATCHES[name]
    if hashlib.sha256(data).hexdigest() != expected:
        data = unwrap_script(name, data, expected, source)
    return compile_wrapper(data, source, 2)


def compile_wrapper(data, source, version):
    """只编译已验证原文与固定模板, 保留 v1 用于显式升级和回退识别."""
    loader = "assert(loadstring(('" + data.hex() + "'):gsub('..',function(v)return string.char(tonumber(v,16))end)))"
    prefix = 'local chunk=' + loader + ';setfenv(chunk,getfenv(1));local module=chunk(...)' if version == 2 else 'local module=' + loader + '()'
    wrapper = prefix + '\n' + source + '\nreturn module'
    return get_bridge().run_lua_expr('string.dump(assert(loadstring(' + lua_value(wrapper) + ')),true)')


def unwrap_script(name, data, expected, source):
    """核对原文与已知包装, 兼容旧多维加载方式且不执行输入脚本."""
    sources = (source,)
    if name == 'PolyhedronHeroCfg.lua':
        sources += (source.replace("local standards = HeroStandardSystemCfg or require('game/config/HeroStandardSystemCfg')",
                                   "local standards = require('HeroStandardSystemCfg')", 1),)
    marker = b'1b4c4a'
    offset = 0
    while (position := data.find(marker, offset)) >= 0:
        offset = position + len(marker)
        for width in range(1, min(5, position) + 1):
            length = 0
            for index in range(width):
                byte = data[position - width + index]
                length |= (byte & 127) << (index * 7)
                if byte < 128:
                    if index != width - 1:
                        length = 0
                    break
            else:
                continue
            length -= 5
            if length < len(marker) or length > len(data) - position:
                continue
            try:
                original = bytes.fromhex(data[position:position + length].decode('ascii'))
            except (ValueError, UnicodeDecodeError):
                continue
            if hashlib.sha256(original).hexdigest() != expected:
                continue
            if any(compile_wrapper(original, adapter, version) == data
                   for adapter in sources for version in (1, 2)):
                return original
    raise ValueError(f'{name} 构建不匹配')


def menu_hotfix(manifest_raw, assets):
    """保留原调用入口, 下发完整的持久发行快照."""
    from .hotfix_channel import current_hotfix
    return current_hotfix(manifest_raw, assets)
