"""多维变量的局面和结算快照校验. 不同协议包存在同名但结构不同的消息."""

from .auto_responder import get_responder


def valid_matrix_record(module: str, name: str, record: dict) -> bool:
    """按当前多维玩法的字段定义检查快照, 防止编码器为缺失的必填字段补零."""
    schema = get_responder().proto_map.get(f'{module}.{name}')
    if not schema or not isinstance(record, dict) or record.keys() - schema['fields_by_name'].keys():
        return False
    for field in schema['fields']:
        key = field['name']
        if key not in record:
            if field['label'] == 'required':
                return False
            continue
        values = record[key] if field['label'] == 'repeated' else [record[key]]
        if not isinstance(values, list):
            return False
        kind = field['type']
        for value in values:
            if kind == 'message':
                if not valid_matrix_record(module, field['sub_type'], value):
                    return False
            elif kind == 'int32':
                if type(value) is not int or not -(1 << 31) <= value < 1 << 31:
                    return False
            elif kind != 'uint32' or type(value) is not int or not 0 <= value < 1 << 32:
                return False
    return True


def validate_matrix_team(progress: dict, common: dict) -> None:
    """核对本局完整的标准角色队伍, 允许调序和空槽."""
    members = [row for row in common['hero_list'] if row['hero_id']]
    if (any(row['hero_type'] != 2 for row in members)
            or sorted(row['hero_id'] for row in members) != sorted(row['hero_id'] for row in progress['hero_list'])):
        raise ValueError('多维出战模板无效')


def apply_matrix_report(progress: dict, info: dict, standards: dict) -> None:
    """按实际角色归并皮肤编号, 折算角色剩余生命并累计伤害."""
    from .neural_matrix import report_hero

    team = {standards[hero['hero_id']]: hero for hero in progress['hero_list']}
    for row in info.get('characters', []):
        if not isinstance(row, dict):
            raise ValueError('多维战报格式错误')
        key, current, maximum, damage = (row.get(str(i), 0) for i in range(1, 5))
        if (any(type(n) is not int or not 0 <= n < 1 << 63 for n in (key, current, maximum, damage))
                or key >= 1 << 32 or current > maximum):
            raise ValueError('多维战报数值错误')
        if not any((key, maximum, damage)):
            continue
        hero = team.pop(report_hero(key), None) if key else None
        if not hero:
            raise ValueError('多维战报角色无效或重复')
        if maximum:
            hero['health_point'] = current * hero['max_health_point'] // maximum
        hero['total_damage'] = min((1 << 32) - 1, hero['total_damage'] + damage)
    if team:
        raise ValueError('多维战报队伍不完整')
