"""Independently replay the six rules and check every recorded decision and load."""

from collections import Counter
from itertools import combinations
from math import prod

from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout, reproduce


def _same_record(actual, expected):
    # Plain equality would accept, for example, a boolean or float in place of an integer.
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _same_record(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _same_record(a, b) for a, b in zip(actual, expected)
        )
    return actual == expected


def _column_limits(case):
    limits = {}
    for key, kind in case.kinds.items():
        area = kind.length * kind.width
        supported_mass = area * kind.bearing7 // 100_000
        # Boxes of a given type have identical fragility, so a like-for-like pair is permitted.
        pair_ok = kind.height <= case.vehicle.height // 2 and kind.mass100 <= supported_mass
        limits[key] = (area, 2 if pair_ok else 1)
    return limits


def review(case, times, days, clock, arm, events):
    require(arm in ("V0", "V1", "G0", "G1", "F0", "F1"), "arm")
    require(type(days) is int and days >= 0, "observation days")
    for key in ("ready", "due", "step", "response", "gate", "work", "each"):
        value = clock.get(key)
        require(type(value) is int and value >= 0, "clock " + key)
    step = clock["step"]
    require(step > 0, "clock step")
    calendar = range(0, days * DAY + clock["due"], step)
    require(isinstance(events, (list, tuple)) and len(calendar) > 0 and len(events) == len(calendar),
            "coverage")
    ids = sorted(case.customers)
    require(ids == list(range(1, len(ids) + 1)) and set(ids) == case.ledger.keys(), "customer IDs")
    require(type(case.count) is int and case.count >= 0, "vehicle budget")
    scans = list(times)
    require(len(scans) == len(ids) and all(type(t) is int and 0 <= t <= calendar[-1] for t in scans),
            "clock coverage")
    require(scans == sorted(scans), "clock order")
    registered = dict(zip(ids, scans))
    ready_at = {i: registered[i] + clock["ready"] for i in ids}
    latest = {i: registered[i] + clock["due"] for i in ids}
    delay_to_dock = clock["response"] + clock["gate"]
    floor_area = case.vehicle.length * case.vehicle.width
    volume = floor_area * case.vehicle.height
    limits = _column_limits(case) if arm.startswith("F") else {}
    geometry = {}
    sent_at, delayed = {}, set()
    trips = dock_free = 0

    def layout(order):
        if order not in geometry:
            geometry[order] = reproduce(case, order)
        return geometry[order]

    def minimum_floor(order):
        counts = Counter()
        for ticket in order:
            counts.update(case.customers[ticket])
        area = 0
        for key, count in counts.items():
            footprint, layers = limits[key]
            area += footprint * ((count + layers - 1) // layers)
        return area

    def pick(pool, tick, base=(), extra=()):
        refusals = Counter()
        docking = max(dock_free, tick + delay_to_dock)
        for size in range(len(pool), 0, -1):
            # Choose at most one omission in the first size+1 tickets, in arrival order.
            for order in combinations(pool[:size + 1], size):
                if order[0] != pool[0]:
                    continue
                if base and (size <= len(base) or not all(i in order for i in base)
                             or not any(i in extra for i in order)):
                    continue
                units, mass, vol = map(sum, zip(*(case.ledger[i] for i in order)))
                if docking + clock["work"] + units * clock["each"] > min(latest[i] for i in order):
                    reason = "DEADLINE"
                elif mass > case.vehicle.payload100:
                    reason = "MASS"
                elif vol > volume:
                    reason = "VOLUME"
                elif arm.startswith("G"):
                    reason = layout(order)[0]
                elif arm.startswith("F") and minimum_floor(order) > floor_area:
                    reason = "FLOOR"
                else:
                    reason = "PLACED"
                if reason == "PLACED":
                    return order, dict(refusals)
                refusals[reason] += 1
        return (), dict(refusals)

    actions, stops = Counter(), Counter()
    checks = returns = bypasses = forecast_kept = forecast_not_kept = new_boarded = 0
    pending_test = None
    for tick, recorded in zip(calendar, events):
        require(type(recorded) is dict, f"event at slot {tick // step}")
        elapsed = recorded.get("ns")
        require(type(elapsed) is int and elapsed >= 0, "time record")
        visible = [i for i in ids if i not in sent_at and registered[i] <= tick]
        ready = [i for i in visible if ready_at[i] <= tick]
        extra = [i for i in visible if tick < ready_at[i] <= tick + step]
        budget = case.count - trips
        head = ready[0] if ready else None
        action = "NO_BUDGET" if ready else "EMPTY"
        chosen = proposed = forecast = ()
        rejected, forecast_rejections, returned = {}, {}, []
        if ready and budget:
            checks += 1
            chosen, rejected = pick(ready, tick)
            proposed = chosen
            while chosen:
                status, stats, placed = layout(chosen)
                if placed is not None:
                    break
                returned.append([chosen[-1], status])
                chosen = chosen[:-1]
            action = "SEND" if chosen else "BLOCKED"
            if chosen and arm.endswith("1") and head not in delayed and extra:
                forecast, forecast_rejections = pick(ready + extra, tick + step, chosen, extra)
                if forecast:
                    action = "WAIT"
                    delayed.add(head)

        expected = dict(slot=tick // step, budget=budget, ready=len(ready), pending=len(extra), head=head,
                        action=action, proposed=list(proposed), rejected=rejected, returned=returned,
                        certified=list(chosen), forecast=list(forecast), forecast_rejections=forecast_rejections,
                        sent=[], ns=elapsed)
        if action == "SEND":
            require(status == "PLACED" and budget > 0 and not set(chosen).intersection(sent_at), "release record")
            start = max(dock_free, tick + delay_to_dock)
            finish = start + clock["work"] + clock["each"] * len(placed)
            require(max(ready_at[i] for i in chosen) <= tick and finish <= min(latest[i] for i in chosen),
                    "time gate")
            expected.update(sent=list(chosen), dock=start, exit=finish, stats=stats, layout=placed)
        require(recorded.keys() == expected.keys(), f"event fields at slot {tick // step}")
        for key, value in expected.items():
            require(_same_record(recorded[key], value), f"event {key} at slot {tick // step}")

        if pending_test:
            required, additions = pending_test
            actual = set(expected["sent"])
            kept = required <= actual
            forecast_kept += int(kept)
            forecast_not_kept += int(not kept)
            new_boarded += int(not actual.isdisjoint(additions))
            pending_test = None
        if action == "WAIT":
            pending_test = (set(forecast), set(extra).intersection(forecast))
        actions[action] += 1
        stops.update(reason for _, reason in returned)
        returns += len(returned)
        if action == "SEND":
            check_layout(case, chosen, placed)
            bypasses += int(list(chosen) != ready[:len(chosen)])
            sent_at.update((i, finish) for i in chosen)
            trips += 1
            dock_free = finish

    require(not pending_test and forecast_kept + forecast_not_kept == actions["WAIT"], "wait accounting")
    left = [i for i in ids if i not in sent_at]
    boxes = sum(case.ledger[i][0] for i in sent_at)
    require(boxes == sum(len(e.get("layout", [])) for e in events), "lost units")
    require(boxes + sum(case.ledger[i][0] for i in left) == sum(row[0] for row in case.ledger.values()),
            "closed inventory")
    waits = [finish - registered[i] for i, finish in sent_at.items()]
    return dict(full=not left, trips=trips, used_boxes=boxes, ontime=len(sent_at), late=0, unsent=left,
                wait_s=sum(waits), max_s=max(waits, default=None), elapsed_ns=sum(e["ns"] for e in events),
                decisions=len(events), active=checks, peak_ns=max(e["ns"] for e in events), returns=returns,
                return_reasons=dict(stops), bypasses=bypasses, holds=actions["WAIT"], actions=dict(actions),
                forecast_kept=forecast_kept, forecast_not_kept=forecast_not_kept, new_boarded=new_boarded)
