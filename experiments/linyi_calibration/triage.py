"""冻结 F11 票的补充筛查。货名仅在内存中参与匹配，输出不含原文。

hold 是禁止进入自营候选的充分条件。未命中仍须通过货形、装具和业务检查。
同票可有多个风险线索，family 仅用于互斥计数，evidence 保留交叉。
"""
from collections import Counter
import re
from unicodedata import normalize

from experiments.linyi_continuous.fleet import ENTERPRISE, INVENTORY, INVENTORY_HASH
from experiments.linyi_operations.semantics import _read_names
from experiments.linyi_warehouse.batch import canonical, digest, read


# RUN_20261215_155152_inputs。分别锁定行索引和按票键投影的原始准入依据。
_INDEX_HASH = "db87cf8c1f365ca65db85e5c47ce35533b793067788c34a861d043d4e2a79815"
_PROJECTION_HASH = "c4ff9d8bcbd9b1a32d6eb6568d562c3fefbb1f98c0af9b34a4c84394be88b87b"
_KEYS = ("hard", "send", "path", "generic", "flags", "clues")
_PATHS = ("ORDINARY", "SPECIAL", "EXTERNAL", "BLOCKED")
_FORMS = ("BAG", "DRUM", "COIL", "LONG", "PANEL", "ODD")
_HINTS = ("SHAPE", "COMPACT", "TEXTILE", "CASE", "OTHER")

# 依次确定展示主类。保守匹配会同时拦下部分器具、空包装及配件。
_FRUIT = (
    r"水果|鲜果|蔬果|果蔬|苹果|芒果|火龙果|百香果|瓜|桃|梨|香蕉|葡萄|提子|柑|桔|橘|橙|柚|山楂|樱桃|"
    r"草莓|蓝莓|荔枝|榴莲|菠萝|龙眼|椰|枣|莲雾|李子|杏|车厘子|甘蔗|桂圆|石榴|柿|杨梅|桑葚|枇杷|西梅"
)
_VETO = {
    "PERISHABLE": (
        _FRUIT + r"|鲜|冻|冷链|冷藏|冷库|保冷|温控|恒温|易腐|活体|苗木|种苗|树苗|花卉|蔬|菜|果|榨汁|"
        r"肉|鱼|虾|蟹|禽|蛋|鸭|血|芽|牛奶|羊奶|水产|海产|菌菇"
    ),
    "FOOD": (
        r"食|粮|饮|酒|茶|蜜|糖|奶|肠|汤|香精|调味|盐|干货|饲料|米面|面粉|大米|麦|豆|油脂|"
        r"香料|酱|添加剂|糕|土特产|咖啡|调料|面条|饼|乡味|火腿|火锅|粽子|零嘴|坚果"
    ),
    "FRAGILE": (
        r"玻璃|琉璃|瓷|陶|光伏|太阳能|灯|易损|易碎|易破|碗|瓶|镜|屏|禁压|勿压|怕压|不可堆叠|"
        r"轻放|石材|岩板|石板|大理石|花岗岩|瓦|水晶|玉器|餐具|工艺品|砖|洁具|卫浴|杯|花盆|马桶"
    ),
    "CHEMICAL": (
        r"化学|化工|粉|消毒|漆|剂|气瓶|气罐|气体|气雾|氧|焊|化妆|香精|干燥|沥青|胶(?!带|皮|管|垫|鞋)|"
        r"颜料|粘合|化肥|肥料|农资|硫|药|膏|清洗|润滑|清洁|消防|自救|灭火|冷却|杀虫|丁基|易燃|易爆|"
        r"压力容器|爆竹|烟花|酸|碱|树脂|气溶|冷媒|腐蚀|喷雾|毒|危化|日化|溶剂|水处理|油墨|涂料"
    ),
    "LIQUID": r"液|瓶装|水剂|酒|油|浆|水$|乳|溶|防冻|清洁|洗发|罐装|渗漏|防漏|勿倒置|不得倒置",
    "ENERGY": (
        r"电|锂|能源|储能|UPS|马达|叉车|变压|逆变|动力|风扇|风筒|鼓风|开关|燃|气动|发动|空压|泵|"
        r"启动|起动|冰箱|空调|压缩|烤箱|机$|机组|设备|机械|农机|洗衣|洗车|喷|点火|焊|灶|炉|插座"
    ),
    "SPECIAL": (
        r"特种|钢瓶|气缸|吨|大型|吊装|起吊|吊车|千斤|叉车|举升|牵引|高压|危险|农用|车辆|车架|"
        r"挖掘|耕|点播|播种|还田|粪|线缆|盘具|绞盘|车$|刀|剪|镰|斧|锯|枪|磁|尖锐|钻头|医用|医疗"
    ),
}
_PRIOR = {
    "PERISHABLE": {"FRESH"},
    "FOOD": {"FOOD", "FOOD_COLD"},
    "FRAGILE": {"FRAGILE", "BOTTLE"},
    "CHEMICAL": {"CONTENTS", "CHEMICAL"},
    "LIQUID": {"FLUID", "LIQUID", "OIL_CONTAINER_CONTENTS"},
    "ENERGY": {"POWER", "ENERGY_STORAGE", "HOUSEHOLD_APPLIANCE", "POTENTIAL_ENERGY_EQUIPMENT"},
    "SPECIAL": {"BULK_BAG", "PANEL_VEHICLE_MISMATCH", "VEHICLE_OR_POWERED_EQUIPMENT", "CABLE_OR_REEL"},
}
_FAMILIES = (*_VETO, "LEGACY_HOLD", "GENERIC", "AMBIGUOUS", *_FORMS, *_HINTS)
_SHAPE = re.compile(r"桌|椅|柜|架|梯|沙发|床|门|窗|筒|罐|桶|缸|网|栏|轴|耙|铲|伞|杆|帐篷|撬棍|吊钩|钢材")


def _source(templates, index):
    projection = {q["id"]: {field: q[field] for field in _KEYS} for q in templates}
    if (len(templates) != len(projection) or projection.keys() != index.keys()
            or canonical(index) != _INDEX_HASH or canonical(projection) != _PROJECTION_HASH):
        raise ValueError("冻结行索引或准入依据不符")
    if digest(INVENTORY) != INVENTORY_HASH:
        raise ValueError("企业资料清单不符")
    spec, = (s for s in read(INVENTORY) if s["source"] == "F11")
    path = (ENTERPRISE / spec["file"]).resolve()
    if (not path.is_relative_to(ENTERPRISE.resolve()) or digest(path) != spec["sha256"]
            or any(v["source"] != "F11" or v["source_sha256"] != spec["sha256"] for v in index.values())):
        raise ValueError("F11 来源不符")
    refs = {k: dict(ticket=k, row=v["row"], sheet=spec["sheet"]) for k, v in index.items()}
    return _read_names(path, refs)


def _classify_one(q, value):
    tag = q["clues"]
    text = normalize("NFKC", value).upper() if isinstance(value, str) else ""
    name = re.sub(r"[\W_]+", "", text)
    prior = set(q["flags"] + tag["redFlags"] + tag["oldSignals"])
    risks = [f for f, pattern in _VETO.items() if prior & _PRIOR[f] or re.search(pattern, name)]
    if not name or prior & {"NAME_MISSING", "MISSING"}:
        risks.append("MISSING")
    if re.search(_FRUIT, name):
        risks.append("FRUIT_TERM")
    if "玻璃" in name:
        risks.append("GLASS_TERM")
    if "BOTTLE" in prior or re.search("玻璃.*[瓶罐]|[瓶罐].*玻璃", name):
        risks.append("GLASS_CONTAINER")
    old = q["hard"]
    hold = old or bool(risks)
    hint, form = tag["hint"], tag["oldHint"]
    if hold:
        family = risks[0] if risks and risks[0] in _VETO else "LEGACY_HOLD"
        reason = "PRIOR_ISOLATION" if old else "ADDED_RISK"
    elif q["generic"]:
        family, reason = "GENERIC", "IDENTITY_REQUIRED"
    elif form in _FORMS:
        family, reason = form, "FIXTURE_REVIEW"
    elif hint == "AMBIGUOUS" or form in ("CASE_HINT", "PALLET_HINT"):
        family, reason = "AMBIGUOUS", "CONTENTS_AND_PACKAGING_REQUIRED"
    elif hint == "SHAPE" or _SHAPE.search(name):
        family, reason = "SHAPE", "SUPPORT_AND_SECUREMENT_REQUIRED"
    else:
        family = hint if hint in _HINTS else "OTHER"
        reason = "PHYSICAL_EVIDENCE_REQUIRED"
    evidence = (["PRIOR_ISOLATION"] if old else []) + risks
    if q["generic"]:
        evidence.append("GENERIC")
    if hint in ("AMBIGUOUS", *_HINTS):
        evidence.append(hint)
    if form in (*_FORMS, "CASE_HINT", "PALLET_HINT"):
        evidence.append(form)
    if family not in evidence:
        evidence.append(family)
    return dict(hold=hold, family=family, reason=reason, evidence=evidence)


def _screen(templates, names):
    if not templates or len(templates) != len(names) or {q["id"] for q in templates} != names.keys():
        raise ValueError("票与线索未一一对应")
    private = {q["id"]: _classify_one(q, names[q["id"]]) for q in templates}

    def counts(rows):
        paths = Counter(q["path"] for q in rows)
        held = [q for q in rows if private[q["id"]]["hold"]]
        old = sum(q["hard"] for q in rows)
        return dict(n=len(rows), oldHard=old, newHold=len(held)-old, hold=len(held),
                    oldSend=sum(q["send"] for q in rows), oldSendNowHeld=sum(q["send"] for q in held),
                    oldPath={p: paths[p] for p in _PATHS})

    families = {f: counts([q for q in templates if private[q["id"]]["family"] == f]) for f in _FAMILIES}
    signals = {s: counts([q for q in templates if s in private[q["id"]]["evidence"]])
               for s in (*_VETO, "MISSING", "FRUIT_TERM", "GLASS_TERM", "GLASS_CONTAINER", "GENERIC", "AMBIGUOUS")}
    public = dict(**counts(templates), byFamily=families, bySignal=signals, signalsOverlap=True,
                  physicalRelease=False, verifiedHandoffs=None,
                  blindSpots=[
                      "品名词典仅作保守拦截。可能漏检简称、别名、错字、混装和未申报内容，也可能拦下配件或空容器。",
                      "多项命中按风险词典顺序列主类。分项含交叉，未命中不代表排除鲜冷、易碎或其他风险。",
                      "缺逐件实测、内容物、温控、残余能源、密封、防损、承压与系固证据。补形不能解除隔离。",
                      "宽泛名和包装词无法确认货物或实物包装。原专具仍受货形复核与装具筛选约束。",
                      "隔离仅转专项核实，未取得外部接收、交付或实际安全放行证据。",
                  ])
    return private, public


def classify(templates, index):
    """按冻结票键返回受控分流字典及可公开的聚合交叉表。"""
    return _screen(templates, _source(templates, index))
