"""未实现协议的运行期追踪，以及业务实现／兜底应答的覆盖报告。

``server.handle_tcp_message`` 对没有业务分支的 CS 指令统一走
``auto_responder.generate_response`` 或通用编码路径，这两条路径按协议元数据
补齐必填字段，带 ``result`` 的兜底响应返回 1。这类响应的业务数据为空，客户端表现为"点得动、看得开、
数据永远空"，因此必须显式记录，否则无法回答"客户端到底请求了哪些
本服未实现的协议"。

本模块只做观测，不改变任何应答内容。
"""

from collections import Counter
from pathlib import Path
import ast
import json
import re
import threading
import time

from config import BASE_DIR
from . import user_storage

SOURCE_DIR = Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE_DIR / 'protocol_map.json'
# 报告输出到 rescouces 目录，与既有状态文档同级，便于随源码一起审阅。
DEFAULT_REPORT_PATH = BASE_DIR / 'rescouces' / 'protocol_coverage.md'

_lock = threading.Lock()
# 指令号 -> 命中次数，用于统计客户端真实请求到的未实现协议。
_fallback_hits: Counter = Counter()
# 指令号 -> 最近一次命中的 Unix 时间。
_fallback_seen: dict = {}
# 已由业务分支显式实现的 CS 指令。
_implemented: set = set()

_PARTIAL_PROTOCOLS = {
    10700: '返回本机时间戳, 时间签名为空.',
    22012: '旧版体力请求仅回显请求时间并返回功能未开放.',
    22014: '旧版体力增加请求缺少消费依据, 返回功能未开放.',
    31010: '单人公会按入会状态和目标校验, 不建立跨账号成员关系.',
    31014: '单人公会只有会长, 无其他可移除成员.',
    31016: '单人公会校验职位和成员, 无其他可任命成员.',
    31020: '单人公会仅有会长, 无其他成员可发起弹劾.',
    31030: '单人公会没有可取消的弹劾记录.',
    31032: '单人公会校验申请人和操作类型, 无跨账号申请可审批.',
    31034: '单人公会的当前成员已是会长, 无继任申请流程.',
    33000: '联合攻坚按本地排期和本人进度恢复, 前置关与词缀依赖已存记录.',
    33004: '仅准备期可选已解锁难度, 缺少首领排期时采用该难度首个模板.',
    33006: '联合攻坚成绩仅含当前账号的最高分和编队.',
    33008: '联合攻坚按本地前置次数, 个人最高分与本人累计伤害领奖.',
    33302: '单人公会仅投影本人可验证的常驻及当期活动榜成绩.',
    69000: '按本机账号成绩排名, 旧多维、深阱、多维变量、单人心象和古远虚影可查, 无跨服数据.',
    69002: '按通用榜已支持的分组返回本人名次, 不推算无成绩来源的榜单.',
    69004: '仅投影本机已支持的常驻和活动榜, 不跨期复用战绩.',
    69006: '仅按本地可校验的活动、赛季、分区和试用角色返回分组名次.',
    34010: '仅校验订单基础参数, 支付服务关闭.',
    36010: '普通远征支持本地单人报名与补报.',
    36012: '普通远征仅汇总本人节点状态.',
    36014: '普通远征仅释放本人准备锁并刷新地图.',
    36016: '普通远征仅处理本人的节点准备锁.',
    36018: '普通远征仅释放本人的准备或精英锁.',
    36020: '普通远征战报仅含本人记录.',
    36022: '普通远征仅支持本人已拥有的角色.',
    36024: '普通远征按本人天赋等级逐级扣费.',
    36026: '普通远征仅确认或放弃本人的精英和首领战果.',
    36028: '普通远征仅按本人的首领击破进度切换区域.',
    36030: '普通远征只处理本人占领的节点.',
    36032: '普通远征排行仅汇总本人的首领成绩.',
    36034: '普通远征仅累计本人节点收益.',
    36036: '普通远征仅按本人进度核验评级和领取状态.',
    37014: '校验试玩房房主, 人数, 就绪状态和角色, 无联机战斗服时返回 6105.',
    37034: '仅在当前试玩房内去重点赞, 离房后不保留跨局记录.',
    40006: '仅按有效问卷的已完成状态领取一次附件, 完成状态须由已有记录提供.',
    48012: '旧版普通难度 1 和 2 支持标准角色开局、战斗和通关结算, 复杂事件尚未全部接入.',
    49002: '旧战棋首块普通地格作为本地起点, 仅恢复已支持的地图事件.',
    49004: '旧战棋按六向相邻移动并揭示周围迷雾, 未处理复杂移动脚本.',
    49006: '支持宝箱, 道具, 部分机关, 战斗和神器选择, 复杂脚本及多队战斗待接入.',
    49008: '退出旧战棋保留本章探索进度, 仅按已开宝箱统计完成度.',
    49014: '仅下发旧战棋已存生命快照, 客户端当前版本未调用该请求.',
    49016: '按现有弹药扣减一次, 未模拟炮击反射及伤害.',
    49024: '按船尾相邻格放置与回收探测器, 完整海战脚本待接入.',
    54030: '已接单人团雪、塔防、世界首领、能力增幅、单人心象、擂台、年兽、特别挑战及义体缉查. 公会战只校验本地排期和本人队伍, 部分玩法仍缺战斗入口.',
    54032: '旧战棋、公会战和多维按本地状态结算. 团雪、塔防、世界首领、增幅、心象、擂台、年兽、特别挑战及义体缉查采用本地规则, 首领刻印优先最少, 未接联机战斗.',
    54110: '仅读取本人参与的已有本地协作战果, 联机结算尚未生成.',
    57006: '仅对已有战果的参与者记录本地举报, 相同战斗和目标去重.',
    65436: '只更新已存且处于活动期的旧任务最高分和星级.',
    68072: '江胡校验活动和已有卡组, 在线匹配关闭.',
    68074: '江胡在线匹配关闭, 无队列可取消.',
    70010: 'SP 远征支持本地单人报名与补报.',
    70012: 'SP 远征仅汇总本人节点状态.',
    70014: 'SP 远征仅同步本人进度.',
    70016: 'SP 远征仅在本人占领的节点派遣.',
    70018: 'SP 远征仅撤回本人的派遣.',
    70020: 'SP 远征战报仅含本人记录.',
    70022: 'SP 远征仅支持本人已拥有的角色.',
    70024: 'SP 远征按本人天赋等级逐级扣费.',
    70026: 'SP 远征仅确认或放弃本人的精英和首领战果.',
    70028: 'SP 远征仅按本人的首领击破进度切换区域.',
    70032: 'SP 远征排行仅汇总本人的首领成绩.',
    70034: 'SP 远征仅累计本人派遣收益.',
    70036: 'SP 远征仅按本人进度核验评级和领取状态.',
    77100: '在线匹配关闭, 无可加入的队列.',
    77102: '在线匹配关闭, 无队列可取消.',
    77104: '在线房间关闭, 按未入房处理.',
    77106: '在线房间关闭, 无索引换角消息单向接收, 有索引返回未入房.',
    77108: '单向接收位置同步, 在线房间关闭.',
    77110: '单向接收动作同步, 在线房间关闭.',
    77112: '单向接收表情同步, 在线房间关闭.',
    77202: '可切换单人团雪已解锁设备, 不从关卡分数推测击杀、道具或雪球条件.',
    77210: '在线匹配关闭, 无可加入的队列.',
    77212: '在线匹配关闭, 无队列可取消.',
    78010: '团雪在线匹配关闭, 返回不可匹配状态和时间戳.',
    78012: '单向接收取消请求, 团雪在线匹配关闭.',
    78016: '团雪在线战斗关闭, 无战果可查询.',
    79412: '旧版弹珠仅支持涅白造像的两个分区, 按当前等级逐级扣费.',
    79414: '旧版弹珠按上报生命与回合数校验, 无局号时重复胜利发配置的重玩奖励.',
    83210: '塔罗签到仅消费当日已配置的牌面和奖励, 当前客户端缺少发牌配置.',
    83212: '仅确认已存塔罗牌面的展示状态.',
    86004: '仅按实际单关奖励配置领取, 当前客户端泡泡危机通过普通任务发奖.',
    89106: '旧版选择列表按键 1 对应属性, 键 2 对应技能的本地规则消费已有升级机会.',
    68052: '江胡单人关卡使用配置牌序, 本地起手五张且玩家先手, 官方发牌与先手规则待确认.',
    68054: '每局开场可换一次, 本地牌手不换牌, 官方换牌数量限制待确认.',
    68060: '本地单人对局每回合抽一张, 官方首轮摸牌及牌堆耗尽规则待确认.',
    68064: '按配置处理占地, 覆盖和五种效果. 场地坐标及效果顺序尚未实机确认.',
    68068: '本地牌手按能力和占地选择行动, 双方跳过时按胜线计分. 官方牌手策略及计分待确认.',
    68078: '只重置当前连接内的单人对局, 不涉及在线匹配.',
    68080: '江胡管理界面可见的六组, 额外卡牌从物品恢复, 未接入在线名称审核.',
    68082: '清空当前卡组后使用剩余最小可见编号, 官方回退顺序待确认.',
    68084: '仅启用本地单人对局可见且已保存的卡组.',
    68104: '按客户端权重独立生成三次事件, 初始次数从首次登录起恢复, 官方重复限制及恢复起点待确认.',
    68110: '事件收益在开箱时统一结算, 本地展示全部贸易商品并等概率选择礼物, 未核实官方抽样规则.',
    75002: '可按有效期次结算单人心象及领取评分奖, 同步战果和本机同期开榜成绩. 计分使用本地规则.',
    26010: '活动多维支持选点、战后选奖与商店, 尚未覆盖所有事件效果.',
    26012: '活动多维按标准角色和词缀开局, 支持战斗和通关结算, 复杂事件仍有限制.',
    26020: '仅确认已有活动多维结算, 不生成通关战果或补发奖励.',
    26024: '支持已有活动多维局面的无奖励放弃, 不生成通关战果或补发奖励.',
    29010: '策略多维支持选点、战后选奖与商店, 尚未覆盖所有事件效果.',
    29012: '策略多维按当前目录校验角色和词缀, 支持节点推进和战斗结算, 复杂事件仍有限制.',
    29020: '仅确认已有策略多维终局, 不生成地图和通关战果, 不自动重开.',
    29024: '策略多维可放弃当前对局, 不发放放弃奖励或自动重开.',
    37116: '仅查询已有本地协作记录和可见账号, 尚未接入协作战斗记录生成.',
    48010: '旧版多维支持逐层选点、战后选奖与商店, 尚未覆盖所有事件效果.',
    48014: '旧版多维单领只恢复有效服务端清单, 本地配置没有各档奖励和期次来源.',
    48016: '旧版多维批领只恢复有效服务端清单, 本地配置没有各档奖励和期次来源.',
    48018: '旧版信标解锁后可用于开局, 导入的历史通关次数只计入可确认的部分.',
    48020: '旧版多维确认已保存的结算并返回准备页, 不额外发放结算奖励.',
    48022: '支持开局前重配终端天赋并保存本局快照, 未生成终端经验.',
    48024: '旧版多维可放弃当前对局并确认无奖励结算, 不补发通关奖励.',
    75012: '仅挑战关卡可从每组词缀中选一个等级. 当前客户端没有挑战关卡, 成功路径仅用隔离配置验证.',
    80030: '新版战棋读取本机六章地图, 尚未还原开场剧情, 英雄与复杂机关脚本.',
    80100: '仅支持普通相邻移动和已知骰子拾取, 六向坐标与移动探索计分采用本地策略.',
    80102: '目前仅支持相邻商人机遇 21100, 远程点击和其余机关未接.',
    80104: '仅实现商人两条交换和告别分支, 新骰按本地均匀策略生成.',
    80106: '仅支持存档已持有的限次技能, 随机重掷和拆分采用本地均匀策略, 未接英雄事件授予和动态增益.',
    80108: '支持已有任务17且进度达标的完成请求, 任务10及其后续事件仍未接入.',
    80110: '只恢复当前位置基础视野迷雾, 未接特殊地形视野加成.',
    80112: '仅按基础倍率兑换持有的骰子, 未接动态增益.',
    80116: '按本机配置的探索百分比领取, 未接复杂事件和完整的章节通关生产.',
    84004: '危机预演开局资金来自存档和首通记录, 缺省初始资金按0处理, 已接入波次战斗前置校验.',
    84006: '危机预演编队仅支持战前调整, 调队时清空原波次.',
    84008: '危机预演按局内资金和配置扣费, 已接入波次战斗前置校验.',
    84010: '危机预演按已支付的配置费用全额退还, 比例未实机确认.',
    84012: '危机预演按章节解锁和局内资金购买, 尚未接入战中消耗.',
    84014: '危机预演按配置槽位替换主动技能, 尚未接入战中消耗.',
    84016: '危机预演仅在局内卸下已装备技能, 尚未接入战中消耗.',
    84018: '危机预演仅未消耗的已购技能按原价出售, 比例未实机确认.',
    84020: '危机预演支持放弃当前关卡, 已接入波次战斗存档.',
    84022: '危机预演归档整关最佳成绩, 波次战报缺失的失分和资金按零处理.',
    84024: '危机预演采用本机账号通关记录和等宽分组, 不包含外部服务器数据.',
    84300: '春节盖章复用普通任务领取标记, 已接江胡胜场和弹珠进度. 客户端当前用普通领奖和86026确认, 84300独立调用仅经隔离回放验证.',
    86002: '泡泡危机按本机上报分数重算星数和累计任务, 不含棋盘机会局及未证实的单关领奖.',
    89018: '按实际通关和开战词缀领取. 模式一按战报恢复普通关词缀等级, 挑战积分采用本地时间衰减, 不发排名奖励.',
    89030: '按实际通关和开战词缀领取, 突触计分使用本地时间衰减, 不发排名奖励.',
    89434: '按通关和本地累计积分校验, 第三模式二次衰减公式尚未实机确认, 不发排名奖励.',
    76302: '按本机队伍战报伤害推进各轮讨伐和个人封印, 不模拟全服血量或其他玩家贡献.',
    78002: '单人团雪用战报统计 66 计分并推送 78005, 关卡最高分可领奖. 设备解锁仍依赖存档.',
    83216: '仅恢复已有塔罗签到快照并保存自动签到偏好, 当前客户端无卡牌和奖励配置.',
    83224: '按终关累计挑战值领取配置奖励, 挑战值采用本地计分.',
    65412: '据点升级按三类现有经验计算技能点, 未接入联机战斗经验.',
    65420: '据点等级领奖按现有经验核验, 未接入联机战斗经验.',
    11006: '仅支持醒岁除夕单首领查询, 依赖已有排期和本地首领状态.',
    61202: '按已存首领血量领奖, 本人队伍伤害计分并推送 61205, 不生成在线血量和全服贡献.',
    61076: '塔防按战报剩余血量计算本地成绩并推送 61079, 单关最高分领奖. 官方计分公式未确认.',
    72302: '按活动窗口或已有轮次重置擂台及解锁角色, 战斗按本地用时规则计分.',
    34012: '仅恢复显式累计充值进度和跨版补领, 不接入支付.',
    34118: '限时档仅恢复显式版本和充值进度, 保留旧版百宝囊补领, 不接入支付.',
    28024: '已接批领、角色培养、整章通关、黑区整轮、梦境、介质攫取、深阱和分期常驻战绩, 仍缺部分专属玩法进度.',
    83005: '可领取已完成日程的积分奖. 当前 83016 缺少客户端读取的已领奖标记, 重登后由服务端防止重复领取.',
    83007: '刷新次数及费用按客户端配置, 未知官方权重, 候选按业务日和刷新次数轮换.',
    83009: '按已记录的特别挑战纪念品收入解锁等待格, 缺失的旧累计记录无法还原.',
    83011: '仅允许撤销等待任务, 本地退还原始费用, 官方退款规则待确认.',
    83040: '按接取顺序和最早完成时间推进队列, 官方同刻调度顺序待确认.',
    14110: '支持等级、星级、突破与交心条件。当前客户端未配置可领取的条件皮肤。',
    11024: '仅恢复可信存档奖池；缺少官方奖励清单及抽取权重。',
    11026: '仅恢复可信存档奖池；缺少官方重置规则。',
    11032: '已按难度通关领奖。协议奖励字段为 give，客户端回调读取 item_list，弹窗兼容性待确认。',
    60032: '旧版整队保存复用 63008，支持自有角色。当前缺少 11071 对应的活动试用名单。',
    60060: '深海幻梦支持显式排期下的首通领奖，当前客户端缺少活动表条目和 607801 试用模板。',
    61054: '已按最高生存秒数领奖。战败计时为本地规则，协议字段为 give，客户端回调读取 reward_list，弹窗兼容性待确认。',
    59006: '仅恢复存档中明确的首充、首购月卡及通行证资格, 不接入在线支付.',
    62002: '可领取显式旧版周期的签到；旧版资格创建路径未证实。',
    62004: '可领取显式旧版周期的礼包；旧版资格创建路径未证实。',
    62006: '仅按已有旧版周期的剩余奖项抽取, 耗尽时使用配置兜底, 官方抽取权重未知.',
    62008: '可按已存累计值及购买标记领奖；累计和购买生产路径未证实。',
    64112: '按未盖章的格子等概率抽取，官方落点权重未确认。',
    65102: '仅在已有赛事排期内保存报名阵容, 不生成线上比赛或匹配.',
    65104: '只读已有赛程和选手记录, 不生成对战结果.',
    65504: '只读本机已有的四轮投票赛程, 不生成线上榜单或晋级结果.',
    65506: '只在已有赛程的开放轮次扣票并累计本机票数和任务, 不参与线上投票.',
    65210: '按当前客户端的道具表和 100000 分上限结算。旧期任务产出 53107，当前道具表消耗 53207，旧期扣费规则待确认。',
    65306: '普通拼图放置顺序和单次定位采用本地规则，旋转拼图按配置初始布局开放，分组开放时间未确认。',
    65308: '支持普通移动原子批处理。未找到客户端调用，is_force 非零的语义未确认，暂时拒绝。',
    72004: '制作成功按配方发放月饼，操作失败按本地规则消耗馅料且不产出，未知口味的掉落规则未确认。',
    72014: '按发布时间和账号排序推荐可见委托，配置中各组名额的分配方式未确认。',
    72020: '按发布时间和账号排序推荐可见委托，配置中各组名额的分配方式未确认。',
    72102: '开宴按物品编号升序消耗三个月饼，原始扣除顺序未确认。',
    72108: '按配置唯一一档发放拜访礼，首列数值的概率含义未确认。',
    72202: '按客户端单抽入口消耗一份道具，在未满级线索中等概率抽取，官方权重未确认。',
    76402: '已保存本地祝福信、选择和积分，玩家间的信件分配规则未确认。',
    76414: '当日祈福和补签按预热选奖发放，未选奖日期缺少补位规则，不扣费。',
    79104: '集成考验旧期 333231 的技能解锁条件引用后期关卡，未推断跨期替代规则。',
    79511: '按历史最高星级累计目标，战报不含用时，无法复核计时星级和低星重玩规则。',
    79512: '使用本地关卡天数与强化池校验战报，胜利日边界及格子图鉴来源未获实机确认。',
    83104: '本地按剩余份数等概率抽取，耗尽后使用配置兜底，官方抽取权重未确认。',
    83106: '支持按任务代币累计、免费档与已存付费资格领奖，未接入 701 的购买资格来源。',
    84312: '支持本地换装和配套场景，单价 1 逐件折扣取整为 0。场景使用本地商品映射，原始价格、返还规则和专用错误码未确认。',
    84322: '手动发射按落点发奖，跳过动画时按挡板宽度抽档，档内按剩余份数抽取。官方随机权重未确认。',
    86026: '春节盖章可确认已领任务并联动弹珠，箱庭等前置玩法的进度来源仍不完整。',
    87008: '已按抓取分数与角色加成校验星级，缺逐关物件清单，无法核实每种物件的数量上限。',
    89512: '按剩余奖位等概率无放回抽取，官方奖级权重未确认。',
    61006: '已接入六骰奖级、分期奖池和连续补偿。官方普通骰面概率及保底抽取权重未确认。',
    79402: '按配置区间等概率取整并随机排列展示角色。官方金额分布和角色位置权重未确认。',
    27030: '只接入相聚之邀频道 1001，限本人开宴跳转。远征频道的公会成员范围尚未接入。',
    27500: '已接入相聚之邀的手动刷新，每位房主展示当日最新一条，至多 50 条。原服筛选规则待确认。',
    27600: '仅支持分享本机召回码，按配置限制冷却。跨区频道和禁言状态来源未接入。',
    27602: '按时间和编号返回本机可见的召回消息，跨区消息和删除推送尚未接入。',
    19036: '仅确认当前账号频道3的本地公会消息, 不转发其他账号或在线频道.',
    27020: '仅向当前账号回送公会消息, 不接入多人公会或跨账号广播.',
    27400: '仅保存当前账号本地公会招募, 不接入在线公会列表.',
    27402: '仅返回当前账号本地公会招募记录, 不接入跨账号记录.',
    31002: '仅返回当前账号的本地公会资料, 不接入多人成员.',
    31004: '仅返回当前账号会长名下的本地成员, 不接入多人公会成员.',
    31006: '仅返回空的公会推荐列表, 未接入在线推荐.',
    31008: '仅创建当前账号的本地公会, 不接入多人创建和审核.',
    31012: '仅允许当前账号退出本地公会, 不处理多人公会成员.',
    31018: '仅保存当前账号本地公会设置, 不接入多人审核队列.',
    31022: '仅修改当前账号本地公会名称, 不接入多人公会改名.',
    31024: '仅修改当前账号本地公会公告, 不接入多人公告同步.',
    31026: '仅修改当前账号本地公会图标, 不接入多人资料同步.',
    31028: '仅返回当前账号可见的本地公会资料, 不接入跨账号搜索.',
    31200: '本地单人公会按存档结晶开启, 有效期按配置业务日计算, 公会任务按周结算.',
    31202: '本地按周限扣除已有结晶并邮寄整批礼包, 未接入多人投递.',
    31204: '本地按开启批次限领一次, 按配置独立掉落并直接发放, 未核实官方回包形式.',
    31208: '查询本地公会结晶余额和周剩余次数, 收入仅来自单人公会任务.',
    33002: '仅查询本地单人公会, 排除本人后没有其他成员可借用.',
    33010: '可设置和恢复本人的公会助战阵容, 未接入多人借用和助战奖励.',
    33300: '单人公会仅投影本人可验证的通用榜成绩, 无多人排名.',
    64096: '仅支持本机单区公开编号生成的召回码，按固定排期和历史登录判定资格。跨区绑定和原服码规则未确认。',
    64116: '召回码采用本机单区规则，无固定起点时不新增应召资格。原服发码规则未确认。',
    86018: '已核对顾客和关卡，重复制作按不同菜肴计任务进度。后续箱庭主线加成来源尚未全部接通。',
    86022: '每六分钟按配置累积，周四五点刷新。初始待领 100、货币 54116 和跨周保留未领报酬采用本地规则。',
    60002: '每日积分与宝箱受配置限制。鱼种和长度在有效范围内等概率抽取，原服权重及单局上报上限未确认。',
    60010: '按业务日限制向每位好友赠送三次，同一收件人同秒只能收到一次，官方重置周期待确认。',
    60018: '按图鉴价格和上架偏移兑换，批量兑换抽取一次长度并保留历史最大值，官方长度规则未确认。',
    61042: '升阶回廊按客户端公式处理首领积分。普通关每次从未满级词缀中等概率抽一项，原服数量和权重未确认。',
    79502: '天父按单人战报累计有效伤害，达到血量上限才结算击杀，退出不计。战败伤害及溢出归属按本地规则，尚未核实原服结算。',
    65432: '当前物品表缺少游戏币 53099，仅能使用已有材料余额。抽取按剩余角色等概率、保护目标不缺货、末抽保底，缺货数量按是否命中目标解释，原服权重及缺货算法待确认。',
    76002: '按活动日历轮换普通日与首领日，无固定排期时从首次登录起算。心情初始值只补一次，官方跨日补充规则待确认。',
    76010: '按客户端上报的胜负及组合结算，校验组合编号并防止重复领奖。协议不含出牌过程，无法还原牌局。',
    76102: '下京民俗屋与天禄招财按配置份数无放回抽取，每份等概率，原服权重待确认。',
    83132: '按关卡配置核对波次、未满足顾客和部署费，普通首通升一级。缺少行进和购买过程，不能逐次重演销售。',
    83134: '普通店铺首次保底一座基础货架资金，挑战使用独立预算。已校验坐标、重复位置及陈列，未核实原服初始资金、场景碰撞与寻路。',
    83136: '货架逐级升级，重置至一级按升级表全额退款。原服退款比例未确认。',
    83138: '商品批量解锁或撤销，撤销清空对应陈列并全额退款。初始商品和原服退款规则待确认。',
}

# 模块级常量求值沙箱：只放行构造集合/字典/元组所需的内建函数。
_SAFE_EVAL_GLOBALS = {'__builtins__': {}, 'set': set, 'frozenset': frozenset,
                      'range': range, 'tuple': tuple, 'list': list, 'dict': dict,
                      'int': int, 'str': str, 'float': float, 'bool': bool}
# 只采信名称表明其为协议清单的模块级常量，避免把货币 ID、道具类型、
# 英雄槽位等业务编号表误判为协议号。
_COMMAND_CONSTANT_HINT = ('COMMAND', 'CMD')
# 协议号统一为五位；静态表里的货币、道具、英雄槽位等编号均为三位或更短，
# 因此按位数即可把误纳的业务编号剔除，无需逐表维护白名单。
_PROTOCOL_MIN = 10000
# 常量求值失败的哨兵值，避免与空集合等合法结果混淆。
_EVAL_FAILED = object()


def log_path() -> Path:
    """返回兜底日志的当前路径。

    在调用时读取 ``user_storage.DATA_DIR``，而不是模块导入时固化，
    这样测试与部署切换数据目录后无需重新导入本模块即可生效。
    """
    return user_storage.DATA_DIR / 'gm' / 'protocol_fallback.jsonl'


def note_fallback(command: int) -> None:
    """记录一次由兜底应答处理的 CS 指令及其时间，并追加一条 JSONL 日志。"""
    with _lock:
        _fallback_hits[command] += 1
        _fallback_seen[command] = int(time.time())
        stamp = _fallback_seen[command]
    _append_log(command, stamp)


def _append_log(command: int, stamp: int) -> None:
    """把单次兜底命中追加到 JSONL 日志；写失败只告警，不影响应答线程。"""
    try:
        target = log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, 'a', encoding='utf-8') as handle:
            handle.write(json.dumps({'time': stamp, 'cmd': command}, ensure_ascii=False) + '\n')
    except OSError as error:
        print(f'[协议覆盖] 兜底日志写入失败（不影响应答）：{error}')


def _load_log() -> Counter:
    """读取历史 JSONL 日志并按指令号累计次数，供跨进程统计使用。"""
    counts: Counter = Counter()
    target = log_path()
    if not target.is_file():
        return counts
    try:
        text = target.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return counts
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            # 单行损坏不应让整份统计失效，跳过即可。
            continue
        if isinstance(row, dict) and isinstance(row.get('cmd'), int):
            counts[row['cmd']] += 1
    return counts


def fallback_summary() -> dict:
    """返回兜底协议的统计快照，供 GM 后台与报告使用。

    ``note_fallback`` 既记内存也写日志，因此同一指令两侧计数相同；
    进程重启后内存归零、只余日志。这里逐指令取两侧较大值，
    既不重复累加，也能在日志写入失败时退回到内存计数。
    """
    with _lock:
        runtime = {cmd: [hits, _fallback_seen.get(cmd, 0)] for cmd, hits in _fallback_hits.items()}
    history = _load_log()
    commands = []
    for cmd in sorted(set(runtime) | set(history)):
        memory_hits, memory_seen = runtime.get(cmd, (0, 0))
        commands.append({'cmd': cmd, 'hits': max(history.get(cmd, 0), memory_hits),
                         'last_seen': memory_seen})
    return {'total': sum(row['hits'] for row in commands),
            'distinct': len(commands),
            'commands': commands}


def reset_fallback() -> None:
    """清空运行期内存统计，供测试隔离使用；磁盘日志不在此清除。"""
    with _lock:
        _fallback_hits.clear()
        _fallback_seen.clear()


def implemented_commands() -> set:
    """返回已登记为业务实现的指令号副本。"""
    with _lock:
        return set(_implemented)


def record_implemented(commands) -> None:
    """登记已在分发链中显式处理的 CS 指令。"""
    with _lock:
        _implemented.update(int(command) for command in commands)


def protocol_index(map_path=DEFAULT_MAP_PATH) -> dict:
    """返回按 CS 协议号字符串索引的定义字典。"""
    with open(map_path, encoding='utf-8') as handle:
        raw = json.load(handle)
    return {str(raw[key]['protocol_id']): raw[key] for key in raw
            if key.startswith('cs_') and raw[key].get('direction') == 'cs'}


def source_referenced_commands(root=SOURCE_DIR) -> set:
    """扫描服务端与业务模块源码，得出出现过的五位协议编号。

    这是静态取证而非运行期真值：只能说明该编号在源码文字中出现过，
    因此报告中与运行期兜底记录分开表述，不把引用等同于已实现。
    """
    found = set()
    for path in Path(root).glob('*.py'):
        if path.name == 'protocol_coverage.py':
            continue
        text = path.read_text(encoding='utf-8', errors='ignore')
        found.update(int(value) for value in re.findall(r'\b(\d{5})\b', text))
    return found


def dispatch_commands() -> set:
    """解析分发链与业务模块命令集合，得出已被业务处理的协议号。

    分发链里同时存在 ``elif cmd == 20012:``、``if cmd == 30004:``
    和 ``cmd in (12012, 12112, 19012, 32036)`` 三种写法，因此三种形式都要匹配；
    另有一批指令交给业务模块（如商店 20012、签到、日常），
    这些模块各自导出 ``*_COMMANDS`` 集合、``set(range(...))`` 区间，
    或以协议号作为字典键的常量表，一并解析，避免手工维护一份会过期的清单。

    模块级常量走 AST 解析而非正则展开区间：`set(range(18010, 18035, 2))`
    """
    text = (SOURCE_DIR / 'server.py').read_text(encoding='utf-8')
    found = set()
    for body in re.findall(r'\bcmd\s*==\s*(\d{5})', text):
        found.add(int(body))
    for group in re.findall(r'\bcmd\s+in\s+(\([^)]*\))', text):
        found.update(int(value) for value in re.findall(r'\d{5}', group))
    for path in SOURCE_DIR.glob('*.py'):
        source = path.read_text(encoding='utf-8', errors='ignore')
        for value in _module_constants(path, source):
            found.update(cmd for cmd in _protocol_numbers(value) if cmd >= _PROTOCOL_MIN)
    return found


def _module_constants(path: Path, source: str):
    """解析模块级常量，装饰到期映射只取请求键，排除值中的推送编号。

    常量之间存在引用（如 ``PROFILE_COMMANDS = set(PROFILE_FIELDS)``），
    因此按源码顺序单遍求值：每解析出一个常量就立即注入后续语句的求值环境。
    单遍的前提是引用只向后依赖（后面的常量引用前面已定义的），这与本仓库写法一致。
    求值失败时退回静态数字扫描，只认表达式里的五位数字字面量；
    前向引用（如 ``LATE = EARLY`` 且 ``EARLY`` 在下文定义）取不到数字，
    会被整体跳过，因此新增协议清单时不要写成前向引用。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return
    scope: dict = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if not any(name.isupper() for name in names):
            continue
        if not any(_is_command_constant(name) for name in names):
            continue
        value = _eval_constant(node.value, path, scope)
        if value is not _EVAL_FAILED:
            for name in names:
                scope.setdefault(name, value)
            yield tuple(value) if isinstance(value, dict) and 'OVERDUE_COMMANDS' in names else value


def _eval_constant(node, path: Path, scope: dict):
    """在给定作用域下求值常量表达式，失败返回 ``_EVAL_FAILED`` 标记。"""
    env = dict(_SAFE_EVAL_GLOBALS)
    env.update(scope)
    try:
        return eval(compile(ast.Expression(node), str(path), 'eval'), env)
    except Exception:
        # 引用了不可安全求值的外部符号，退回静态数字扫描。
        numbers = re.findall(r'\b(\d{5})\b', ast.unparse(node))
        return tuple(int(item) for item in numbers) if numbers else _EVAL_FAILED


def _is_command_constant(name: str) -> bool:
    """判断常量名是否代表协议清单。

    ``*_COMMANDS`` / ``*_CMD*`` 是显式协议集合；``PROFILE_FIELDS`` 这类
    以协议号为键的字段映射表由 ``_COMMAND_CONSTANT_PAIR`` 覆盖。
    """
    if any(hint in name for hint in _COMMAND_CONSTANT_HINT):
        return True
    if 'FIELDS' in name or 'MAP' in name:
        return True
    return False

def _protocol_numbers(value) -> set:
    """从常量值中提取协议号：集合取元素、字典取键、嵌套组合递归展开。"""
    numbers: set = set()
    if isinstance(value, (set, frozenset, tuple, list)):
        for item in value:
            if isinstance(item, int) and not isinstance(item, bool):
                numbers.add(item)
            elif isinstance(item, (set, frozenset, tuple, list, dict)):
                numbers |= _protocol_numbers(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, int) and not isinstance(key, bool):
                numbers.add(key)
            if isinstance(item, (set, frozenset, tuple, list, dict)):
                numbers |= _protocol_numbers(item)
    return numbers


def build_report(map_path=DEFAULT_MAP_PATH) -> str:
    """生成覆盖报告，分别说明显式接入、已知功能缺口、兜底与静态引用。"""
    index = protocol_index(map_path)
    index_keys = set(index)
    summary = fallback_summary()
    hits = {str(row['cmd']): row for row in summary['commands']}
    implemented = implemented_commands()
    referenced = source_referenced_commands()
    # 兜底命中表按协议号字符串索引；只有真实 CS 协议才写入报告，
    # 其余命中（例如无 SC 映射时的通用响应）只计入 total。
    hits = {cmd: row for cmd, row in hits.items() if cmd in index_keys}

    implemented_ids = sorted(int(key) for key in index if int(key) in implemented)
    partial_ids = [cmd for cmd in implemented_ids if cmd in _PARTIAL_PROTOCOLS]
    # 已实现指令即使历史日志中有兜底命中，也不再属于当前缺口。
    fallback_ids = sorted(int(key) for key in index
                          if key in hits and int(key) not in implemented)
    untouched = sorted(int(key) for key in index
                       if int(key) not in implemented and key not in hits)

    lines = ['# 协议覆盖报告', '',
             '本文件由 `protocol_coverage.write_report()` 生成，'
             '用于回答"客户端请求了哪些本服没有业务实现的协议"。', '',
             '在项目根目录运行 `python -B -c "from agl_server import protocol_coverage as p; p.record_implemented(p.dispatch_commands()); p.write_report()"`.',
             '', '分发接入和功能完整性分别统计：', '',
             '- **业务接入**：分发链或业务模块显式处理该指令，不代表逐项端到端验收。',
             '- **已知部分实现**：业务接入中仍缺少规则或状态生产路径的协议，详见限制清单。',
             '- **兜底应答**：客户端实际请求过但没有业务分支，由 `auto_responder` '
             '或通用编码路径补齐必填字段后返回，数据全为默认值。',
             '- **静态引用**：编号只在源码文字中出现（含注释与文档），不等于有业务处理。', '',
             '带 `result` 的兜底应答返回 1，业务数据为空。命中次数取自 `data/gm/protocol_fallback.jsonl`，'
             '因此跨进程重启累计；已实现指令的历史命中不计入当前缺口。', '',
             '## 汇总', '', '| 指标 | 数值 |', '|---|---|',
             f'| CS 协议总数 | {len(index)} |',
             f'| 业务接入 | {len(implemented_ids)} |',
             f'| 已知部分实现（包含在业务接入中） | {len(partial_ids)} |',
             f'| 兜底应答（运行期实测命中） | {len(fallback_ids)} |',
             f'| 兜底应答累计请求次数 | {sum(hits[str(cmd)]["hits"] for cmd in fallback_ids)} |',
             f'| 未被实现也未被请求 | {len(untouched)} |',
             f'| 源码中出现过的协议号 | {len([c for c in referenced if c in {int(k) for k in index}])} |',
             '', '## 业务接入清单', '', '| CS 协议 | 字段 | 标签 | 状态 |', '|---|---|---|---|']
    for cmd in implemented_ids:
        entry = index[str(cmd)]
        status = '部分实现' if cmd in _PARTIAL_PROTOCOLS else '已接入'
        lines.append(f'| {cmd} | {_field_text(entry)} | {_label_text(entry)} | {status} |')
    if not implemented_ids:
        lines.append('| （未登记） | | | |')

    lines += ['', '## 已知部分实现', '', '| CS 协议 | 当前限制 |', '|---|---|']
    lines += [f'| {cmd} | {_PARTIAL_PROTOCOLS[cmd]} |' for cmd in partial_ids]
    if not partial_ids:
        lines.append('| （未登记） | |')

    lines += ['', '## 兜底应答明细', '',
              '这些是当前真实缺口：客户端会发起请求，服务端返回空数据。', '',
              '| CS 协议 | 字段 | 标签 | 命中次数 |', '|---|---|---|---|']
    for cmd in fallback_ids:
        entry = index[str(cmd)]
        lines.append(f'| {cmd} | {_field_text(entry)} | {_label_text(entry)} | '
                     f'{hits[str(cmd)]["hits"]} |')
    if not fallback_ids:
        lines.append('| （未记录到兜底应答） | | | |')

    # 按协议前缀（p39_pb 之类）分组：该前缀就是客户端的模块边界，
    # 比 pb 文件名更容易定位到玩法目录。
    by_prefix = {}
    for cmd in untouched:
        entry = index[str(cmd)]
        prefix = str(entry.get('module', '') or '未知')
        by_prefix.setdefault(prefix, []).append(cmd)
    lines += ['', '## 未被请求也未实现的协议前缀分布', '',
              '这些协议尚无运行期证据，不代表客户端不会请求；分布用于排定补全优先级。',
              '', '| 前缀 | 协议数 | 编号 |', '|---|---|---|']
    for prefix in sorted(by_prefix, key=lambda name: -len(by_prefix[name])):
        cmds = by_prefix[prefix]
        lines.append(f'| {prefix} | {len(cmds)} | {"、".join(str(c) for c in cmds)} |')
    return '\n'.join(lines) + '\n'


def _field_text(entry: dict) -> str:
    """把协议字段列表拼成一行可读文本，标注重复与可选字段。"""
    parts = []
    for field in entry.get('fields', []):
        label = field.get('label') or ''
        parts.append(f"{field['name']}（{label}）" if label else str(field['name']))
    return '、'.join(parts) or '（无字段）'


def _label_text(entry: dict) -> str:
    """汇总协议各字段的 required/repeated/optional 标签计数。"""
    counts: Counter = Counter(field.get('label') or '未标注' for field in entry.get('fields', []))
    return '、'.join(f'{label} {counts[label]}' for label in sorted(counts)) or '（无字段）'


def write_report(path=DEFAULT_REPORT_PATH, map_path=DEFAULT_MAP_PATH):
    """把覆盖报告写入磁盘并返回实际路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(build_report(map_path), encoding='utf-8')
    return target
