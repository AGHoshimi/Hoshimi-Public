"""三类多维复杂机遇的配置校验和确定性本地结算."""

from copy import deepcopy
from functools import lru_cache

from .gameplay_protocol import read_client_data


_TABLES = {
    'legacy': ('MatrixEventCfg', 'MatrixChanceCfg'),
    'activity': ('ActivityMatrixEventTemplateCfg', 'MatrixChanceCfg'),
    'strategy': ('StrategyMatrixEventTemplateCfg', 'StrategyMatrixChanceCfg'),
}


@lru_cache(maxsize=3)
def _catalog(source: str) -> dict:
    """只读取对应模式的事件, 标题, 选项和效果配置."""
    event_table, chance_table = _TABLES[source]
    rows = read_client_data(f'''(function()
        local events=require('{event_table}')
        local chances=require('{chance_table}')
        local effects=require('MatrixEffectCfg')
        local result={{events={{}},chances={{}},effects={{}},used={{}}}}
        for _,id in ipairs(events.all) do
            local event=events[id]
            result.events[tostring(id)]={{id=id,kind=event.event_type,
                template=event.template_id or 0,params=event.params or {{}}}}
        end
        for _,id in ipairs(chances.all) do
            local row=chances[id]
            local ids={{}}
            if type(row.toll)=='number' then
                if row.toll~=0 then ids[1]=row.toll end
            elseif type(row.toll)=='table' then
                for _,item in ipairs(row.toll) do
                    for _,effect in ipairs(type(item)=='table' and item[2] or {{}}) do
                        ids[#ids+1]=effect
                    end
                end
            end
            result.chances[tostring(id)]={{id=id,option=row.option or id,
                title=row.title_id,effects=ids}}
            for _,effect in ipairs(ids) do
                result.used[tostring(effect)]=effects[effect] or false
            end
        end
        return result
    end)()''')
    chances = {}
    options = {}
    for row in rows['chances'].values():
        entry = {
            'id': row['id'],
            'option': row['option'],
            'title': row['title'],
            'effects': list(row['effects']),
        }
        chances.setdefault(row['title'], []).append(entry)
        options[row['option']] = entry
    return {
        'events': {int(key): value for key, value in rows['events'].items()},
        'chances': chances,
        'options': options,
        'effects': {int(key): value for key, value in rows['used'].items()},
    }


def incident_titles(source: str, event_id: int) -> list[int]:
    """返回事件配置可用的机遇标题, 或策略模式的确定性标题."""
    if source not in _TABLES:
        raise ValueError('多维机遇模式无效')
    catalog = _catalog(source)
    event = catalog['events'].get(event_id)
    if not event or event['kind'] != 12:
        raise ValueError('多维机遇事件不存在')
    if source != 'strategy':
        return [title for title in event['params']
                if type(title) is int and title in catalog['chances']]
    template = event['template']
    titles = sorted(title for title in catalog['chances']
                    if title // 100000 == template)
    if not titles:
        raise ValueError('策略多维机遇缺少可选标题')
    # 策略事件配置没有 params. 本地规则接受同前缀标题, 新事件取最小标题.
    return titles


def incident_title(source: str, event_id: int) -> int:
    """选择事件的首个合法标题, 作为本地确定性入场规则."""
    titles = incident_titles(source, event_id)
    if not titles:
        raise ValueError('多维机遇事件没有可用标题')
    return titles[0]


def incident_options(source: str, event_id: int, title_id: int) -> dict[int, dict]:
    """校验标题归属后按配置顺序返回该标题下的全部选项."""
    if type(title_id) is not int or title_id not in incident_titles(source, event_id):
        raise ValueError('多维机遇标题无效')
    rows = _catalog(source)['chances'].get(title_id, [])
    if not rows:
        raise ValueError('多维机遇没有配置选项')
    return {row['option']: row for row in rows}


def _attribute_map(progress: dict) -> dict[int, int]:
    """读取本局属性并拒绝重复或越界旧档."""
    rows = progress.setdefault('attribute_list', [])
    values = {}
    for row in rows:
        if (not isinstance(row, dict) or type(row.get('id')) is not int
                or type(row.get('value')) is not int or row['id'] in values
                or not -(1 << 31) <= row['value'] < 1 << 31):
            raise ValueError('多维局内属性无效')
        values[row['id']] = row['value']
    return values


def _add_attribute(progress: dict, attr: int, delta: int) -> None:
    """按配置增减一项局内属性并保持属性列表稳定顺序."""
    if (type(attr) is not int or type(delta) is not int
            or not -(1 << 31) <= attr < 1 << 31
            or not -(1 << 31) <= delta < 1 << 31):
        raise ValueError('多维机遇属性效果无效')
    values = _attribute_map(progress)
    updated = values.get(attr, 0) + delta
    if not -(1 << 31) <= updated < 1 << 31:
        raise ValueError('多维机遇属性越界')
    rows = progress['attribute_list']
    row = next((item for item in rows if item['id'] == attr), None)
    if row:
        row['value'] = updated
    else:
        rows.append({'id': attr, 'value': updated})


def _change_coins(progress: dict, amount: int) -> None:
    """修改局内宝藏币, 负值扣到零为止."""
    rows = progress.setdefault('stackable_item_list', [])
    coins = [row for row in rows if row.get('stackable_item_type') == 1]
    if len(coins) > 1:
        raise ValueError('多维局内币重复')
    row = coins[0] if coins else {'stackable_item_type': 1, 'stackable_item_num': 0}
    current = row.get('stackable_item_num')
    if type(current) is not int or not 0 <= current < 1 << 32:
        raise ValueError('多维局内币无效')
    row['stackable_item_num'] = max(0, min((1 << 32) - 1, current + amount))
    if not coins:
        rows.append(row)


def _change_account_coin(user: dict | None, amount: int) -> None:
    """旧版机遇的扣款使用账号多维币余额, 负值同样扣到零为止."""
    if user is None:
        raise ValueError('旧版多维币结算缺少账号')
    from .currency_data import build_currency_balances

    balance = build_currency_balances(user).get(26, 0)
    user.setdefault('currencies', {})['26'] = max(0, min((1 << 32) - 1, balance + amount))


def _validate_effect(effect: dict) -> tuple[int, list]:
    """只接受配置和 Lua 能复算的效果, 其余明确拒绝."""
    action, params = effect.get('action'), effect.get('params')
    if type(action) is not int or not isinstance(params, list):
        raise ValueError('多维机遇效果配置无效')
    if action == 4 or action == 13:
        raise ValueError('多维机遇战斗增益或限时珍宝效果未证实')
    if action not in (1, 2, 5, 6, 7, 9, 11, 12):
        raise ValueError('多维机遇效果动作不支持')
    return action, params


def _apply_effect(progress: dict, user: dict | None, effect: dict) -> None:
    """按动作执行确定性扣费, 属性或持有限制变化."""
    action, params = _validate_effect(effect)
    if action in (1, 5):
        pairs = [params] if action == 1 else params
        if not pairs or any(not isinstance(pair, list) or len(pair) != 2 for pair in pairs):
            raise ValueError('多维机遇属性参数无效')
        for attr, delta in pairs:
            _add_attribute(progress, attr, delta)
    elif action == 2:
        if len(params) != 1 or type(params[0]) is not int:
            raise ValueError('多维机遇生命参数无效')
        for hero in progress.get('hero_list', []):
            maximum, current = hero.get('max_health_point', 0), hero.get('health_point', 0)
            if (type(maximum) is not int or maximum <= 0 or type(current) is not int
                    or not 0 <= current <= maximum):
                raise ValueError('多维机遇角色生命无效')
            hero['health_point'] = max(0, min(maximum, current + params[0]))
    elif action == 6:
        if len(params) != 1 or type(params[0]) is not int or not 0 <= params[0] <= 0xffffffff:
            raise ValueError('多维机遇刻印移除参数无效')
        remaining = params[0]
        for hero in progress.get('hero_list', []):
            owned = hero.setdefault('astrolabe_list', [])
            if not isinstance(owned, list):
                raise ValueError('多维机遇刻印列表无效')
            while remaining and owned:
                owned.pop()
                remaining -= 1
    elif action == 7:
        if (len(params) != 1 or not isinstance(params[0], list) or len(params[0]) != 2
                or params[0][0] != 26 or type(params[0][1]) is not int):
            raise ValueError('多维机遇货币参数无效')
        if 'stackable_item_list' in progress:
            _change_coins(progress, params[0][1])
        else:
            _change_account_coin(user, params[0][1])
    elif action == 9:
        if len(params) != 1 or type(params[0]) is not int or not 0 <= params[0] <= 0xffffffff:
            raise ValueError('多维机遇珍宝移除参数无效')
        rows = progress.setdefault('artifact_list', [])
        if not isinstance(rows, list):
            raise ValueError('多维机遇珍宝列表无效')
        del rows[max(0, len(rows) - params[0]):]
    elif action == 11:
        if params != [9]:
            raise ValueError('多维机遇神格移除参数无效')
        for hero in progress.get('hero_list', []):
            owned = hero.setdefault('astrolabe_list', [])
            if not isinstance(owned, list):
                raise ValueError('多维机遇神格列表无效')
            owned.clear()
    elif action == 12:
        if params != [1, 1]:
            raise ValueError('多维机遇普通珍宝移除参数无效')
        rows = progress.setdefault('artifact_list', [])
        if not isinstance(rows, list):
            raise ValueError('多维机遇珍宝列表无效')
        rows.clear()


def apply_incident_option(progress: dict, user: dict | None, source: str,
                          event_id: int, title_id: int, option_id: int) -> None:
    """校验选项归属并在副本中按配置顺序执行全部效果, 全部成功后才提交."""
    options = incident_options(source, event_id, title_id)
    if type(option_id) is not int or option_id not in options:
        raise ValueError('多维机遇选项无效')
    option = options[option_id]
    catalog = _catalog(source)
    effects = []
    for effect_id in option['effects']:
        effect = catalog['effects'].get(effect_id)
        if not isinstance(effect, dict):
            raise ValueError('多维机遇效果不存在')
        _validate_effect(effect)
        effects.append(effect)
    staged = deepcopy(progress)
    staged_user = deepcopy(user) if user is not None else None
    for effect in effects:
        _apply_effect(staged, staged_user, effect)
    progress.clear()
    progress.update(staged)
    if user is not None and staged_user is not None:
        before = user.get('currencies', {}).get('26')
        after = staged_user.get('currencies', {}).get('26')
        if after != before:
            user.setdefault('currencies', {})['26'] = after
