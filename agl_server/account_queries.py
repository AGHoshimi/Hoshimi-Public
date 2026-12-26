"""旧版只读查询复用登录数据, 由调用方按索引发送确认和前置推送."""

from copy import deepcopy
import time

from .battle_progress import story_progress
from .battle_rewards import equipment_data
from .chapter_rewards import chapter_reward_data
from .currency_data import build_currency_balances
from .hero_oath import oath_pushes
from .hotfix import build_update_response
from .shop_transactions import shop_stock

QUERY_COMMANDS = {10400, 10700, 13010, 14518, 20010, 20018, 22010, 22012, 22014, 24010}


def account_query(user: dict, command: int, request: dict) -> tuple[dict | None, list]:
    """查询实际版本, 服务器时钟及账号快照. 没有独立确认的请求只重发已有页面."""
    if command == 10400:
        versions = build_update_response()['data']
        patch = next(row for row in versions if row['type'] == 'noInstall')
        return dict(cdn_url=patch['downloadUrl'], res_version=int(patch['version']),
                    client_version=int(patch['matchedAppVersion'])), []
    if command == 10700:
        return dict(timestamp=int(time.time()), timestamp_sign=''), []
    if not user:
        return (None if command in (14518, 24010) else dict(result=1)), []
    if command == 14518:
        return None, oath_pushes(deepcopy(user))
    if command == 24010:
        return None, [(24009, story_progress(user)), (24017, chapter_reward_data(user))]
    if command == 13010:
        return dict(result=0), [(13009, equipment_data(deepcopy(user)))]
    if command in (20010, 20018):
        stock = shop_stock(deepcopy(user))
        if command == 20010:
            return dict(result=0), [(20009, stock)]
        for shop in stock['shop_item_list']:
            if shop['shop_id'] == request['shop_id']:
                return dict(result=0), [(20005, dict(changed_shop_info=shop))]
        return dict(result=2600), []
    if command == 22010:
        return dict(result=0), [(22009, dict(fatigue=build_currency_balances(user)[4]))]
    if command == 22012:
        return dict(result=10, timestamp=request['timestamp']), []
    if command == 22014:
        # 旧接口没有购买凭据, 不能按请求里的任意值增加体力.
        return dict(result=10), []
    raise ValueError('未知账号查询')
