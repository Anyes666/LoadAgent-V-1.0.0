"""Recount the frozen EXT ledger in fen and seconds, without file access."""

import re
from collections import Counter, defaultdict


DAY = 86_400
HORIZON = 30 * DAY
DEADLINE = 2 * DAY
WINDOW = 14_400
DEPARTURE_DELAY = 7_200
DOCK_CHECK = 415
GATE_CHECK = 45
TRANSFER_FEN = 2_000
CARRIER_WAIT_FEN = 12_000
CARRIER_TARGET_FEN = 300_000
SALARY_FEN = 75_168_000
BILLABLE_UNIT = 3_200_000_000
POINT = re.compile(r"L[0-9]{2,}-P[0-9]{2,}")
PROXY_HOURS = (48, 72, 96, 120)
TIMING_MAXIMA = ("maxScanExitSeconds", "maxArrivalExitSeconds", "maxScanPointProxySeconds", "maxLateSeconds")


def _need(condition, field):
    if not condition:
        raise ValueError(f"EXT ledger: {field}")


def _match(row, **expected):
    for key, value in expected.items():
        _need(type(row[key]) is type(value) and row[key] == value, key)


def _price(weight, numerator, denominator):
    unit = BILLABLE_UNIT * denominator
    return (2 * weight * numerator + unit) // (2 * unit)


def _wait(seconds):
    return (seconds * 200 + 3_599) // 3_600


def _ticket(row, index, event, labels, numerator, denominator):
    arrival, template = event
    _need(type(arrival) is int and 0 <= arrival < HORIZON and type(template) is int and template >= 0,
          "stream event")
    label = labels[template % len(labels)]
    unload, scan, ready, call, work, road = (row[k] for k in
                                             ("unload", "scan", "ready", "call", "work", "roadProxyS"))
    _need(all(type(x) is int for x in (unload, scan, ready, call, work, road)) and
          arrival <= unload <= scan <= ready <= call and work > 0 and road >= 0, "ticket clock")
    handover = call + work
    cutoff = (handover // WINDOW + 1) * WINDOW
    exit_time = cutoff + DEPARTURE_DELAY
    arrival_exit = exit_time - arrival
    scan_exit = exit_time - scan
    eta = exit_time + road
    scan_point = eta - scan

    volume, grams, count = row["book"]
    _need(all(type(x) is int and x > 0 for x in (volume, grams, row["qty"])) and
          type(count) is int and count == 1 and
          type(row["grams"]) is int and type(row["cube"]) is int and
          (volume, grams) == (row["cube"], row["grams"]), "unprepared ticket chargeable units")
    weight = max(volume, 3_200 * grams)
    price = _price(weight, numerator, denominator)
    overlap = label["overlapFen"]
    _need(overlap <= price, "external transfer overlap upper bound")
    net, gross, labor = (row[k] for k in ("net", "gross", "paidS"))
    _need(all(type(x) is int for x in (net, gross, labor)) and labor >= 0, "ticket money or labor units")
    pre, ready_fee, post = _wait(unload - arrival), _wait(call - ready), _wait(exit_time - handover)
    _match(row, i=index, arrival=arrival, day=arrival // DAY, first=template < len(labels), trip=-1,
           handover=handover, cutoff=cutoff, exit=exit_time, limit=scan + DEADLINE,
           late=scan_exit > DEADLINE, etaProxy=eta, price=price, transfer=TRANSFER_FEN,
           prepared=False, packing=0, preWait=pre, readyWait=ready_fee, postWait=post,
           receipt=None, penalty=None, safetyCertified=False)
    stats = Counter(localTickets=1, pieces=row["qty"], revenueFen=net, grossRevenueFen=gross, slotFen=price,
                    transferFen=TRANSFER_FEN, preWaitFen=pre, readyWaitFen=ready_fee, postWaitFen=post,
                    originPaidPersonSeconds=labor, externalOverlapUpperFen=overlap,
                    externalOverlapTickets=int(overlap > 0), scanOnTime=int(scan_exit <= DEADLINE),
                    arrivalOnTime=int(arrival_exit <= DEADLINE), beforeHorizon=int(exit_time < HORIZON),
                    inTransitAtHorizon=int(exit_time < HORIZON <= eta),
                    pointProxyBeforeHorizon=int(eta < HORIZON), maxScanExitSeconds=scan_exit,
                    maxArrivalExitSeconds=arrival_exit, maxScanPointProxySeconds=scan_point,
                    maxLateSeconds=max(0, scan_exit - DEADLINE))
    stats.update({f"pointProxyWithin{hours}h": int(scan_point <= hours * 3_600) for hours in PROXY_HOURS})
    return weight, stats


def _merge(group, stats):
    maxima = {key: max(group[key], stats[key]) for key in TIMING_MAXIMA}
    group.update(stats)
    for key, maximum in maxima.items():
        group[key] = maximum


def _supply(bus, tickets):
    """Use the prior receipt's frozen supply marks. Pool quotas are external inputs."""
    counts = {}
    for family in ("fixed", "class"):
        short = bus[family + "Conditional"]
        reason = bus[family + "ShortReason"]
        _need(type(short) is bool and (reason in ("window", "day") if short else reason is None),
              "modeled supply receipt")
        counts.update({family + "Short": int(short), family + "Tickets": tickets * short,
                       family + "WindowShort": int(reason == "window"), family + "DayShort": int(reason == "day")})
    covered = counts["fixedShort"] and not counts["classShort"]
    conditional = bool(counts["fixedShort"] or counts["classShort"])
    _match(bus, conditionalPurchase=conditional)
    counts.update(classRedistributionBuses=int(covered), classRedistributionTickets=tickets * covered,
                  conditionalShort=int(conditional), conditionalTickets=tickets * conditional)
    return counts


def _carrier(bus, index, ext, stream, labels, numerator, denominator, orders, seen):
    point, channel, tier = bus["poolKey"].split("/")
    _need(POINT.fullmatch(point) is not None and tier in ("L", "N"), "anonymous pool scope")
    lane = point.split("-", 1)[0]
    cut, pool, full_fee = (bus[k] for k in ("cut", "pool", "fullFee"))
    _need(all(type(x) is int and x >= 0 for x in (cut, pool, full_fee)) and cut % WINDOW == 0 and
          bool(bus["ids"]), "carrier scope")

    start = cut + DOCK_CHECK
    grams = volume = 0
    weights = []
    stats = Counter()
    for ticket in bus["ids"]:
        _need(type(ticket) is int and 0 <= ticket < len(ext) and not seen[ticket], "manifest membership")
        seen[ticket] = True
        row = ext[ticket]
        order = row["order"]
        _need(type(order) is str and bool(order) and order not in orders, "duplicate or missing order credit")
        orders.add(order)
        weight, values = _ticket(row, ticket, stream[ticket], labels, numerator, denominator)
        weights.append(weight)
        finish = start + row["work"]
        _match(row, bus=index, lane=lane, point=point, pool=pool, cutoff=cut,
               loadStart=start, loadEnd=finish)
        _need(channel == (row["risk"] if row["channel"] == "ISO" else row["channel"]), "carrier channel")
        start = finish
        volume += row["book"][0]
        grams += row["book"][1]
        _merge(stats, values)

    tickets = len(weights)
    work = start - cut - DOCK_CHECK
    load = [grams, volume, tickets, work, 0]
    _need(work <= DEPARTURE_DELAY - DOCK_CHECK - GATE_CHECK and
          all(type(cap) is int and used <= cap for used, cap in zip(load, bus["cap"], strict=True)),
          "carrier declared aggregate capacity")
    detail = stats["slotFen"]
    labor = 90 + 2 * work
    floor = CARRIER_WAIT_FEN + labor
    paid = max(detail, floor)
    margin = paid - floor
    prior = max(0, CARRIER_TARGET_FEN - margin)
    fresh_prior = max(0, CARRIER_TARGET_FEN + full_fee - margin)
    _match(bus, bus=index, load=load, departure=cut + DEPARTURE_DELAY, purchase=detail,
           labor=labor, vehicleWait=CARRIER_WAIT_FEN, extra=floor, inc=detail - floor,
           topup=paid - detail, requiredPrior=prior, minBase=max(0, CARRIER_TARGET_FEN + floor - detail),
           minOther=max(0, CARRIER_TARGET_FEN + full_fee + floor - detail), net=stats["revenueFen"],
           gross=stats["grossRevenueFen"], qty=stats["pieces"])
    stats.update(buses=1, topupFen=paid - detail, slotPaidFen=paid, carrierLaborFen=labor,
                 carrierVehicleWaitFen=CARRIER_WAIT_FEN, carrierOutlayFen=floor,
                 carrierIncrementAfterOutlayFen=margin, carrierPriorRequiredFen=prior,
                 carrierBusesNeedingPrior=int(prior > 0), carrierFreshTruckPriorRequiredFen=fresh_prior,
                 busesWithTopup=int(floor > detail), **_supply(bus, tickets))
    return lane, point, stats, (weights, floor)


def _summary(stats, salary):
    tickets = stats["localTickets"]
    wait = sum(stats[key] for key in ("preWaitFen", "readyWaitFen", "postWaitFen"))
    other = wait + stats["transferFen"]  # EXT has no preparation or packaging cost.
    cost = stats["slotPaidFen"] + other + (salary or 0)
    contribution = stats["revenueFen"] - stats["slotPaidFen"] - other
    balance = stats["revenueFen"] - cost
    timing_keys = (*TIMING_MAXIMA, "scanOnTime", "arrivalOnTime", "beforeHorizon", "inTransitAtHorizon",
                   "pointProxyBeforeHorizon", *(f"pointProxyWithin{hours}h" for hours in PROXY_HOURS))
    timing = {key: stats[key] for key in timing_keys}
    timing.update(scanLate=tickets - timing["scanOnTime"], arrivalLate=tickets - timing["arrivalOnTime"],
                  pendingDepartureAtHorizon=tickets - timing["beforeHorizon"])
    result = {key: value for key, value in stats.items() if key not in timing}
    result.update(localNetFen=stats["revenueFen"], external=tickets, baseTickets=0, baseNetFen=0, own=0, trips=0,
                  packingFen=0, waitingFen=wait, otherVariableFen=other, salaryFen=salary,
                  otherFixedFen=other + (salary or 0), preSalaryContributionFen=contribution,
                  costFen=cost, grossUpperFen=stats["grossRevenueFen"] - cost,
                  maxAdditionalPerTicketFen=balance // tickets if tickets and balance >= 0 else None,
                  strictAdditionalPerTicketFen=(balance - 1) // tickets if tickets and balance > 0 else None,
                  timing=timing, verifiedSupply=None, actualProfitFen=None,
                  coverage=dict(demandTickets=tickets, manifestedTickets=tickets,
                                fixedSupplyModeledTickets=tickets - stats["fixedTickets"],
                                classSupplyModeledTickets=tickets - stats["classTickets"],
                                actualDeliveredTickets=None, actualReceiptedTickets=None))
    if salary is not None:
        _need(stats["originPaidPersonSeconds"] <= salary, "origin payroll")
        result.update(profitFen=balance, noTopupProfitFen=balance + stats["topupFen"],
                      directProfitFen=contribution - stats["originPaidPersonSeconds"],
                      ifCompanyFundsCarrierPriorFen=balance - stats["carrierPriorRequiredFen"])
    return result


def _quote(bills, slot_budget, original_numerator, original_denominator):
    """Verify the break-even integer rate with the ticket and bus membership frozen."""
    calls = 0

    def balance(rate):
        nonlocal calls
        calls += 1
        return slot_budget - sum(max(floor, sum(_price(weight, rate, 1) for weight in weights))
                                 for weights, floor in bills)

    best, net = None, None
    next_rate, next_net = 0, balance(0)
    status = "NO_NONNEGATIVE_RATE"
    if next_net >= 0:
        status = "FINITE"
        best, net = 0, next_net
        next_rate = max(1, (original_numerator + original_denominator - 1) // original_denominator)
        next_net = balance(next_rate)
        while next_net >= 0:
            best, net = next_rate, next_net
            next_rate *= 2
            next_net = balance(next_rate)
        while next_rate - best > 1:
            mid = (best + next_rate) // 2
            value = balance(mid)
            if value >= 0:
                best, net = mid, value
            else:
                next_rate, next_net = mid, value
    return dict(status=status, originalRateFenNumerator=original_numerator,
                originalRateFenDenominator=original_denominator, slotBudgetFen=slot_budget,
                maximumRateFenPerBillableTonne=best, netAtMaximumFen=net,
                nextRateFenPerBillableTonne=next_rate, netAtNextFen=next_net, evaluations=calls,
                complexity="O((tickets + buses) * log(2 + searched rate)); O(tickets + buses) ledger space")


def audit(ext, buses, rate, labels, stream):
    """Audit 30-day EXT ticket and bus receipts. Return anonymous scope aggregates.

    Each lane/stop maximum additional charge per ticket uses its own contribution
    before network payroll. Quote sensitivity holds all non-slot spending fixed.
    Incomplete, duplicate, or inconsistent inputs raise ValueError.
    """
    try:
        numerator, denominator = rate
        _need(type(numerator) is int and numerator >= 0 and type(denominator) is int and denominator > 0,
              "original rate")
        _need(bool(ext) and bool(labels) and len(ext) == len(stream), "stream cardinality")
        for index, label in enumerate(labels):
            _match(label, j=index)
            _need(type(label["overlapFen"]) is int and label["overlapFen"] >= 0, "external transfer overlap")
        total, lanes, stops = Counter(), defaultdict(Counter), defaultdict(Counter)
        orders = set()
        seen = bytearray(len(ext))
        bills = []
        for index, bus in enumerate(buses):
            lane, point, stats, bill = _carrier(bus, index, ext, stream, labels, numerator, denominator, orders, seen)
            _merge(total, stats)
            _merge(lanes[lane], stats)
            _merge(stops[point], stats)
            bills.append(bill)
        _need(len(orders) == len(ext) and all(seen), "incomplete manifest coverage")
        aggregate = _summary(total, SALARY_FEN)
        aggregate["quote"] = _quote(bills, aggregate["revenueFen"] - aggregate["otherFixedFen"], numerator, denominator)
        return dict(totals=aggregate, lane={key: _summary(lanes[key], None) for key in sorted(lanes)},
                    stop={key: _summary(stops[key], None) for key in sorted(stops)})
    except (AttributeError, IndexError, KeyError, TypeError, ZeroDivisionError):
        raise ValueError("EXT ledger: invalid receipt structure") from None
