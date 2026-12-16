"""Read-only triage of RETURN. No cargo name, source identifier or release decision in aggregates."""
from collections import Counter, defaultdict
from fractions import Fraction
import re
from unicodedata import normalize

from experiments.linyi_cargo_fit.coding import FAMILIES, REVIEW


_GROUPS = {
    "GENERIC": "沿用宽泛品名标记，补实际品类和包装。",
    "SPECIAL": "原有设备、线缆或能源信号，先核专门处理条件。",
    "BULK_BAG": "大袋词，核实空满、逐包重量、承载器和变形。",
    "PALLET_WORD": "托字线索，先区分商品、原托和配套部件。",
    "CASE_WORD": "箱字线索，可能是箱类商品，未证明有规则外箱。",
    "OTHER_BAG": "其余包袋词，可能指商品、包装材料或工艺。",
    "REMAINDER": "未分明，补采实际搬运单元，不能默认散装。",
}
_HINTS = {
    "COMPACT": "五金工具等，核尺寸、尖锐边和单件重量。",
    "TEXTILE": "织物服饰等，核包装、压缩变形及可抓取面。",
    "CASE": "日用文教等干品，核独立外包装、刚性和封口。",
    "SHAPE": "设备或显著形态线索，核外廓、支点和专具。",
    "AMBIGUOUS": "泛称、混称或包装商品歧义，先核实际货物。",
    "OTHER": "无足够的正面形态线索，补采。",
}
_RISK = {
    "FOOD_COLD": "核食用范围、鲜冷和温控。名称也可能指原料、器皿或设备。",
    "LIQUID": "核内容物、密封及防倾倒。空容器、配件也可能命中。",
    "FRAGILE": "核易损、朝向和抗压，包括太阳能管。部件或仿制材质也可能命中。",
    "CHEMICAL": "核喷雾、化学品、压力及申报。喷具或空瓶也可能命中。",
    "POWER": "核动力、电气、残余能源与固定方式。无源配件也可能命中。",
    "BULK_BAG": "核大袋或疑似超限袋包。空袋、登记件与搬运包不对应也可能命中。",
    "MISSING": "无可用名称，须补原始申报。",
}
_BASE = dict(REVIEW)
_PATTERNS = {
    "FOOD_COLD": (_BASE["FRESH"], _BASE["FOOD"], r"鲜|冻|蔬果|粮食|米面|果蔬|肉类|水产|奶制品|鸡蛋|食材|食盐|面条|速食|糕点|果汁|饮用|海产|调味|冷饮"),
    "LIQUID": (_BASE["FLUID"], r"油|酒水|汽水|洗洁精|醋|水剂|果汁|饮用水|洗涤剂|乳胶|冷媒"),
    "FRAGILE": (_BASE["FRAGILE"], _BASE["BOTTLE"], r"太阳能|真空管|集热管|卫浴|陶|瓷|灯|镜|屏|电视|易损|禁压|花盆|台盆|面盆|岩板|水晶|石英|杯|瓦|砖"),
    "CHEMICAL": (_BASE["CONTENTS"], r"喷|气雾|杀菌|农资|酸|碱|药|漆|胶粘|粘合|密封胶|乳胶|化学|溶剂|清洁剂|涂层剂|灭火器|油墨|气体|钢瓶|燃料|冷媒|洗衣粉"),
    "POWER": (r"电|蓄能|储能|逆变|UPS|动力|发动机|柴油机|汽油机|压缩机|水泵|空压机|冰箱|冰柜|空调|洗衣机|摩托|叉车|拖拉机|机床|风扇|洗车机|焊机|切割机|台钻|锂",),
}
_SPECIAL = {"VEHICLE_OR_POWERED_EQUIPMENT", "CABLE_OR_REEL", "POTENTIAL_ENERGY_EQUIPMENT"}
_BULK = re.compile("吨包|吨袋|集装袋")
_BAG_LIMIT_G = 80_000  # LY-WH FORM-CARRIER-1 BAG assumption only.
_PACKAGING = re.compile("箱|托|盒|袋|包|筐|笼|木架|捆|空桶|瓶子|卡板|栈板|周转器具")
_SHAPE = re.compile("板|管|杆|轴|卷|网|轮|线材|线缆|电缆|长条|钢筋|型材|盘具|设备|机械|家具|门窗|货架|机$|车$|桶|罐")
_COMPACT = re.compile("五金|工具|螺丝|螺母|螺栓|螺钉|扳手|钳子|锁具|扣件|合页|紧固件|锤子")
_TEXTILE = re.compile("服装|手套|劳保|鞋|袜|衣服|床单|棉被|毛巾|被子|布料|纺织|窗帘|被褥|毛毯|床品|帽子|"
                      "布|口罩|服饰|棉衣|工作服|棉纱|棉布|无纺布|篷布|牛仔裤|袜子|鞋子|棉鞋|纺织品|劳保用品|"
                      "床上用品|服装鞋帽|鞋垫|大衣|衬衣|睡衣|内衣|裤子|雨衣|帆布|毛衣|外套|围裙|织带|雨布|纱布|遮阳布")
_DRY = re.compile("玩具|文具|书籍|图书|课本|刷子|纸巾|卫生纸|纸品|塑料制品|拖鞋|餐巾纸|书|书本|文教用品|"
                   "学生用品|文体用品|作业本|本子|毛刷|鞋刷|纸制品|彩笔|抽纸|笔|笔芯|纽扣|扑克|扑克牌|"
                   "砂纸|刷|文具用品|资料|书刊|纸张")


def _group(b, name):
    if b["reason"] != "UNRESOLVED":
        return "OUTSIDE"
    if b["generic"]:
        return "GENERIC"
    if _SPECIAL.intersection(b["signals"]):
        return "SPECIAL"
    if _BULK.search(name):
        return "BULK_BAG"
    for pattern, group in (("托", "PALLET_WORD"), ("箱", "CASE_WORD"), ("包|袋", "OTHER_BAG")):
        if re.search(pattern, name):
            return group
    return "REMAINDER"


def _hint(b, name):
    if (not name or b["generic"] or _PACKAGING.search(name) or re.search(r"[、,;+/|]", name)
            or name in {"塑料", "装具", "件", "杂品", "用品", "货品", "百货", "材料", "配件"}):
        return "AMBIGUOUS"
    if _SPECIAL.intersection(b["signals"]) or _SHAPE.search(name):
        return "SHAPE"
    for pattern, hint in ((_COMPACT, "COMPACT"), (_TEXTILE, "TEXTILE"), (_DRY, "CASE")):
        if pattern.fullmatch(name):
            return hint
    return "OTHER"


def _risks(b, name):
    result = [key for key, patterns in _PATTERNS.items() if any(re.search(p, name) for p in patterns)]
    if _BULK.search(name) or (b["hint"] == "BAG" and b["weightG"] > _BAG_LIMIT_G * b["pieces"]):
        result.append("BULK_BAG")
    if not name:
        result.append("MISSING")
    return result


def _risk_counts(items):
    items = list(items)
    flags = Counter(flag for item in items for flag in item["redFlags"])
    return dict(n=len(items), hard=sum(v["hard"] for v in items), generic=sum(v["generic"] for v in items),
                hardAndGeneric=sum(v["hard"] and v["generic"] for v in items),
                anyRed=sum(bool(v["redFlags"]) for v in items),
                newOnly=sum(bool(v["redFlags"]) and not v["hard"] and not v["generic"] for v in items),
                union=sum(v["hard"] or v["generic"] or bool(v["redFlags"]) for v in items),
                counts={key: flags[key] for key in _RISK}, overlap=True)


def _ambiguity(pairs):
    volumes, singles, words, families = (defaultdict(set) for _ in range(4))
    frequency, quantities = Counter(), Counter()
    for b, name in pairs:
        qty = (b["pieces"], b["weightG"], b["declaredMm3"])
        frequency[name] += 1
        quantities[qty] += 1
        volumes[name].add(Fraction(qty[2], qty[0]))
        if qty[0] == 1:
            singles[name].add(qty[2])
        words[qty].add(name)
        families[qty].add(next((f for f, rx in FAMILIES if re.search(rx, name)), None))
    return dict(distinctNames=len(frequency), repeatedNames=sum(v > 1 for v in frequency.values()),
                repeatedTickets=sum(v for v in frequency.values() if v > 1),
                variedVolumeNames=sum(len(v) > 1 for v in volumes.values()),
                variedVolumeTickets=sum(frequency[k] for k, v in volumes.items() if len(v) > 1),
                variedSinglePieceNames=sum(len(v) > 1 for v in singles.values()),
                sameQuantitiesDifferentNames=sum(quantities[q] for q, v in words.items() if len(v) > 1),
                sameQuantitiesDifferentFamilies=sum(quantities[q] for q, v in families.items() if len(v) > 1),
                twoCharacterNamesTickets=sum(len(n) == 2 for _, n in pairs),
                bulkOverAssumedBagLimit=sum(bool(_BULK.search(n)) and b["weightG"] > _BAG_LIMIT_G * b["pieces"]
                                           for b, n in pairs),
                explicitLooseWords=sum(bool(re.search("散件|裸装|散装|散货|零担|散包|散料", n)) for _, n in pairs),
                standardContainerWords=sum(bool(re.search("箱装|装箱|周转箱|标准箱|周转筐|货笼|周转笼", n)) for _, n in pairs),
                caseProductWords=sum(bool(re.search("机箱|工具箱|配电箱|电箱|箱包|车箱|货箱|水箱|信箱|音箱|风箱|行李箱|电表箱|烤箱", n))
                                     for _, n in pairs),
                dimensionPairs=sum(bool(re.search(r"\d+[X*×]\d+", n)) for _, n in pairs))


def inspect_names(names, cohort):
    """Accept an exact one-to-one F11 join. Only by_id contains research keys."""
    if len(names) != len(cohort) or set(names) != {b["id"] for b in cohort}:
        raise ValueError("货名与研究票键须一一对应")
    by_id, unresolved = {}, []
    groups = {g: dict(n=0, pieces=0, weightG=0, declaredMm3=0, singlePiece=0) for g in _GROUPS}
    for b in cohort:
        if any(type(b[k]) is not int or b[k] <= 0 for k in ("pieces", "weightG", "declaredMm3")):
            raise ValueError("登记件数、克及立方毫米须为正整数")
        value = names[b["id"]]
        name = "".join(normalize("NFKC", value).split()).upper() if isinstance(value, str) else ""
        group = _group(b, name)
        by_id[b["id"]] = dict(group=group, redFlags=_risks(b, name), hint=_hint(b, name),
                              hard=b["hard"], generic=b["generic"])
        if group != "OUTSIDE":
            unresolved.append((b, name))
            stats = groups[group]
            stats["n"] += 1
            stats["singlePiece"] += b["pieces"] == 1
            for key in ("pieces", "weightG", "declaredMm3"):
                stats[key] += b[key]
    subset = [by_id[b["id"]] for b, _ in unresolved]
    hints = Counter(v["hint"] for v in by_id.values())
    subhints = Counter(v["hint"] for v in subset)
    public = dict(n=len(cohort), unresolved=len(subset), groups=groups, ambiguity=_ambiguity(unresolved),
                  risk=_risk_counts(by_id.values()), unresolvedRisk=_risk_counts(subset),
                  hints={k: hints[k] for k in _HINTS}, unresolvedHints={k: subhints[k] for k in _HINTS},
                  groupDefinitions=dict(_GROUPS), riskDefinitions=dict(_RISK), hintDefinitions=dict(_HINTS),
                  physicalRelease=False, actualCargoVerification=None,
                  limits="仅作人工核实分流。件均量是票总量与登记件数之比。品名、品类、风险词和未命中均不能证明实物、包装或适运性。")
    return public, by_id
