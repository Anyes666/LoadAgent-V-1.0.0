"""Deterministic text clues. Never use product names as measured packaging or a safety decision."""
from __future__ import annotations
import re

# Ordered, non-exclusive review flags. Product wording can denote a part, container or the contents.
REVIEW = (
    ("FRESH", r"水果|生鲜|鲜果|冷藏|冷冻|冷链|蔬菜|鲜花|冻品|鲜肉|鲜奶|^(苹果|梨|桃|香蕉|樱桃|葡萄|西瓜|草莓|蓝莓|橙子)$"),
    ("BOTTLE", r"玻璃瓶|玻璃酒瓶|玻璃罐"),
    ("CONTENTS", r"电池|电瓶|锂电|农药|肥料|农肥|化肥|兽药|化工|焊剂|药品|消毒|油漆|涂料|稀料|胶水|^胶$|树脂|气瓶|清洗剂|杀虫|酒精|气罐|日化|^药$|喷雾|充电宝"),
    ("FLUID", r"液|机油|润滑油|食用油|油脂|齿轮油|^油$|^水$|瓶装|饮料|白酒|啤酒|洗涤|洗发|纯净水|矿泉水"),
    ("FRAGILE", r"玻璃|陶瓷|瓷器|易碎|瓷砖|马桶|座便|坐便|餐具|碗|杯子|花瓶|镜子|灯具|灯泡|洁具|石材"),
    ("FOOD", r"食品|零食|饼干|调料|调味|糖果|饮料|糕点|大米|面粉|牛奶|饮品|粮油|食用|肉制品|奶粉|茶叶|干果|饲料|^粮$"),
)
FAMILIES = (
    ("电气与储能线索", r"电池|电瓶|锂电|电器|电缆|电线|电箱|电机|开关|插座|灯|电表|充电|电源|配电"),
    ("农资及化学品线索", r"农药|肥料|农肥|化肥|兽药|化工|消毒|洗车液|机油|油漆|涂料|^胶$|胶水|日化|润滑|树脂|药品|种子"),
    ("食品与农副品线索", r"食品|调料|饮料|干果|粮油|饲料|水果|生鲜|面粉|牛奶|食用|蔬菜|调味|茶叶|饼干"),
    ("包装容器与材料线索", r"袋|纸箱|木箱|纸盒|箱子|包装|胶带|膜|托盘|^托$|桶|泡沫"),
    ("车辆与机械设备线索", r"摩托|汽配|车配|车辆|三轮|电动车|自行车|轮胎|机床|机械|^.{0,4}机$|发动机|水泵|叉车|推车|农机|设备|台车|拖拉机"),
    ("五金工具与建材线索", r"工具|五金|管|板|型材|钢|铝|铁|锁|锤|水表|螺|扳手|玻璃|瓷砖|格栅|建材|门窗|线条|阀|水暖|木材|石材|扣件|丝网|马桶|地砖|卫浴|砖"),
    ("纺织服饰与劳保线索", r"手套|劳保|鞋|袜|服装|衣|口罩|床单|棉被|毛巾|被子|布|纺织|窗帘|被褥|毛毯|床品|帽子"),
    ("日用文教与家居线索", r"玩具|文具|纸|书|刷子|餐具|厨具|杯子|陶瓷|碗|洁具|家具|工艺品|柜|桌|椅|沙发|床|空调|家电|镜子|日用品|洗衣机|冰箱"),
    ("宽泛品名", r"^(百货|配件|零件|装具|杂货|普货|货物|塑料|材料|件|条|商品|样品|杂品|用品|货|其它|其他)$"),
)
SPECIAL = (
    ("PALLET_HINT", r"^(托|整托|木托|托盘|木托盘|塑料托盘|铁托|托子)$"),
    ("CASE_HINT", r"木箱|纸箱|纸盒|^箱子$|^包装箱$|^铁箱$|^箱$|^木架$"),
    ("BAG", r"袋|^包$|^包裹$"),
    ("COIL", r"轮胎|卷材|卷筒|盘管|卷纸|线盘|电缆|^卷$|^膜$|^管卷$"),
    ("DRUM", r"桶|^罐$"),
    ("PANEL", r"门板|板材|^板$|平板|玻璃板|格栅|地板|钢板|床垫"),
    ("LONG", r"型材|钢管|管材|^管$|^管子$|^杆$|^条$|木条|线条|铝材|角钢|槽钢|长条|钢筋|木方"),
    ("ODD", r"^(摩托车|三轮车|电动车|推车|自行车|机械|设备|马桶|空调|洗衣机|冰箱|沙发|梯子|家具|柜子|桌子|椅子|车架|货架|水泵|发动机|电机)$"),
)
FORM_MAP = {"BAG_EQUIVALENT": "BAG", "TIRE_EQUIVALENT": "COIL", "DRUM_EQUIVALENT": "DRUM",
            "FLAT_PANEL_EQUIVALENT": "PANEL", "ELONGATED_EQUIVALENT": "LONG",
            "TOILET_EQUIVALENT": "ODD", "TROLLEY_PACKAGED_EQUIVALENT": "ODD"}
HINTS = {"PALLET_HINT": "带托字样", "CASE_HINT": "箱盒字样", "BAG": "袋包字样", "COIL": "卷胎线索",
         "DRUM": "桶罐字样", "PANEL": "板片线索", "LONG": "长形线索", "ODD": "设备与异形线索",
         "PLAIN": "通用清单", "UNKNOWN": "外形未明"}
RISK = {"FRESH": "生鲜温控核实", "BOTTLE": "玻璃容器核实", "CONTENTS": "品类与申报核实",
        "FLUID": "内容物与密封核实", "FRAGILE": "材质与防损核实", "FOOD": "食品及保存条件核实"}
EVIDENCE_LIMITS = {
    "PALLET_HINT": "托盘商品与带托来货未区分，原托规格与约束未知",
    "CASE_HINT": "空箱商品与实际外包装未区分，材质和封口未知",
    "BAG": "空袋或袋装未区分，变形和承载器缺证",
    "COIL": "直径、轴向、防滚及承载器未知",
    "DRUM": "容器空满、密封和防倾信息缺失",
    "PANEL": "板幅、挠曲和保护方式无记录",
    "LONG": "最长边、支承跨度和转弯净空无记录",
    "ODD": "外廓、偏心和系固点无记录",
    "PLAIN": "干货外箱、可吸附面和单件属性均属假设",
    "UNKNOWN": "仅有登记件数与票总量，搬运件对应关系不明",
}
ROUTES = {
    "SCOPE": "范围外线索待核", "REVIEW": "品类与防损复核", "PACKAGING": "箱托含义待核",
    "FORM": "专用载具评估", "UNRESOLVED": "搬运件未明", "ROUND": "几何精度复核",
    "ENVELOPE": "标准托无法构造", "HANDLING": "抓取条件复核", "FILM": "缠膜行程复核",
    "BALANCE": "静态支承复核", "GROUP": "整票暂存复核", "PRECISION": "坐标口径差异",
    "CONDITIONAL": "双坐标相容",
}


def code(name, cargo):
    family = next((key for key, rx in FAMILIES if re.search(rx, name)), "其余或未归类")
    flags = [key for key, rx in REVIEW if re.search(rx, name)]
    form = next((key for key, rx in SPECIAL if re.search(rx, name)), None)
    if not form and cargo["basis"] == "name_form":
        form = FORM_MAP[cargo["template"]]
    if not form:
        form = "PLAIN" if cargo["basis"] == "generic_list" else "UNKNOWN"
    check = [RISK[f] for f in flags] + [EVIDENCE_LIMITS[form]]
    return dict(family=family, flags=flags, hint=form, check="，".join(check))


def route(evidence, cargo, tests):
    """A paperwork/measurement queue, not a loaded warehouse state."""
    if set(evidence["flags"]) & {"FRESH", "BOTTLE"}:
        return "SCOPE"
    if evidence["flags"]:
        return "REVIEW"
    if evidence["hint"] in ("PALLET_HINT", "CASE_HINT"):
        return "PACKAGING"
    if evidence["hint"] not in ("PLAIN", "UNKNOWN"):
        return "FORM"
    if evidence["hint"] == "UNKNOWN":
        return "UNRESOLVED"
    if cargo["review_rounding"]:
        return "ROUND"
    if not tests["built"]:
        return "ENVELOPE"
    if not tests["mass_ok"] or not tests["face_ok"]:
        return "HANDLING"
    if not tests["film_ok"]:
        return "FILM"
    if not tests["support_ok"]:
        return "BALANCE"
    if not tests["group_ok"]:
        return "GROUP"
    if not tests["precision_ok"]:
        return "PRECISION"
    return "CONDITIONAL"
