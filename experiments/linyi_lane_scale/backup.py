"""H09 留货的条件增量。冻结其他票与工资，仅回看旧回执，不读写文件或重排作业。"""
from collections import defaultdict
from itertools import product


DAY, WINDOW, DEPART, DOCK, GATE = 86400, 14400, 7200, 415, 45
LOAD = DEPART - DOCK - GATE
GRID = dict(refundPct=[0, 50, 70, 100], extraEachEndS=[0, 90, 300],
            noticeLagS=[0, 14400, 86400, 129600], successPct=[0, 50, 80, 90, 95, 100])


def _check(condition, why):
    if not condition:
        raise ValueError(why)


def _match(record, **expected):
    for k, v in expected.items():
        _check(k in record and type(record[k]) is type(v) and record[k] == v, "回执不符 " + k)


def _wait(seconds, rate=200):
    _check(type(seconds) is int and seconds >= 0, "负等待或单位错误")
    return (seconds * rate + 3599) // 3600


def _buy(book, rate):
    volume, grams, tickets = book
    _check(tickets == 1 and len(rate) == 2 and all(type(v) is int and v > 0 for v in (*book, *rate)),
           "整票重方或费率")
    unit = 3_200_000_000 * rate[1]
    return (max(volume, 3200 * grams) * rate[0] + unit // 2) // unit


def _bill(price, work):
    # LY-OWN C4-E 原班无票即取消。非空逐班补到等车和两岗作业的下限。
    return max(price, 12090 + 2 * work) if work else 0


def _cut(handover):
    return (handover // WINDOW + 1) * WINDOW


def _fits(load, cap):
    return load[3] <= LOAD and all(v <= c for v, c in zip(load, cap, strict=True))


def _index(ext, buses, rate):
    by_key, caps, seen = defaultdict(list), {}, set()
    for j, b in enumerate(buses):
        point, channel, tier = b["poolKey"].split("/")
        cut, ids, cap = b["cut"], b["ids"], b["cap"]
        _check(ids and tier in ("N", "L") and caps.setdefault(tier, cap) == cap, "班次档位或限额")
        price = work = grams = volume = 0
        last = (-1, -1)
        for i in ids:
            _check(type(i) is int and 0 <= i < len(ext) and i not in seen, "原班重复占用")
            seen.add(i)
            x = ext[i]
            h, w = x["handover"], x["work"]
            _check((h, i) > last and w > 0 and x["ready"] <= x["call"] and
                   channel == (x["risk"] if x["channel"] == "ISO" else x["channel"]), "原交接次序")
            last = (h, i)
            _match(x, i=i, bus=j, point=point, pool=b["pool"], trip=-1, prepared=False,
                   price=_buy(x["book"], rate), handover=x["call"] + w, cutoff=_cut(h),
                   exit=cut + DEPART, loadStart=cut + DOCK + work, loadEnd=cut + DOCK + work + w)
            _check(x["cutoff"] == cut, "原截班")
            price += x["price"]
            work += w
            grams += x["book"][1]
            volume += x["book"][0]
        _match(b, bus=j, departure=cut + DEPART, load=[grams, volume, len(ids), work, 0],
               purchase=price, extra=12090 + 2 * work, topup=_bill(price, work) - price)
        _check(_fits(b["load"], cap), "原班超限")
        by_key[point, channel, tier].append((cut, j, last, b))
    _check(len(seen) == len(ext) and "N" in caps, "原票覆盖或普通档缺失")
    for rows in by_key.values():
        rows.sort()
    return by_key, caps


def _visit(day, x, b, f, event, removed, solo, t, v, delay):
    """重算撤票净额与两侧的三段等待，联核 LY-OWN、LY-LOAD 两套账。"""
    call, scan, ready = day * DAY + 100800, f["scan"], f["ready"]
    finish, service = t["exit"], DOCK + t["load"]
    ids = [x["i"]]
    _match(x, day=day, first=True, channel="STANDARD", packing=0, transfer=2000,
           limit=x["scan"] + 2 * DAY, late=False, preWait=_wait(x["unload"] - x["arrival"]),
           readyWait=_wait(x["call"] - x["ready"]), postWait=_wait(x["exit"] - x["handover"]))
    _check(x["arrival"] <= x["unload"] <= x["scan"] <= x["ready"] and x["exit"] <= x["limit"]
           and x["arrival"] <= scan <= ready <= call and t["load"] > 0, "原操作时序")
    _match(f, i=x["i"], oldScan=x["scan"], oldBus=b["bus"], arrival=x["arrival"], day=day, base=x["base"],
           point=x["point"], net=x["net"], qty=x["qty"], g=x["grams"], call=call,
           book=[t["cube"] - solo["cube"], t["mass"] - solo["mass"], 1],
           loadStart=solo["exit"], loadEnd=finish, exit=finish, waitS=call - ready,
           shiftS=finish - x["exit"], before=x["exit"] - x["scan"], after=finish - scan)
    for truck, cargo, duration in ((solo, [], DOCK), (t, ids, service)):
        _match(truck, day=day, ref="H09", ids=cargo, stop=x["point"], call=call, dock=call + 1845,
               exit=call + 1845 + duration, baseNet=1200000, baseTickets=38,
               baseLimitProxy=(day + 2) * DAY, baseWait=38 * _wait(1845 + duration),
               vehicleWait=_wait(GATE, 6000), unloadLabor=2 * duration, stopWait=_wait(duration, 6000),
               onTime=True, passes=True)
    _match(solo, load=0, **{k: t[k] for k in ("fee", "residual", "baseRawG", "baseRawV")})
    before = b["purchase"] + b["topup"]
    after = _bill(b["purchase"] - x["price"], b["load"][3] - x["work"])
    refund = before - after
    _match(removed, ids=ids, empty=len(b["ids"]) == 1, oldPaid=before, newPaid=after,
           savedTopup=refund - x["price"])
    gain = f["gains"]
    pre, pack = x["preWait"] - gain["preWait"], -gain["packing"]
    _check(min(pre, pack) >= 0 and refund > 0 and x["i"] in b["ids"], "撤票或已付成本")
    _match(gain, transfer=2000, price=x["price"], readyWait=x["readyWait"] - _wait(call - ready),
           postWait=x["postWait"] - _wait(finish - call))
    paid = x["paidS"] + f["paidDelta"]
    _match(t, localDirect=paid + pack + pre + _wait(call - ready) + _wait(finish - call))
    _match(f, onTicket=sum(gain.values()))
    extra = {k: t[k] - solo[k] for k in ("baseWait", "vehicleWait", "unloadLabor", "stopWait")}
    fixed = f["onTicket"] - sum(extra.values())
    zero = fixed - x["price"]
    _match(event, ids=ids, day=day, call=call, delayed=t["load"], onTicket=f["onTicket"],
           truckDelta=-sum(extra.values()), fixedRoster=fixed, direct=fixed - f["paidDelta"] - 2 * t["load"])
    _match(v, day=day + 1, call=call, scan=scan, exit=finish, service=service, net=x["net"],
           ticket=f["onTicket"] + removed["savedTopup"], extra=extra, combinedZero=zero,
           refund=refund, combined=zero + refund, localSlack=scan + 2 * DAY - finish,
           baseSlack=t["baseLimitProxy"] - finish, workProxy=t["ownB"], baseWorkProxy=solo["ownB"])
    _match(delay, **v, directZero=event["direct"] - x["price"])
    return dict(day=day + 1, arrivalS=x["arrival"], extScanS=x["scan"], extReadyS=x["ready"],
                extCallS=x["call"], extHandoverS=x["handover"], extCutS=x["cutoff"], extExitS=x["exit"],
                scanS=scan, readyS=ready, callS=call, baseExitS=solo["exit"], exitS=finish,
                limitS=scan + 2 * DAY, originalFen=before, residualFen=after, maxRefundFen=refund,
                originalBuyFen=x["price"], preparedG=f["book"][1], preparedMm3=f["book"][0],
                preWaitFen=pre, packingFen=pack, handoffS=x["work"], preparedPaidS=paid,
                originalWaitFen=[x[k] for k in ("preWait", "readyWait", "postWait")])


def _success(v, pct, seconds):
    s, d = v["service"], seconds
    cargo = 39 * (_wait(1845 + s + d) - _wait(1845 + s))
    terminal = _wait(s + d, 6000) - _wait(s, 6000) + 2 * d
    charged = cargo + terminal
    refund = v["refund"] * pct // 100
    slack = min(v["localSlack"], v["baseSlack"]) - d
    return dict(day=v["day"], exitS=v["exit"] + d, slackS=slack, refundFen=refund,
                chargedFen=charged, cargoFen=cargo, terminalFen=terminal,
                balanceFen=v["workProxy"] - charged - 2 * d,
                gainFen=v["combinedZero"] + refund - charged if slack >= 0 else None)


def _booking(ext_row, f, index, rate, mode, notice):
    # linyi_own.inputs.prepare 校验 HANDOFF 不因制备改变。档位按制备后重方重选。
    lanes, caps = index
    volume, grams, count = f["book"]
    price = _buy(f["book"], rate)
    work = ext_row["work"]
    demand = [grams, volume, count, work, 0]
    tier = "L" if grams > caps["N"][0] or volume > caps["N"][1] else "N"
    first = notice + work
    cut = _cut(first)
    if tier not in caps or not _fits(demand, caps[tier]):
        return None
    handover, prior, topup, used, conditional = first, 0, 0, 0, None
    if mode == "SHARED":
        key = (ext_row["point"], ext_row["channel"], tier)
        for when, _, (last, i), bus in lanes.get(key, ()):
            if when < cut or when <= ext_row["cutoff"]:
                continue
            # 只接原班末位。必要时延后本票交接，不能挪动已有装车工序。
            handover = max(first, when - WINDOW, last + int(i >= f["i"]))
            added = [a + b for a, b in zip(bus["load"], demand, strict=True)]
            if handover < when and _fits(added, bus["cap"]):
                cut, prior, topup, used = when, bus["purchase"], bus["topup"], bus["load"][3]
                conditional = bus["conditionalPurchase"]
                break
        else:
            return None
    _check(handover >= first and _cut(handover) == cut, "提前借用交接或错过截班")
    paid = _bill(prior + price, used + work)
    start = cut + DOCK + used
    return dict(tier=tier, handoffStartS=handover - work, handoverS=handover,
                cutS=cut, loadStartS=start, loadEndS=start + work, exitS=cut + DEPART,
                priorPaidFen=prior + topup, revisedPaidFen=paid, priorTopupFen=topup,
                revisedTopupFen=paid - prior - price, topupChangeFen=paid - prior - price - topup,
                buyFen=price, rebookFen=paid - prior - topup, conditionalPurchase=conditional)


def _failure(v, booking, pct, lag):
    refund = v["maxRefundFen"] * pct // 100
    row = dict(day=v["day"], noticeS=v["callS"] + lag, refundFen=refund, gainFen=None,
               packingFen=v["packingFen"], preWaitFen=v["preWaitFen"], slackS=None, status="MISSING")
    if booking is None:
        return row
    slack = v["limitS"] - booking["exitS"]
    ready = _wait(booking["handoffStartS"] - v["readyS"])
    post = _wait(booking["exitS"] - booking["handoverS"])
    delta = v["preWaitFen"] + ready + post - sum(v["originalWaitFen"])
    # N0 底货单发不受本仓获知失败的滞后影响。交接费原来就有，撤票不退则原班实付不变。
    row.update(booking, transferFen=2000, transferChangeFen=0, readyWaitFen=ready, postWaitFen=post,
               waitChangeFen=delta, slackS=slack, status="LATE" if slack < 0 else "OK")
    if slack >= 0:
        row["gainFen"] = refund - booking["rebookFen"] - v["packingFen"] - delta
    return row


def _summary(rows, fields):
    slacks = [r["slackS"] for r in rows if r["slackS"] is not None]
    gains = [r["gainFen"] for r in rows if r["gainFen"] is not None]
    valid = len(gains) == len(rows)
    result = dict(gainFen=sum(gains) if valid else None, minFen=min(gains) if valid else None,
                  late=sum(s < 0 for s in slacks), missing=len(rows) - len(slacks),
                  minSlackS=min(slacks, default=None), maxLateS=max([0] + [-s for s in slacks]))
    result.update({k: sum(r[k] for r in rows) if all(k in r for r in rows) else None for k in fields})
    return result


def _combine(s, f, wins, losses, levels):
    win, loss = s["gainFen"], f["gainFen"]
    strict = best = worst = None
    if win is not None and loss is not None:
        one = [win - w["gainFen"] + l["gainFen"] for w, l in zip(wins, losses, strict=True)]
        best, worst = max(one), min(one)
        if loss > 0:
            strict = 0
        elif win > 0:
            strict = (-10000 * loss) // (win - loss) + 1
    expected = []
    for p in levels:
        value = None
        if (win is not None or p == 0) and (loss is not None or p == 100):
            value = p * (win or 0) + (100 - p) * (loss or 0)
        expected.append(dict(successPct=p, fen100=value))
    return dict(mode=f["mode"], refundPct=f["refundPct"], noticeLagS=f["noticeLagS"],
                extraEachEndS=s["extraEachEndS"], successFen=win, failureFen=loss,
                late=f["late"], missing=f["missing"], strictBps=strict, oneBestFen=best,
                oneWorstFen=worst, expected=expected)


def analyze(ext, buses, matches, n0, n2, rate, purchase, delays, settings):
    """返回公开汇总和去标识逐次回执。缺班或超时不折价，不推断罚金与收益。"""
    _check(settings == GRID and all(type(x) is int for a in settings.values() for x in a), "情景未登记")
    _match(purchase, frozen=7436, zero=-7596)
    index = _index(ext, buses, rate)
    focus = matches["focus"]
    _check(len({x["oldBus"] for x in focus}) == 5, "撤票班次不独立")
    visits = []
    for day, f, e, r, a, b, v, d in zip(range(0, 30, 7), focus, matches["visits"], matches["oldBusRemoval"],
                                         n0, n2, purchase["visits"], delays["visits"], strict=True):
        x = ext[f["i"]]
        visits.append(_visit(day, x, buses[x["bus"]], f, e, r, a, b, v, d))
    _match(purchase, frozen=sum(v["combined"] for v in purchase["visits"]),
           zero=sum(v["combinedZero"] for v in purchase["visits"]))
    private = dict(visits=visits, success=[], failure=[])
    success, failure, grid = [], [], []
    for pct in settings["refundPct"]:
        alternatives = []
        for seconds in settings["extraEachEndS"]:
            keys = dict(refundPct=pct, extraEachEndS=seconds)
            rows = [_success(v, pct, seconds) for v in purchase["visits"]]
            s = dict(**keys, **_summary(rows, ("refundFen", "chargedFen")),
                     positive=sum((r["gainFen"] or 0) > 0 for r in rows),
                     minBalanceFen=min(r["balanceFen"] for r in rows))
            if pct in (0, 50, 100) and seconds in (0, 300):
                prior, = [v for v in delays["grid"] if v["stage"] == "both" and v["seconds"] == seconds
                          and v["refundPct"] == pct]
                _match(prior, allFull=s["gainFen"], minFull=s["minFen"], lowest=s["minBalanceFen"],
                       charged=s["chargedFen"], refund=s["refundFen"], timely=True)
            success.append(s)
            private["success"].extend(dict(**keys, **r) for r in rows)
            alternatives.append((s, rows))
        for mode, lag in product(("SHARED", "SOLO"), settings["noticeLagS"]):
            keys = dict(mode=mode, noticeLagS=lag, refundPct=pct)
            rows = [_failure(v, _booking(ext[f["i"]], f, index, rate, mode, v["callS"] + lag), pct, lag)
                    for f, v in zip(focus, visits, strict=True)]
            result = dict(**keys, **_summary(rows, ("buyFen", "topupChangeFen", "rebookFen",
                                                     "waitChangeFen", "packingFen", "refundFen")))
            result.update(originalStatic=sum(r.get("conditionalPurchase") is False for r in rows),
                          conditionalStatic=sum(r.get("conditionalPurchase") is True for r in rows),
                          newBill=sum(mode=="SOLO" and r["status"]!="MISSING" for r in rows),
                          verifiedSupply=None)
            _check(sum(result[k] for k in ("originalStatic","conditionalStatic","newBill","missing"))==5,
                   "补购覆盖")
            failure.append(result)
            private["failure"].extend(dict(**keys, **r) for r in rows)
            grid.extend(_combine(s, result, wins, rows, settings["successPct"]) for s, wins in alternatives)
    scope = dict(reference="N0", attempts=5, actualProfitFen=None, carrierSupplyVerified=False,
                 resourceReplay=False, subsidyFen=0, penaltyFen=None, successProbability=None,
                 timing="本仓按制备扫描至离场≤48小时。失败时底货按原时点单发，通知滞后只作用于补购。",
                 payment="冻结工资及他票。到货即留货，按原班重结差额逐次向下退分。已制备耗材、重方保留。",
                 SHARED="回看同点同类同档后续原班，按截班和班序找首个静态余量，原班末位追加。",
                 SOLO="最早严格下一截班单独计保底，不表示可另开实车。两档均未核实承运供给、排队与资源。",
                 inference="统一成功率为情景。strictBps 为合计期望严格增益的最低整数基点，fen100 为期望分乘100。"
                           "缺班或超时不作对应收益推断，通知前不提前交接，双端额外耗时仅计成功分支。")
    return dict(scope=scope, success=success, failure=failure, grid=grid), private
