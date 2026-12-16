"""LY-SVC C1 受控输入的内存视图。票、件、动作和关联键只可留在受控目录。

申报量来自上一版已核对的 F11 列 K:M。原名不进入本视图，名称线索取自
keys.json。逐件分摊、尺寸、装具、载荷和时间均为工程假设。None 表示未知。
CHECK 留置作为原未发分母，GENERIC 只改变旧契约允许的补证假设。
"""
from copy import deepcopy
from math import prod

from experiments.linyi_operations import footprint, intake_audit
from experiments.linyi_service import box_cycles, cargo as c1, motion_check, unit_check


# 指向外部专项评估的原因。没有外部承运商或交付证据。其余留置默认阻断。
_EXTERNAL = {"SHAPE", "FORM_LIMIT", "HEAVY", "OVERSIZE", "WHOLE",
             "GROUP", "HANDLING", "FILM", "STOCK"}
_IDENTITY = ("id", "lane", "stop", "pieces", "weightG", "declaredMm3",
             "flags", "generic", "intakeN", "scans", "hard", "side")
_CLUES = ("group", "redFlags", "hint", "hard", "generic", "ref", "oldKind",
          "oldReason", "oldSignals", "oldRoute", "oldHint")


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _step(owner, op, seconds, roles):
    _need(type(seconds) is int and seconds > 0, "作业秒数错误")
    labels = roles.split()
    return dict(owner=owner, op=op, seconds=seconds,
                resources=[r.rstrip("+") for r in labels],
                retain=[r[:-1] for r in labels if r.endswith("+")])


def _intake(b, flow, params):
    batch = flow["batch"]
    n = max(c1.div_up(b["pieces"], batch["pieces"]),
            c1.div_up(b["weightG"], batch["kg"] * 1000),
            c1.div_up(b["declaredMm3"], batch["m3"] * 10**9))
    _need(type(b["intakeN"]) is int and n == b["intakeN"], "收货批次不符")
    amounts = (1, n, b["pieces"], len(b["units"]))
    steps = ["UNLOAD", "SCAN"]
    if b["kind"] != "AUTO":
        steps.append("REVIEW")
    if b["kind"] == "HOLD" or b["reentry"]:
        steps += ["PUT", "EXAM"]
        steps += ["REPACK", "REJOIN"] if b["reentry"] else ["HANDOFF"]
    else:
        steps.append("FEEDIN")
    roles = intake_audit._ROLES
    if b["hard"]:
        roles = {**roles, **intake_audit._ISO}
    fixed = {"SCAN": params["scanS"], "REVIEW": params["reviewS"]}
    for op in steps:
        seconds = fixed.get(op)
        if seconds is None:
            seconds = sum(x * y for x, y in zip(flow["times"][op], amounts, strict=True))
        yield _step(b["id"], op, seconds, roles[op])


def _work(b, payload):
    """按具串行累计直接工时。齐货不等待 AGV 空返。跨票空托补给由全局时序决定。"""
    intake = list(_intake(b, payload["flow"], payload["params"]))
    prep, returns = [], []
    for u in b["units"]:
        if b["kind"] == "NEW":
            accessory = motion_check._BIND[u["carrier"]]
            steps = (("GAUGE", "BENCH+ GAUGE HAND"), ("BUILD", "BENCH+ PACKBOT"),
                     ("BIND", "BENCH+ " + accessory), ("DOLLY", "BENCH DOLLY"))
        elif b["kind"] == "FORM":
            steps = motion_check._FORM
        else:
            steps = motion_check._AUTO
            returns.append(_step(u["id"], "RETURN", u["times"]["RETURN"], "AGV"))
        prep.extend(_step(u["id"], op, u["times"][op], roles) for op, roles in steps)

    people = set(payload["warehouse"]["people"])

    def labor(recipe):
        return sum(r["seconds"] * len(people.intersection(r["resources"])) for r in recipe)

    return dict(intake_recipe=intake, recipe=prep, return_recipe=returns,
                intakeTimes={r["op"]: r["seconds"] for r in intake},
                intake_s=sum(r["seconds"] for r in intake), intake_people_s=labor(intake),
                prep_s=sum(r["seconds"] for r in prep), prep_people_s=labor(prep))


def load_cycles(unit, x_mm):
    """按最终放置位置计算对位、交接、装车往返时长。无目的地卸货实测。"""
    _need(type(x_mm) is int and x_mm >= 0, "位置须为非负整数毫米")
    times = unit["times"]
    prefix = "FORM_" if "FORM_LOAD" in times else ""
    base = 64 if unit["carrier"] == "LOOSE" else times[prefix + "LOAD"]
    present, position = times[prefix + "PRESENT"], times["POSITION"]
    _need(all(type(x) is int and x > 0 for x in (position, present, base)), "装车时间错误")
    center = x_mm + (unit["mm"][0] + 1) // 2
    return [dict(first=i, last=j, bottomMm=z, topMm=top, positionS=position,
                 presentS=present, loadS=base + 3 * c1.div_up(center, 1000))
            for i, j, z, top in box_cycles.plan(unit)]


def _article(b):
    """货件与外层装具分开。仅 SKID 有明确同列上压克数。"""
    u = b["units"][0] if b["units"] else None
    carrier = u["carrier"] if u else None
    spec = footprint._SPECS.get(carrier)
    rule = c1.RULE
    layers = {"SKID": rule["pallet"]["layers"], "LOOSE": rule["loose"]["layers"],
              "TOTE": rule["tote"]["layers"]}.get(carrier, 1 if u else None)
    return dict(
        carrier=carrier, fixture=u.get("fixture", carrier) if u else None,
        shape=spec["shape"] if spec else ("BOX" if u else None),
        mm=u["articleMm"] if u else None, orientation="FIXED_XYZ" if u else None,
        stack={"TOTE": "CLOSED_TOTES", "LOOSE": "SEALED_BOX_COLUMN",
               "SKID": "GRID_BOTTOM_UP"}.get(carrier, "ONE_LAYER" if u else None),
        maxLayers=layers, crossUnitStack=False, crossTicketStack=False,
        # 周转箱经闭盖本体承载。散件仅有限层数、单件及列重假设，无纸箱强度证据。
        directTopProhibited=carrier not in ("SKID", "LOOSE") if u else None,
        maxTopLoadG=rule["pallet"]["topLoadG"] if carrier == "SKID" else None,
        maxColumnG=rule["loose"]["maxColumnG"] if carrier == "LOOSE" else None,
        measuredMm=None, measuredTopLimitG=None, destinationUnloadS=None,
        proof=u["proof"] if u else None, actualRelease=False,
    )


def iter_pieces(b):
    """逐件保留整数余量。无具时只分摊申报量，缺失的尺寸和上压不补零。"""
    n = b["pieces"]
    grams, extra_g = divmod(b["weightG"], n)
    volume, extra_v = divmod(b["declaredMm3"], n)
    for u in b["units"] or [None]:
        first, last = (u["first"], u["last"]) if u else (1, n)
        capacity = prod(u["grid"][:2]) if u and "grid" in u else last - first + 1
        for i in range(first, last + 1):
            layer, slot = divmod(i - first, capacity)
            above = None
            if u:
                above = 0
                if u["carrier"] in ("LOOSE", "SKID"):
                    above = sum(grams + (j <= extra_g) for j in range(i + capacity, last + 1, capacity))
            yield dict(ticket=b["id"], piece=i, weightG=grams + (i <= extra_g),
                       declaredMm3=volume + (i <= extra_v), unit=u["id"] if u else None,
                       carrier=u["carrier"] if u else None, articleMm=u["articleMm"] if u else None,
                       slot=slot + 1 if u else None,
                       layer=layer + 1 if u else None, directTopLoadG=above)


def _verify_units(b, tag, vehicle):
    unit_check.check_bill(b, vehicle, c1.RULE)
    if b["kind"] == "FORM":
        _need(b["units"][0]["carrier"] == tag["oldHint"], "专具线索错误")
        audit, _ = footprint.review([dict(b, route="FORM", hint=tag["oldHint"])])
        _need(audit["passedUnits"] == len(b["units"]), "特殊件专具不符")
    for seq, u in enumerate(b["units"], 1):
        _need(u["id"] == f"{b['id']}.{seq}" and u["articleMm"] == b["article"]["mm"],
              "装具编号或件型不一致")
        if b["kind"] == "FORM":
            # C1 继承 LY-OPS 缩底架和面积计重，不能用未缩小的原始底架皮重替换。
            _need(u["fixture"] == footprint._SPECS[u["carrier"]]["carrier"]
                  and u["proof"] == "HYPOTHETICAL_FIXTURE", "专具型号或证据错误")
        elif b["kind"] == "AUTO":
            x, y, z = u["articleMm"]
            _need(u["carrier"] == "PALLET" and u["mm"] == [1200, 1000, z + 150]
                  and u["tareG"] == 27000 and (1200 // x) * (1000 // y) >= u["pieces"]
                  and min(u["staticMarginMm"], u["stagedMarginMm"]) > 0, "自动线单层托盘错误")
        load_cycles(u, 0)
        for source, target in (("weightG", "netG"), ("declaredMm3", "declaredMm3")):
            share = box_cycles.apportion(b[source], b["pieces"], u["first"], u["last"])
            _need(share == u[target], "件序分摊与装具不符")
        _need(prod(u["articleMm"]) * u["pieces"] >= u["declaredMm3"], "货件容积不足")


def _route(b, tag, branch, vehicle):
    _need(b["side"] == tag["side"] and b["generic"] == tag["generic"]
          and all(type(b[k]) is bool for k in ("hard", "generic", "reentry")), "分组或标志错误")
    _need(type(tag["redFlags"]) is list and type(tag["oldSignals"]) is list
          and type(tag["hard"]) is bool, "缺失风险依据")
    _need(b["generic"] == bool(intake_audit._GENERIC.intersection(tag["oldSignals"])),
          "宽泛名与旧标志不符")
    risk = bool(b["flags"] or tag["hard"] or tag["redFlags"]
                or intake_audit._HARD.intersection(tag["oldSignals"]))
    _need(b["hard"] == risk, "隔离标志与风险不符")
    # 基于同一份 keys 重新应用原有准入门槛，不能直接信任分支内的装具。
    legacy = dict(b, hard=tag["hard"], reason=tag["oldReason"])
    reason = c1.gate(legacy, tag, tag["ref"], branch)
    if reason is None and tag["oldReason"] == "UNRESOLVED":
        expected, _ = c1.version(legacy, tag, tag["ref"], b["side"], branch, vehicle)
        _need(all(b[k] == v for k, v in expected.items()), "条件复量与旧版规则不符")
        reason = expected["reason"]
    elif reason is None:
        _need(b["kind"] == tag["oldKind"] and b["kind"] in ("AUTO", "FORM")
              and (b["kind"] != "AUTO" or not b["reentry"]), "旧作业线不符")
    _need(b["reason"] == reason and (b["kind"] == "HOLD") == (reason is not None),
          "准入原因或状态不符")
    if reason:
        _need(not b["reentry"] and not b["units"], "留置票不得回线或发运")
        return "EXTERNAL" if reason in _EXTERNAL else "BLOCKED"
    _need(not risk and b["units"], "风险货或无具货进入承运线")
    return "SPECIAL" if b["kind"] == "FORM" else "ORDINARY"


def build(payload, keys, branch="check"):
    """返回按票索引的独立视图。调用方负责封存来源哈希、核对整批规模。"""
    _need(branch in ("check", "generic") and payload["version"] == "LY-SVC-1.0"
          and all(payload[k] is False for k in ("production", "realRelease", "optimization")),
          "输入版本或研究范围错误")
    baseline, selected = (payload["variants"][name] for name in ("check", branch))
    _need(len(baseline) == len(selected) == len(keys) > 0, "票据数量不符")
    result = {}
    for base, source in zip(baseline, selected, strict=True):
        key = base["id"]
        _need(key in keys and key not in result and all(base[k] == source[k] for k in _IDENTITY),
              "票键对应或申报数据错误")
        tag = keys[key]
        if source != base:
            _need(base["reason"] == "GENERIC" and base["kind"] == "HOLD" and not base["units"]
                  and tag["group"] == "GENERIC" and tag["oldReason"] == "UNRESOLVED",
                  "超出宽泛名补证范围")
        b = deepcopy(source)
        path = _route(b, tag, branch, payload["vehicle"])
        b.update(path=path, article=_article(b), checkUnsent=base["kind"] == "HOLD",
                 checkReason=base["reason"], clues={k: deepcopy(tag[k]) for k in _CLUES},
                 provenance=dict(branch="inputs.json/variants/" + branch, clues="keys.json",
                                 declaration="F11:K-M", scans="ESTIMATE_101",
                                 pieces="INTEGER_EQUAL_SHARE_FIRST_REMAINDER",
                                 profile="C1_CONDITIONAL" if b["units"] else None,
                                 times="C1_ENGINEERING_SECONDS"))
        _verify_units(b, tag, payload["vehicle"])
        b.update(_work(b, payload))
        result[key] = b
    return result
