"""LY-LOAD 既有回执的分账复核。金额为分，时间为秒，无调度和文件访问。"""

TARGET = 300_000
DAY = 86_400
LOCAL = ("transfer", "packing", "preWait", "readyWait", "postWait", "price")
TRUCK = ("fee", "residual", "baseWait", "vehicleWait", "unloadLabor", "stopWait")
ARMS = ("N0", "N1", "N2", "D0", "D1", "D2")


def _check(ok, label):
    if not ok:
        raise ValueError(label)


def _match(row, **expected):
    for key, value in expected.items():
        _check(key in row and type(row[key]) is type(value) and row[key] == value,
               f"回执不一致 {key}")


def _positive(values, low=0):
    _check(all(type(x) is int and x >= low for x in values), "单位或取值异常")


def _wait(seconds, rate=200):
    return (seconds * rate + 3599) // 3600


def _work(tickets, response, load=0):
    # LY-OWN 逐票向上取整。始发月台人工在逐车压力中列支，在全流固定工资中已付。
    service = 415 + load
    return dict(baseWait=tickets * _wait(response + 45 + service),
                vehicleWait=_wait(45, 6000), dockLabor=2 * service,
                unloadLabor=2 * service, stopWait=_wait(service, 6000))


def _contract(a, receipt, truck):
    _positive((a[k] for k in ("tickets", "grams", "mm3", "net", "pieces")), 1)
    _check(type(a["margin"]) is int and a["saleable_verified"] is None, "登记或权益变化")
    residual = a["net"] - a["fee"] - a["margin"]
    _positive((a["fee"], residual))
    _check(set(a["issues"]) <= {"no_exact_model", "mass"}, "未知历史标记")
    _match(receipt, batch=a["ref"], tickets=a["tickets"], ticketsFee=a["fee"],
           balance=a["margin"], net=a["net"], adjustment=residual, mass=a["grams"],
           cube=a["mm3"], pieces=a["pieces"], issues=a["issues"], mm=a["mm"])
    work = sum(_work(a["tickets"], truck["response_s"]).values())
    margin_a = a["net"] - truck["cost_fen"]
    margin_b = margin_a - residual
    after = margin_b - work
    _match(receipt["direct"], A=margin_a, B=margin_b, **{"B*": after})
    selected = a["ref"] == "H09"
    limits = None if selected else {
        key: dict(breakEven=net, target=net - TARGET)
        for key, net in (("keepResidual", a["net"] - residual), ("inclusive", a["net"]))
    }
    _match(receipt, caps=limits)
    length, width, height = truck["mm"]
    dw, dh = truck["door_mm"]
    _check(2400 <= dw <= width and 2800 <= dh <= height, "底货块截面超限")
    cap = min(truck["limit_mm3"], (length - 300) * 2300 * 2800)
    volume_gap = max(0, a["mm3"] - cap)
    mass_gap = max(0, a["grams"] - truck["payload_g"])
    necessary = not (volume_gap or mass_gap) and after >= TARGET
    _match(receipt["room"], cubeShortfallMm3=volume_gap, massShortfallG=mass_gap,
           capacityAndTargetNotExcluded=necessary)
    return dict(batch=a["ref"], tickets=a["tickets"], admitted=selected,
                historicalIssues=list(a["issues"]), originalLengthMm=a["mm"],
                netFen=a["net"], originalFeeFen=a["fee"], originalBFen=a["margin"],
                originalAFen=a["net"] - a["fee"], residualFen=residual,
                truckFeeFen=truck["cost_fen"], AFen=margin_a, BFen=margin_b,
                workFen=work, afterWorkFen=after, headroomFen=after - TARGET,
                changeFromOriginalBFen=margin_b - a["margin"], roomNecessary=necessary,
                massGapG=mass_gap, cubeGapMm3=volume_gap, serviceCapsFen=limits,
                actualQuoteFen=None, dispatchAuthority=None, actualShipment=None)


def _rights(anchors, rights, fleet):
    _check(len(fleet) == 5 and sorted(t["mm"][0] for t in fleet)
           == [4200, 6800, 9600, 13000, 17500], "合同车型")
    for t in fleet:
        _match(t, source="CONTRACT")
        _positive((*t["mm"], *t["door_mm"], t["cost_fen"], t["limit_mm3"], t["payload_g"]), 1)
        _positive([t["response_s"]])
    truck = max(fleet, key=lambda t: t["mm"][0])
    _check(len(anchors) == 14 and {a["ref"] for a in anchors}
           == {f"H{i:02}" for i in range(1, 15)}, "匿名登记批不符")
    eligible = {a["ref"]: a for a in anchors if a["contract"] is True and a["stop"]}
    old = {r["batch"]: r for r in rights["contracts"]}
    _check(len(eligible) == len(rights["contracts"]) == 6 and old.keys() == eligible.keys()
           and "H09" in eligible, "合同批范围")
    summary = rights["summary"]
    _match(summary, targetFen=TARGET, dispatchRightsVerified=False, safetyCertified=False,
           carrierEconomicsVerified=False, actualServicePriceFen=None, actualDispatches=None)
    rows = [_contract(eligible[k], old[k], truck) for k in sorted(eligible)]
    _check([r["batch"] for r in rows if r["roomNecessary"]] == ["H09"], "单发必要条件变化")
    pending = [r for r in rows if not r["admitted"]]
    tickets = sum(r["tickets"] for r in pending)
    net = sum(r["netFen"] for r in pending)
    _match(summary["mandatory"]["uncovered"], batches=len(pending), tickets=tickets,
           registeredNetFen=net)
    _match(summary["optional"]["declined"], batches=len(pending), tickets=tickets,
           registeredNetFen=net)
    duty = dict(planned="H09", remaining=[r["batch"] for r in pending],
                remainingTickets=tickets, remainingRegisteredNetFen=net,
                optionalUncoveredTickets=0, mandatoryUncoveredTickets=tickets,
                mandatoryCompletionCostFen=None, mandatoryProfitFen=None,
                note="原批一次登记。可选时未接批不入账，全接时待履约。外购上限按批，含原扣项时免重复扣，负值表示零价仍不足。")
    return truck, eligible["H09"], rows, duty


def _ledger(case):
    f, supply = case["finance"], case["supply"]
    local, base = f["local"], f["base"]
    costs = {k: local[k] for k in LOCAL}
    costs.update({k: base[k] for k in TRUCK}, salary=f["costs"]["salary"], topup=supply["topup"])
    _positive((*costs.values(), local["net"], base["baseNet"], local["paidS"], base["dockLabor"],
               supply["extra"], supply["requiredPrior"]))
    _match(supply, purchase=local["price"], tickets=case["external"])
    _match(case, n=case["own"] + case["external"], baseTickets=base["baseTickets"],
           allService=case["n"] + base["baseTickets"], evidence="SIMULATION_ONLY")
    revenue = local["net"] + base["baseNet"]
    profit = revenue - sum(costs.values())
    labor = local["paidS"] + base["dockLabor"]
    _match(f, revenue=revenue, cost=sum(costs.values()), costs=costs, profit=profit,
           directLabor=labor, directOnly=profit + costs["salary"] - labor,
           priorRequired=supply["requiredPrior"], actualProfit=None)
    return dict(localTickets=case["n"], baseTickets=case["baseTickets"], own=case["own"],
                external=case["external"], trips=case["trips"], revenueFen=revenue,
                localNetFen=local["net"], baseNetFen=base["baseNet"], costFen=f["cost"],
                salaryFen=costs["salary"], slotFen=costs["price"], topupFen=costs["topup"],
                profitFen=profit, noTopupProfitFen=profit + costs["topup"],
                directProfitFen=f["directOnly"], carrierOutlayFen=supply["extra"],
                carrierPriorRequiredFen=supply["requiredPrior"], fixedShort=supply["fixedShort"],
                classShort=supply["classShort"], verifiedSupply=supply["verifiedSupply"])


def _visit(t, event, a, truck, offset):
    day = t["day"] + 1
    attached = bool(t["ids"])
    _check(len(t["ids"]) <= 1 and attached == (event["cause"] == "ATTACHED"), "加装归属")
    net = event["net"] if attached else 0
    _positive([net, t["localDirect"], t["load"]])
    call = (day - 1) * DAY + offset
    service = truck["response_s"] + 45 + 415 + t["load"]
    charges = _work(a["tickets"], truck["response_s"], t["load"])
    residual = a["net"] - a["fee"] - a["margin"]
    margin_a = a["net"] + net - truck["cost_fen"]
    margin_b = margin_a - residual
    extra = t["localDirect"] + sum(charges.values())
    after = margin_b - extra
    headroom = after - TARGET
    _match(t, ref="H09", baseNet=a["net"], baseTickets=a["tickets"], originalFee=a["fee"],
           originalMargin=a["margin"], baseRawV=a["mm3"], baseRawG=a["grams"],
           call=call, exit=call + service, fee=truck["cost_fen"], residual=residual,
           baseLimitProxy=(day + 1) * DAY, A=margin_a, B=margin_b, ownB=after, extra=extra,
           actualAuthority=None, onTime=True, passes=True, **charges)
    prior_s = headroom // a["tickets"] * 3600 // 200
    _match(event, day=day, at=offset, service=service, A=margin_a, B=margin_b,
           Bdirect=after, slack=headroom, maxPriorWaitS=prior_s)
    _check(headroom >= 0 and t["exit"] <= t["baseLimitProxy"], "原回执未达门槛")
    return dict(day=day, AFen=margin_a, BFen=margin_b, afterWorkFen=after,
                workFen=extra, residualFen=residual, localNetFen=net,
                headroomFen=headroom, maxPriorWaitS=prior_s,
                baseProxySlackS=t["baseLimitProxy"] - t["exit"],
                maxTruckFeeFen=truck["cost_fen"] + headroom,
                oneHourPriorFen=after - a["tickets"] * 200,
                twoHoursPriorFen=after - a["tickets"] * 400)


def _n2(row, t, event, truck, solo):
    base, *cargo = t["geometry"]["units"]
    length, width, height = base["mm"]
    _check((width, height) == (2300, 2800) and cargo and base["owner"] == "BASE"
           and all(c["owner"] == "LOCAL" for c in cargo), "底货截面")
    area = width * height
    span = sum(50 + c["mm"][0] for c in cargo)
    tail = truck["mm"][0] - 300 - length
    max_volume = (tail + length - span) * area
    _check(tail >= span and length == (t["baseRawV"] + area - 1) // area
           and t["mass"] <= truck["payload_g"], "加装空间")
    fill = (t["baseRawV"] * 10000 + max_volume - 1) // max_volume
    _match(t, tailMm=tail, section="room")
    elapsed = t["exit"] - t["day"] * DAY - event["scan"]
    _check(0 <= elapsed <= 2 * DAY, "扫描时钟")
    _match(event, scanExit=elapsed, deadline=event["scan"] + 2 * DAY, fill=fill,
           needed=span, tail=tail, spare=tail - span, payloadLeft=truck["payload_g"] - t["mass"])
    return dict(row, changeFromSoloFen=row["afterWorkFen"] - solo["ownB"],
                scanSlackS=2 * DAY - elapsed, sectionMm=[width, height], baseLengthMm=length,
                spanMm=span, spareMm=tail - span, requiredFillBps=fill,
                payloadLeftG=event["payloadLeft"], refundFen=event["freed"],
                frozenRefundFen=event["frozen"], frozenDirectFen=event["direct"],
                frozenNoRefundFen=event["frozenNonrefundable"],
                frozenDirectNoRefundFen=event["direct"] - event["freed"])


def _compare(ledger, prior, events, pair):
    gain = ledger["profitFen"] - prior["profitFen"]
    direct = ledger["directProfitFen"] - prior["directProfitFen"]
    no_topup = ledger["noTopupProfitFen"] - prior["noTopupProfitFen"]
    _match(ledger, baseTickets=prior["baseTickets"], baseNetFen=prior["baseNetFen"],
           revenueFen=prior["revenueFen"])
    attached = [e for e in events if e["cause"] == "ATTACHED"]
    _match(ledger, own=len(attached))
    for e in attached:
        _positive([e["freed"]])
        _match(e, frozen=e["ticket"] - e["extraTrip"] + e["returnTopup"],
               frozenNonrefundable=e["frozen"] - e["freed"])
    refund = sum(e["freed"] for e in attached)
    frozen = sum(e["frozen"] for e in attached)
    variable = sum(e["direct"] for e in attached)
    if pair is not None:
        _match(pair, gain=gain, directLaborGain=direct, noTopupGain=no_topup, actualApproved=False)
        _match(pair["fixed"], noRebatch=frozen, perSecond=variable,
               nonRefundable=frozen - refund, rebatchAndQueues=gain - frozen)
    return dict(gainFen=gain, directGainFen=direct, noTopupGainFen=no_topup,
                refundFen=refund, frozenRefundFen=frozen, frozenNoRefundFen=frozen - refund,
                frozenDirectFen=variable, frozenDirectNoRefundFen=variable - refund,
                otherEffectsFen=gain - frozen,
                minimumRefundFen=max(0, 1 - frozen + refund) if attached else None)


def _limit(gain, count, slack):
    """分摊到每车的相同新增费。全流须严格改善，逐车 3000 元含等号。"""
    _positive([count], 1)
    total = gain - 1 if gain > 0 else None
    each = total // count if total is not None else None
    joint = min(each, slack) if each is not None and slack >= 0 else None
    return dict(gainFen=gain, positive=gain > 0, strictTotalFen=total,
                perTripFen=each, jointPerTripFen=joint)


def _limits(case, rows):
    gains = dict(full=case["gainFen"], noTopup=case["noTopupGainFen"],
                 direct=case["directGainFen"], frozen=case["frozenRefundFen"],
                 frozenDirect=case["frozenDirectFen"], frozenNoRefund=case["frozenNoRefundFen"],
                 frozenDirectNoRefund=case["frozenDirectNoRefundFen"])
    slack = min(r["headroomFen"] for r in rows)
    result = {k: _limit(gain, len(rows), slack) for k, gain in gains.items()}
    for key in ("frozenRefundFen", "frozenDirectFen", "frozenNoRefundFen", "frozenDirectNoRefundFen"):
        weak = min(r[key] for r in rows)
        result["frozen" if key == "frozenRefundFen" else key[:-3]]["everyVisitFen"] = (
            min(weak - 1, slack) if weak > 0 and slack >= 0 else None)
    return result


def analyze(previous, via, sensitivity, rights, own, anchors, fleet):
    """只对固定的 30 日回执做同责桥接，H09 机会日重复不代表五份真实合同。"""
    _match(previous, days=30)
    _match(via, days=30)
    _match(sensitivity, commercialProof=False, operatingApproval=False)
    truck, anchor, contracts, duty = _rights(anchors, rights, fleet)
    raw = previous["cases"]["EXT"]
    attempt = previous["cases"]["LOCAL"]
    ext = _ledger(raw)
    _match(raw, own=0, trips=0, baseTickets=0)
    _match(attempt, own=0, trips=0, baseTickets=0, back=attempt["prepared"])
    identity = {k: raw["finance"]["local"][k] for k in ("net", "qty", "grams", "cube", "gross")}
    _match(attempt["finance"]["local"], **identity)
    ext["localAttempt"] = dict(_ledger(attempt), prepared=attempt["prepared"], back=attempt["back"],
                               gainFen=attempt["finance"]["profit"] - ext["profitFen"])
    ext["matched"] = {}
    cases, n2 = {}, []
    for arm in ARMS:
        prior = arm[0] + "0"
        case = via["cases"][arm]
        visits = own[arm]
        events = sensitivity["periods"]["30"]["arms"][arm]["events"]
        _check([v["day"] for v in visits] == [0, 7, 14, 21, 28], "底货机会日")
        _match(case, n=raw["n"], trips=len(visits), passes=len(visits),
               baseBatchHash=via["cases"][prior]["baseBatchHash"])
        _match(case["finance"]["local"], **identity)
        _match(case["finance"]["base"], **{
            k: sum(v[k] for v in visits) for k in (*TRUCK, "baseNet", "baseTickets", "dockLabor")
        })
        ledger = _ledger(case)
        cases[arm] = ledger
        for i, (t, event) in enumerate(zip(visits, events, strict=True)):
            row = _visit(t, event, anchor, truck, 100800 if arm[0] == "N" else 57600)
            if arm == "N2":
                _check(bool(t["ids"]), "N2 加装缺失")
                n2.append(_n2(row, t, event, truck, own[prior][i]))
        if arm == prior:
            _match(case, own=0)
            _match(case["finance"], local=raw["finance"]["local"])
            _match(ledger, salaryFen=ext["salaryFen"], topupFen=ext["topupFen"])
            extra = ledger["baseNetFen"] - sum(case["finance"]["base"][k] for k in TRUCK)
            _match(ledger, profitFen=ext["profitFen"] + extra)
            ext["matched"][arm] = dict(extraBaseProfitFen=extra, baseTickets=ledger["baseTickets"],
                                       profitFen=ledger["profitFen"],
                                       noTopupProfitFen=ledger["noTopupProfitFen"])
            pair = None
        else:
            pair = via["pairs"][arm]
            _match(pair, prior=prior)
        ledger.update(_compare(ledger, cases[prior], events, pair))
        ledger.update(prior=prior, differenceFromRawExtFen=ledger["profitFen"] - ext["profitFen"],
                      localOnlyComparableFen=ledger["profitFen"] - ext["matched"][prior]["extraBaseProfitFen"])
    limits = _limits(cases["N2"], n2)
    _match(sensitivity["periods"]["30"]["arms"]["N2"],
           feeCap=limits["full"]["perTripFen"], feeCapFrozen=limits["frozen"]["perTripFen"],
           feeCapEachVisit=limits["frozen"]["everyVisitFen"],
           feeCapFrozenDirect=limits["frozenDirect"]["perTripFen"])
    scope = dict(days=30, targetFen=TARGET, actualProfitFen=None, commercialProof=False,
                 rightsVerified=False, operatingApproval=False,
                 bridge="EXT 仅本仓。分别补入 N0、D0 模拟底货单发贡献，再看同责任增量。原货单发承运凭证、调度权及加装权未知。",
                 carrier="旧口径按外购费加班次补差支付。无补差仅为支付假设。承运方作业、既有贡献需求、调剂缺口另列，不重复入账。",
                 fees="固定工资与直接人工替换核算。冻结其他班次，分别按原模型退费和零退费。全流增益须大于零，逐车扣作业后允许等于目标。",
                 unknown="缺实车底货形状、实际报价、罚金与签收。时间从扫描到离场，底货扫描取代理值。")
    return dict(scope=scope, ext=ext, cases=cases, contracts=contracts,
                responsibility=duty, n2=n2, feeLimits=limits)
