"""按当前 Lua 描述直接编码入口的大列表, 不支持的字段继续交给 Lua."""

from dataclasses import dataclass


ENTRY_MESSAGES = frozenset({13009, 20005, 20009, 24009, 24017})


@dataclass(frozen=True)
class EntryField:
    """保存已核对的 protobuf 字段及预编码标签."""

    name: str
    kind: int
    label: int
    tag: bytes
    default: int | bool | None
    children: tuple['EntryField', ...]


def _append_varint(output: bytearray, value: int) -> None:
    """向同一缓冲区追加无符号变长整数."""
    while value > 127:
        output.append((value & 127) | 128)
        value >>= 7
    output.append(value)


def _compile_fields(rows: list) -> tuple[EntryField, ...]:
    """仅接管 uint32, bool 和嵌套消息, 保留字段编号顺序."""
    fields = []
    for row in sorted(rows, key=lambda field: field['number']):
        kind, label = row['type'], row['label']
        if kind not in (8, 11, 13) or label not in (1, 2, 3):
            raise ValueError('入口协议字段不支持直接编码')
        tag = bytearray()
        _append_varint(tag, (row['number'] << 3) | (2 if kind == 11 else 0))
        fields.append(EntryField(
            name=row['name'], kind=kind, label=label, tag=bytes(tag),
            default=row.get('default'),
            children=_compile_fields(row['children']) if kind == 11 else (),
        ))
    return tuple(fields)


def _encode_fields(fields: tuple[EntryField, ...], values: dict) -> bytes:
    """编码独立消息, 遇到旧类型, 未知字段和溢出时回退原编码器."""
    if type(values) is not dict or not values.keys() <= {field.name for field in fields}:
        raise ValueError('入口协议字段无效')
    output = bytearray()
    for field in fields:
        value = values.get(field.name)
        if field.label == 3:
            if value is None:
                continue
            if not isinstance(value, (list, tuple)):
                raise ValueError('入口协议数组无效')
            items = value
        elif value is None:
            if field.label != 2:
                continue
            items = ({},) if field.kind == 11 else (field.default,)
        else:
            items = (value,)
        for child in items:
            output.extend(field.tag)
            if field.kind == 11:
                payload = _encode_fields(field.children, child)
                _append_varint(output, len(payload))
                output.extend(payload)
            elif field.kind == 8:
                if type(child) is not bool:
                    raise ValueError('入口协议布尔值无效')
                output.append(int(child))
            else:
                if type(child) is not int or not 0 <= child <= 0xffffffff:
                    raise ValueError('入口协议整数无效')
                _append_varint(output, child)
    return bytes(output)


def encode_entry_message(bridge, command: int, values: dict, read_schema) -> bytes | None:
    """按当前桥的真实描述缓存结构, 只优化已核对的入口消息."""
    if command not in ENTRY_MESSAGES:
        return None
    cache = getattr(bridge, '_entry_protocol_fields', None)
    if cache is None:
        cache = {}
        bridge._entry_protocol_fields = cache
    if command not in cache:
        rows = read_schema(f'''(function()
            local function fields(descriptor)
                local result = {{}}
                for _, field in ipairs(descriptor.fields) do
                    local row = {{name=field.name, type=field.type, label=field.label, number=field.number}}
                    if field.type == 11 then row.children = fields(field.message_type)
                    elseif field.label ~= 3 then row.default = field.default_value end
                    result[#result+1] = row
                end
                return result
            end
            return fields(getmetatable(require('p{command // 1000}_pb').sc_{command}())._descriptor)
        end)()''')
        try:
            cache[command] = _compile_fields(rows)
        except (KeyError, TypeError, ValueError):
            cache[command] = None
    fields = cache[command]
    if fields is not None:
        try:
            return _encode_fields(fields, values)
        except (TypeError, ValueError):
            pass
    return None
