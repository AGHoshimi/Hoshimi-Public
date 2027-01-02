"""将已有原生试用配装接入多维角色池, 不改写试用模板或原生多维角色."""

from .gameplay_protocol import lua_value, read_client_data


# 80 级, star_lv=500, 六刻印的原生试用模板. 金乌和孟章使用对应的 308 系列配装.
EXTRA_HERO_TEMPLATES = (
    (1015, 101502), (1020, 102002), (1021, 102102), (1022, 102202),
    (1034, 103402), (1043, 104302), (1044, 104402), (1045, 104502),
    (1046, 104602), (1047, 104702), (1053, 105302), (1054, 105402),
    (1070, 3081070), (1071, 3081071), (1072, 107202), (1073, 107302),
    (1074, 107402), (1076, 107602), (1077, 107702), (1083, 108302),
    (1085, 108502), (1089, 108902), (1095, 109502), (1137, 113702),
    (1156, 115602), (1158, 115802), (1166, 116602), (1170, 117002),
    (1194, 119402), (1211, 121102), (1248, 124802),
)

EXTRA_HERO_LUA_BODY = r'''local standards = HeroStandardSystemCfg or require('game/config/HeroStandardSystemCfg')
local additions = {}
for _, entry in ipairs(extraHeroes) do
    local id, template = entry[1], entry[2]
    if not module[id] then
        local standard = standards[template]
        assert(standard and standard.id == template and standard.hero_id == id
            and standard.hero_lv == 80 and standard.star_lv == 500
            and type(standard.equip_list) == 'table' and #standard.equip_list == 6,
            'Hoshimi polyhedron trial template mismatch: '..id)
        additions[#additions+1] = {id=id, standard_id=template, need_coin=800, target_enemy=0}
    end
end
-- 新增角色使用付费或免费招募, 不借用其他角色的考验敌人.
for _, row in ipairs(additions) do
    module[row.id] = row
    module.all[#module.all+1] = row.id
end
'''


def extra_hero_lua_source() -> str:
    """从同一映射生成补丁, 通过客户端全局入口加载试用配置."""
    entries = ','.join(f'{{{hero_id},{template_id}}}' for hero_id, template_id in EXTRA_HERO_TEMPLATES)
    return '\nlocal extraHeroes = {' + entries + '}\n' + EXTRA_HERO_LUA_BODY


def extend_hero_catalog(rows: list[dict]) -> None:
    """校验原生试用身份和完整配装后追加缺少的角色, 保留已有多维配置."""
    existing = {row['id'] for row in rows}
    missing = [(hero_id, template_id) for hero_id, template_id in EXTRA_HERO_TEMPLATES
               if hero_id not in existing]
    if not missing:
        return
    templates = read_client_data('''(function(ids)
        local cfg=require('HeroStandardSystemCfg');local result={}
        for _,id in ipairs(ids) do result[#result+1]=cfg[id] or false end
        return result
    end)(''' + lua_value([template for _, template in missing]) + ')')
    additions = []
    for (hero_id, template_id), template in zip(missing, templates, strict=True):
        if (not isinstance(template, dict) or template.get('id') != template_id
                or template.get('hero_id') != hero_id or template.get('hero_lv') != 80
                or template.get('star_lv') != 500 or len(template.get('equip_list') or []) != 6):
            raise ValueError(f'多维试用模板与角色不匹配: {hero_id}')
        additions.append({'id': hero_id, 'standard_id': template_id, 'need_coin': 800, 'target_enemy': 0})
    rows.extend(additions)
