"""Conditional packaging accounts for the released LY-ECO-1.0 profiles."""

from math import prod


STRICT_GATES = ("L1", "LM", "B1", "BM", "K", "F")
OTHER_GATES = ("PHYSICAL", "IDENTITY", "STANDARD", "EXPERT", "ISO")
EXPECTED = dict(zip(STRICT_GATES + OTHER_GATES,
                    (36, 35, 29, 90, 6, 1, 172, 189, 82, 327, 432)))
UNIT_COST_FEN = {"LOOSE": 300, "BUNDLE": 500, "SKID": 3500, "FRAME": 3500}
PLANS = {
    "L1": "保留原箱，核实单件搬运和加固后比较免加托方案",
    "LM": "保留原箱，按整票核实逐件搬运和票内组合",
    "B1": "保留原箱，核实单件组合包装的必要性",
    "BM": "保留原箱，核实多件归集、组合包装和加固",
    "K": "保留原载具，核实底托、叉举和加固条件",
    "F": "保留原载具，核实专用底座、吊装和加固条件",
    "PHYSICAL": "保留原包装并补测尺寸、承压和加固",
    "IDENTITY": "保留原包装，核对货物身份及申报",
    "STANDARD": "保留原包装，补验内件和包装条件",
    "EXPERT": "保留原包装或专具，交专项复核",
    "ISO": "隔离待核，按风险分类处置",
}
CLUES = {
    "palletHint": {"PALLET_HINT"},
    "caseHint": {"CASE", "CASE_HINT"},
    "fragileHint": {"FRAGILE", "GLASS_TERM", "GLASS_CONTAINER"},
}
MODEL_FIELDS = ("units", "tareG", "addMm3", "modelPackFen", "topProhibited",
                "stackCandidate", "stackedWithinUnit")


def require(condition, j, field):
    if not condition:
        raise ValueError(f"包装证据校验失败，j={j}，字段={field}")


def whole(value, minimum=0):
    return type(value) is int and value >= minimum


def triplet(value):
    return isinstance(value, list) and len(value) == 3 and all(whole(d, 1) for d in value)


def cohort_for(profile, template, j):
    channel = profile["channel"]
    eligible = template["eligible"]
    require(type(eligible) is bool, j, "eligible")
    if channel in ("ISO", "EXPERT"):
        require(eligible is False, j, "channel/eligible")
        return channel
    require(channel == "STANDARD" and profile["solo"] is True and
            profile["kind"] in UNIT_COST_FEN and
            profile["hard"] is False and profile["shapeReview"] is False and
            profile["requiresDeclaration"] is (not eligible), j, "STANDARD/eligible")
    if eligible:
        return "STRICT"
    return {
        "PHYSICAL_EVIDENCE_REQUIRED": "PHYSICAL",
        "IDENTITY_REQUIRED": "IDENTITY",
        "CONTENTS_AND_PACKAGING_REQUIRED": "STANDARD",
    }.get(profile["reason"])


def packaged(profile, template, j):
    """Read the old recipe and verify its accounting bridge without rerunning packing."""
    kind, recipe, units = (profile[k] for k in ("kind", "recipe", "units"))
    require(isinstance(recipe, dict) and isinstance(units, list) and bool(units),
            j, "recipe/units")
    require(recipe["source"] == "CONDITIONAL_FACTORY_BOX_AND_RESTRAINT" and
            recipe["actualApproval"] is False and recipe["measuredTopG"] is None and
            recipe["measuredMm"] is None and recipe["crossUnitStack"] is False and
            recipe["crossOrderStack"] is False and recipe["orientation"] == "XYZ",
            j, "recipe authority and scope")
    require(triplet(recipe["grid"]) and triplet(recipe["mm"]) and
            whole(recipe["tareG"], 1) and whole(recipe["maxTopG"]) and
            whole(recipe["maxPieces"], 1) and
            recipe["topProhibited"] is (recipe["grid"][2] == 1), j, "recipe limits")
    first = 1
    net_g = net_v = tare = packed = 0
    stacked = False
    for unit in units:
        n = unit["pieces"]
        require(whole(n, 1) and n <= recipe["maxPieces"] and
                unit["first"] == first and unit["last"] == first + n - 1 and
                unit["carrier"] == kind and unit["proof"] == "CAL_SCENARIO_ONLY" and
                unit["articleMm"] == recipe["mm"] and triplet(unit["mm"]) and
                triplet(unit["grid"]), j, "unit lineage/recipe")
        x, y, z = unit["grid"]
        require([x, y] == recipe["grid"][:2] and
                z == (n + x * y - 1) // (x * y) <= recipe["grid"][2] and
                unit["tareG"] == recipe["tareG"] and
                whole(unit["netG"], 1) and whole(unit["declaredMm3"], 1) and
                unit["grossG"] == unit["netG"] + unit["tareG"], j, "unit balance")
        first += n
        net_g += unit["netG"]
        net_v += unit["declaredMm3"]
        tare += unit["tareG"]
        packed += prod(unit["mm"])
        stacked |= z > 1
    gross = net_g + tare
    cost = UNIT_COST_FEN[kind] * len(units)
    require(first == profile["pieces"] + 1 and net_g == profile["weightG"] and
            net_v == profile["declaredMm3"] and packed >= net_v and
            profile["packed"] == [packed, gross, 1] and
            template["v"] == packed and template["g"] == gross and template["pack"] == cost,
            j, "profile/model balance")
    return dict(units=len(units), tareG=tare, addMm3=packed - net_v,
                modelPackFen=cost, topProhibited=recipe["topProhibited"],
                stackCandidate=not recipe["topProhibited"], stackedWithinUnit=stacked)


def summarize(rows):
    known = [r for r in rows if r["units"] is not None]
    totals = {key: sum(r[key] for r in rows)
              for key in ("pieces", "weightG", "declaredMm3", "netFen")}
    totals.update({key: sum(r[key] for r in known) if known else None
                   for key in ("units", "tareG", "addMm3", "modelPackFen", "topProhibited",
                               "stackedWithinUnit")})
    return dict(n=len(rows), modeled=len(known), unmodeled=len(rows) - len(known),
                stackCandidates=sum(r["stackCandidate"] for r in known) if known else None,
                **totals)


def classify(ps, labels, model):
    """Return a summary and one anonymous record per input position."""
    templates, plain = model["templates"], model["plain"]
    require(0 < len(ps) == len(labels) == len(templates) and len(plain) == 2 * len(ps),
            "-", "input lengths")
    records = []
    seen = set()
    for j, (profile, label, template) in enumerate(zip(ps, labels, templates, strict=True)):
        try:
            record = _classify_row(profile, label, template, plain[j], j, seen)
        except KeyError as exc:
            raise ValueError(f"包装证据字段缺失，j={j}，字段={exc.args[0]}") from exc
        records.append(record)
    groups = {gate: summarize([r for r in records if r["gate"] == gate])
              for gate in STRICT_GATES + OTHER_GATES}
    if len(records) == 1399:
        require({gate: grp["n"] for gate, grp in groups.items()} == EXPECTED,
                "-", "frozen gate counts")
    strict = [r for r in records if r["cohort"] == "STRICT"]
    clues = {
        key: {
            "all": sum(r["clues"][key] for r in records),
            "strict": sum(r["clues"][key] for r in strict),
            "byGate": {gate: sum(r["clues"][key] and r["gate"] == gate for r in records)
                       for gate in groups},
        }
        for key in (*CLUES, "shapeReview")
    }
    summary = dict(
        all=summarize(records), strict=summarize(strict), byGate=groups, clues=clues,
        modelUnitCostFen=dict(UNIT_COST_FEN),
        examples={
            "palletClueOutsideStrict": [r["j"] for r in records
                                       if r["cohort"] != "STRICT" and r["clues"]["palletHint"]][:5],
            "fragileClueIsolated": [r["j"] for r in records
                                   if r["gate"] == "ISO" and r["clues"]["fragileHint"]][:5],
            "oneLayerSkid": [r["j"] for r in strict if r["gate"] == "K" and r["topProhibited"]],
            "candidateWithoutInternalStack": [r["j"] for r in strict
                                              if r["stackCandidate"] and not r["stackedWithinUnit"]][:5],
        },
        limits=[
            "件数、重量、体积与净额沿用历史开发模板。分组是研究口径，实际托盘需要、可免托、承压、认证和加固均待核。",
            "严格层沿用上版条件配方。增方为配方外廓体积减申报体积，皮重与包材费均为模型代理；混合汇总中的包装量只覆盖 modeled 票。",
            "topProhibited 和 stackCandidate 取自上版票内层数限制。stackedWithinUnit 标记旧配方确用了多层。另具加叠、跨票加叠及真实承压均须独立验证。",
            "托盘、箱型及易碎线索来自匿名线索标签，允许重叠。箱型线索不确认原箱实况，线索缺失也不确认可免托或可叠。",
            "labels.j 只绑定位置。模板核对站点、净额和账面原始重方，严格层另核配方重方和成本。同键行的身份仍依赖冻结文件原顺序。",
        ],
    )
    return summary, records


def _classify_row(profile, label, template, plain, j, seen):
    ident = profile["id"]
    require(isinstance(ident, str) and bool(ident) and ident not in seen, j, "profile id")
    seen.add(ident)
    kind = profile["kind"]
    pieces, weight, volume, net = (profile[k] for k in
                                  ("pieces", "weightG", "declaredMm3", "netFreightFen"))
    require(all(whole(x, 1) for x in (pieces, weight, volume)) and type(net) is int and
            type(label["j"]) is int and label["j"] == j and
            template["net"] == net and template["stop"] == profile["stop"] and
            profile["raw"] == plain["raw"] == [volume, weight, 1],
            j, "position/net/stop/raw")
    cohort = label["cohort"]
    require(cohort in ("STRICT", *OTHER_GATES) and cohort == cohort_for(profile, template, j),
            j, "cohort")
    require(kind in (*UNIT_COST_FEN, "FORM", "RISK", "SHAPE", "LIMIT"), j, "kind")
    require(label["authorization"] is None and label["prohibition"] is None and
            profile["physicalAuthority"] is False and profile["realClearance"] is False and
            all(profile[k] is None for k in ("actualDeclaration", "actualIdentity",
                                              "actualRestraint", "measuredRestraint")),
            j, "actual evidence outside frozen scope")
    evidence, signals = profile["evidence"], profile["formSignals"]
    require(isinstance(evidence, list) and all(isinstance(tag, str) for tag in evidence) and
            isinstance(signals, list) and all(isinstance(tag, str) for tag in signals) and
            profile["shapeReview"] is bool(signals), j, "evidence/form signals")
    clues = {key: not tags.isdisjoint(evidence) for key, tags in CLUES.items()}
    clues["shapeReview"] = profile["shapeReview"]
    gate = cohort
    scenario = dict.fromkeys(MODEL_FIELDS)
    if cohort == "STRICT":
        scenario = packaged(profile, template, j)
        single = pieces == scenario["units"] == 1
        gate = {"LOOSE": "L1" if single else "LM", "BUNDLE": "B1" if single else "BM",
                "SKID": "K", "FRAME": "F"}[kind]
    return dict(j=j, cohort=cohort, kind=kind, gate=gate, plan=PLANS[gate],
                pieces=pieces, weightG=weight, declaredMm3=volume, netFen=net,
                clues=clues, actualPalletRequired=None, actualPalletWaivable=None,
                actualOriginalCartonSuitable=None, actualTopLoadG=None,
                actualCertification=None, actualRestraint=None, **scenario)
