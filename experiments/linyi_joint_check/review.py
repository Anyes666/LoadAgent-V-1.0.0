"""Independent replay checker. It never calls the decision implementation."""
from collections import Counter
from itertools import combinations
from math import prod

from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout, reproduce


def review(case, times, days, clock, arm, events):
    # The driver only calls this checker after closing a whole trace.
    ids = sorted(case.customers)
    registered = dict(zip(ids, times, strict=True))
    ready_at = {i: registered[i]+clock["ready"] for i in ids}
    latest = {i: registered[i]+clock["due"] for i in ids}
    geometry = {}
    sent_at, delayed = {}, set()
    trips = end = 0
    step = clock["step"]
    calendar = range(0, days*DAY+clock["due"], step)
    require(len(events) == len(calendar), "coverage")

    def layout(order):
        if order not in geometry:
            geometry[order] = reproduce(case, order)
        return geometry[order]

    def pick(pool, slot, base=(), extra=()):
        refusals = Counter()
        for n in range(len(pool), 0, -1):
            # Exactly n orders from the first n+1, lexicographic; discarding the head is forbidden.
            for order in combinations(pool[:n+1], n):
                if order[0] != pool[0]:
                    continue
                if base and (not all(i in order for i in base) or not any(i in extra for i in order)):
                    continue
                units, mass, vol = map(sum, zip(*(case.ledger[i] for i in order)))
                docking = max(end, slot+clock["response"]+clock["gate"])
                if docking+clock["work"]+units*clock["each"] > min(latest[i] for i in order):
                    reason = "DEADLINE"
                elif mass > case.vehicle.payload100:
                    reason = "MASS"
                elif vol > prod(case.vehicle[:3]):
                    reason = "VOLUME"
                elif arm in ("G0", "G1"):
                    reason = layout(order)[0]
                else:
                    reason = "PLACED"
                if reason == "PLACED":
                    return order, dict(refusals)
                refusals[reason] += 1
        return (), dict(refusals)

    actions = Counter()
    checks = returns = holes = forecast_fail = forecast_full = forecast_added = 0
    stops = Counter()
    pending_test = None
    for tick, e in zip(calendar, events):
        visible = [i for i in ids if i not in sent_at and registered[i] <= tick]
        ready = [i for i in visible if ready_at[i] <= tick]
        extra = [i for i in visible if tick < ready_at[i] <= tick+step]
        require((tick, case.count-trips, len(ready), len(extra), ready[0] if ready else None) ==
                (e["slot"]*step, e["budget"], e["ready"], e["pending"], e["head"]), "observable state")
        require(type(e["ns"]) is int and e["ns"] >= 0, "time record")
        chosen = fc = ()
        rv, fw, back = {}, {}, []
        action = "EMPTY" if not ready else "NO_BUDGET"
        if ready and trips < case.count:
            chosen, rv = pick(ready, tick)
            checks += 1
        require((list(chosen), rv) == (e["proposed"], e["rejected"]), "proposal or ranking")
        if ready and trips < case.count:
            while chosen and layout(chosen)[2] is None:
                back.append([chosen[-1], layout(chosen)[0]])
                chosen = chosen[:-1]
            action = "SEND" if chosen else "BLOCKED"
            if chosen and arm in ("V1", "G1") and chosen[0] not in delayed and extra:
                fc, fw = pick([i for i in visible if ready_at[i] <= tick+step], tick+step, chosen, extra)
                if fc:
                    action = "WAIT"
                    delayed.add(chosen[0])
        require((e["returned"], e["certified"], e["forecast"], e["forecast_rejections"], e["action"]) ==
                (back, list(chosen), list(fc), fw, action), "rollback or wait")
        if pending_test:
            needed, additions = pending_test
            actual = set(e["sent"])
            forecast_full += int(set(needed) <= actual)
            forecast_added += int(not actual.isdisjoint(additions))
            forecast_fail += int(not set(needed) <= actual)
            pending_test = None
        stops.update(k for _, k in back)
        returns += len(back)
        actions[action] += 1
        if action == "WAIT":
            pending_test = (fc, set(extra).intersection(fc))
        if action != "SEND":
            require(not e["sent"] and not set(("layout","dock","exit","stats")).intersection(e), "phantom trip")
            continue
        require(chosen and list(chosen) == e["sent"] and not set(chosen).intersection(sent_at), "manifest")
        status, stats, placed = layout(chosen)
        require(status == "PLACED" and (stats, placed) == (e["stats"], e["layout"]), "loading record")
        check_layout(case, chosen, placed)
        gate = tick+clock["response"]+clock["gate"]
        start = max(gate, end)
        finish = start+clock["work"]+clock["each"]*len(placed)
        require(start == e["dock"] and finish == e["exit"] and trips < case.count, "resources")
        require(max(ready_at[i] for i in chosen) <= tick and finish <= min(latest[i] for i in chosen), "time gate")
        holes += int(list(chosen) != ready[:len(chosen)])
        for i in chosen:
            sent_at[i] = finish
        trips += 1
        end = finish
    require(not pending_test and forecast_full+forecast_fail == actions["WAIT"], "wait accounting")
    left = sorted(set(ids)-set(sent_at))
    boxes = sum(case.ledger[i][0] for i in sent_at)
    require(boxes == sum(len(e.get("layout", [])) for e in events), "lost units")
    require(boxes + sum(case.ledger[i][0] for i in left) == sum(x[0] for x in case.ledger.values()), "closed inventory")
    waits = [finish-registered[i] for i, finish in sent_at.items()]
    return dict(full=not left, trips=trips, used_boxes=boxes, ontime=len(sent_at), late=0, unsent=left,
                wait_s=sum(waits), max_s=max(waits, default=None), elapsed_ns=sum(e["ns"] for e in events),
                decisions=len(events), active=checks, peak_ns=max(e["ns"] for e in events), returns=returns,
                return_reasons=dict(stops), bypasses=holes, holds=actions["WAIT"], actions=dict(actions),
                forecast_kept=forecast_full, forecast_not_kept=forecast_fail, new_boarded=forecast_added)
