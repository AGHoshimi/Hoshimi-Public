"""主界面选项菜单的运营开关和公开网页地址."""


# 与客户端 MenuPopConst.MenuToOperation 对齐, 不混入昵称审核和分享开关.
MENU_OPERATION_IDS = (1,)

# 使用已核对的官方公开页面, 地址中不携带本地账号凭据.
MENU_OPERATION_URLS = ()


def operation_open_data() -> dict:
    """登录时开放兑换码, 每次返回独立的协议列表."""
    return {'id_list': list(MENU_OPERATION_IDS)}


def operation_sdk_config() -> list:
    """为区服列表和网关提供一致的 SDK 字符串配置."""
    return [
        {'key': 'STOP_HOT_FIX', 'value': '1'},
        *({'key': key, 'value': url} for key, url in MENU_OPERATION_URLS),
    ]
