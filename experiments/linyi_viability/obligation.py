"""H3 原整批的单发必要条件。只接受已净化的登记和合同车模板，不读取文件。"""

LENGTHS = (4200, 6800, 9600, 13000, 17500)
SECTIONS = {"basic": (2200, 2600), "room": (2300, 2800)}
END, GAP = 150, 50  # LY-OWN 前后端和门侧留空，毫米
TARGET = 300_000
GATE, DOCK = 45, 415


def _check_int(values, minimum=None):
    if any(type(x) is not int or (minimum is not None and x < minimum) for x in values):
        raise ValueError("登记或合同字段缺失、单位错误或超界")


def _fleet(vehicles):
    trucks = {}
    for t in vehicles["templates"]:
        if t["source"] != "CONTRACT":
            continue
        length, width, height = t["mm"]
        _check_int((length, width, height, t["payload_g"], t["limit_mm3"], t["cost_fen"]), 1)
        _check_int([t["response_s"]], 0)
        if length in trucks:
            raise ValueError("合同车长重复")
        trucks[length] = t
    if sorted(trucks) != list(LENGTHS):
        raise ValueError("合同车须为预登记的五型")
    return trucks


def _capacity(t, section=None):
    limit = t["limit_mm3"]
    if section:
        # 单个均匀预装块，沿用 LY-OWN 的居中宽度和整毫米向上取长。
        # 在 17.5m 车内，最长块占两端留空之间的全长，质心在中点。
        length, inner, high = t["mm"]
        dw, dh = t["door_mm"]
        _check_int((dw, dh), 1)
        width, height = section
        y = (inner - width) // 2
        if (dw > inner or 2 * (y - GAP) < inner - dw
                or 2 * (y + width + GAP) > inner + dw or height > min(high, dh)):
            limit = 0
        area = width * height
        limit = area * min(length - 2 * END, limit // area)
    return dict(payloadG=t["payload_g"], limitMm3=limit, costFen=t["cost_fen"])


def _fee(seconds, rate):
    return (seconds * rate + 3599) // 3600


def _quote(a, t):
    # LY-OWN prequote，假设通知时已备妥且无排队，每票先取整再乘票数。
    costs = dict(freightWait=_fee(t["response_s"] + GATE + DOCK, 200) * a["tickets"],
                 vehicleWait=_fee(GATE, 6000), labor=4 * DOCK, stopWait=_fee(DOCK, 6000))
    extra = sum(costs.values())
    net = a["net"]
    adjusted = net - a["residualFen"]
    caps = {"A": net, "B": adjusted, "B*": adjusted - extra}
    price = t["cost_fen"]
    margins = {k: v - price for k, v in caps.items()}
    return dict(costFen=price, extraFen=costs, minExtraFen=extra, marginsFen=margins,
                breakEvenPriceFen=caps, targetPriceFen={k: v - TARGET for k, v in caps.items()},
                targetDeltaFen={k: v - TARGET for k, v in margins.items()})


def _screen(a, cap, q):
    mass = max(0, a["grams"] - cap["payloadG"])
    cube = max(0, a["mm3"] - cap["limitMm3"])
    capacity = mass == cube == 0
    margin = min(q["marginsFen"].values())
    return dict(massShortfallG=mass, cubeShortfallMm3=cube,
                targetShortfallFen=max(0, TARGET - margin),
                capacityNotExcluded=capacity, breakEvenNotExcluded=margin >= 0,
                targetNotExcluded=margin >= TARGET,
                capacityAndBreakEvenNotExcluded=capacity and margin >= 0,
                capacityAndTargetNotExcluded=capacity and margin >= TARGET)


def _caps(net, residual):
    # 整批外购服务含作业和等待。若包价已含原扣项，不再扣一次。
    return {key: dict(breakEven=amount, target=amount - TARGET)
            for key, amount in (("keepResidual", net - residual), ("inclusive", net))}


def _limits(rows):
    def bounds(case, floor):
        caps = [r["serviceCaps"][case][floor] for r in rows]
        return dict(minFen=min(caps), maxFen=max(caps), negativeBatches=sum(x < 0 for x in caps),
                    shortfallAtZeroFen=sum(max(0, -x) for x in caps),
                    totalUpperFen=sum(caps) if min(caps) >= 0 else None)

    return {case: {floor: bounds(case, floor) for floor in ("breakEven", "target")}
            for case in ("keepResidual", "inclusive")}


def _scope(rows):
    return dict(batches=len(rows), tickets=sum(a["tickets"] for a in rows),
                pieces=sum(a["pieces"] for a in rows), grams=sum(a["grams"] for a in rows),
                mm3=sum(a["mm3"] for a in rows), registeredNetFen=sum(a["net"] for a in rows))


CHECKS = ("capacityNotExcluded", "breakEvenNotExcluded", "targetNotExcluded",
          "capacityAndBreakEvenNotExcluded", "capacityAndTargetNotExcluded")


def _counts(rows, field, caps):
    # 各批正缺口分别累计。重量、方量和金额不能互相替代。
    keys = CHECKS + ("massShortfallG", "cubeShortfallMm3", "targetShortfallFen")
    return {k: dict(cap, **{key: sum(r[field][k][key] for r in rows) for key in keys})
            for k, cap in caps.items()}


def account(anchors, vehicles, admitted="H09"):
    """逐批保留原登记，输出可公开的 summary 和限受控区使用的 detail。

    admitted 为事前指定的单发批。未接批在可选情景不计收入或责任，全接
    情景单列未兑现量。serviceCaps 是各批外购整批服务的总支付上限（分），
    负值表示免费仍不足。逐车目标仅用于企业控制的车，外购留存目标为
    每批假设，承运方成本和逐车履约需另核。未生成本仓订单或实际车次。
    """
    trucks = _fleet(vehicles)
    nominal = {str(k): _capacity(trucks[k]) for k in LENGTHS}
    sections = {k: _capacity(trucks[17500], dims) for k, dims in SECTIONS.items()}
    if len(anchors) != 14 or len({a["ref"] for a in anchors}) != 14:
        raise ValueError("须为 14 个不同的登记批")
    detail = []
    for a in anchors:
        _check_int([a.get(k) for k in ("grams", "mm3", "tickets", "pieces", "net")], 1)
        _check_int((a.get("fee"), a.get("margin")))
        residual = a["net"] - a["fee"] - a["margin"]
        if residual < 0:
            raise ValueError("原登记隐含扣项为负")
        scope = bool(a["stop"]) and a["contract"] is True
        row = dict(a, residualFen=residual, inScope=scope, admitted=a["ref"] == admitted,
                   models={}, sections={}, serviceCaps=None)
        detail.append(row)
        if not scope:
            continue
        for length in LENGTHS:
            key = str(length)
            q = _quote(row, trucks[length])
            row["models"][key] = dict(q, **_screen(row, nominal[key], q))
        fixed = row["models"]["17500"]
        row["sections"] = {k: _screen(row, cap, fixed) for k, cap in sections.items()}
        if not row["admitted"]:
            row["serviceCaps"] = _caps(row["net"], residual)

    eligible = [r for r in detail if r["inScope"]]
    planned = [r for r in eligible if r["admitted"]]
    pending = [r for r in eligible if not r["admitted"]]
    if len(eligible) != 6 or len(planned) != 1:
        raise ValueError("须有六个有方向的合同批且包含指定单发批")
    # 对每批先在同一车型上联合判定，再统计存在性，不选车型。
    any_length = {k: sum(any(m[k] for m in r["models"].values()) for r in eligible) for k in CHECKS}
    summary = dict(
        targetFen=TARGET, registered=_scope(detail), eligible=_scope(eligible),
        optional=dict(committed=_scope(planned), plannedTrucks=1, declined=_scope(pending),
                      uncovered=_scope([]), replacementRequired=False),
        mandatory=dict(committed=_scope(eligible), plannedTrucks=1, uncovered=_scope(pending),
                       replacementRequired=True),
        byLength=_counts(eligible, "models", nominal), anyLength=any_length,
        sections=_counts(eligible, "sections", sections), serviceCaps=_limits(pending),
        actualServicePriceFen=None, carrierEconomicsVerified=False, safetyCertified=False,
        dispatchRightsVerified=False, actualDispatches=None, newLocalOrders=0,
        interpretation="逐批独立的必要条件。外购留存按批假设，逐车目标只核企业控制车辆，承运方另核。")
    return dict(summary=summary, detail=detail)
