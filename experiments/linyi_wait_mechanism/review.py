"""Independently verify a G1 trace with one reference wait replaced by dispatch."""

from collections import Counter
from itertools import combinations
import gzip
import json

from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_six_recheck.journal import parse
from experiments.linyi_six_recheck.review import RESULT_FIELDS


DIRECT_REFUSALS = {"DEADLINE", "MASS", "VOLUME"}
GEOMETRY_REFUSALS = {"MASS", "VOLUME", "DIMENSION", "FLOOR", "NO_PACKING", "UNRESOLVED"}


def _options(pool, base=(), extra=()):
    for size in range(len(pool), 0, -1):
        for order in combinations(pool[:size + 1], size):
            if order[0] != pool[0]:
                continue
            if base and (size <= len(base) or not all(i in order for i in base)
                         or not any(i in extra for i in order)):
                continue
            yield order


def _without_time(event):
    return {key: value for key, value in event.items() if key != "ns"}


def _reference_forecast(ref, options, direct_refusal, geometry):
    """Check the archived forecast's eligibility without making a new query."""
    forecast = ref.get("forecast")
    require(type(forecast) is list and forecast and all(type(i) is int for i in forecast),
            "reference forecast")
    recorded = ref.get("forecast_rejections")
    require(type(recorded) is dict and all(key in DIRECT_REFUSALS | GEOMETRY_REFUSALS
                                          and type(count) is int and count > 0
                                          for key, count in recorded.items()), "reference forecast rejections")
    known = Counter()
    unobserved = 0
    target = tuple(forecast)
    for order in options:
        reason = direct_refusal(order)
        if not reason and order in geometry:
            reason = geometry[order][0]
        if order == target:
            require(reason in (None, "PLACED"), "reference forecast infeasible")
            break
        require(reason != "PLACED", "reference forecast skipped known placement")
        if reason is None:
            unobserved += 1
        else:
            known[reason] += 1
    else:
        raise ValueError("reference forecast ineligible")
    residual = Counter(recorded)
    residual.subtract(known)
    require(all(count >= 0 and (not count or key in GEOMETRY_REFUSALS - DIRECT_REFUSALS)
                for key, count in residual.items()) and sum(residual.values()) == unobserved,
            "reference forecast rejection counts")


def read_branch(path, scans, step):
    """Bind every first query to the exact epoch as well as its order and visible set."""
    candidate_slots = []

    def records():
        slot = None
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                kind, data = json.loads(line)
                if kind == "slot_start":
                    slot = data
                if kind == "candidate":
                    candidate_slots.append(slot)
                yield kind, data

    events, candidates = parse(records(), scans, step)
    return events, candidates, candidate_slots


def validate(case, scans, days, clock, cut, events, candidates, budget, reference, candidate_slots=None):
    """Rebuild each decision, using only first-query loading results from this branch.

    The caller supplies a separately audited baseline. Its WAIT geometry is not
    replayed at the cut, where the intervention suppresses the forecast entirely.
    """
    require(type(days) is int and days >= 0, "observation days")
    for key in ("ready", "due", "step", "response", "gate", "work", "each"):
        value = clock.get(key)
        require(type(value) is int and value >= 0, "clock " + key)
    step = clock["step"]
    require(step > 0, "clock step")
    calendar = range(0, days * DAY + clock["due"], step)
    require(type(cut) is int and 0 <= cut < len(calendar), "intervention slot")
    require(isinstance(events, (list, tuple)) and len(events) == len(calendar), "coverage")
    require(isinstance(reference, (list, tuple)) and len(reference) == len(events), "reference coverage")
    require(type(candidates) is list, "candidate journal")
    if candidate_slots is not None:
        require(len(candidate_slots) == len(candidates), "query slot coverage")
    ids = sorted(case.customers)
    require(ids == list(range(1, len(ids) + 1)) and set(ids) == case.ledger.keys(), "customer IDs")
    require(type(case.count) is int and case.count >= 0, "vehicle budget")
    scans = list(scans)
    require(len(scans) == len(ids) and all(type(t) is int and 0 <= t <= calendar[-1] for t in scans),
            "clock coverage")
    require(scans == sorted(scans), "clock order")
    registered = dict(zip(ids, scans))
    ready_at = {i: registered[i] + clock["ready"] for i in ids}
    latest = {i: registered[i] + clock["due"] for i in ids}
    delay_to_dock = clock["response"] + clock["gate"]
    volume = case.vehicle.length * case.vehicle.width * case.vehicle.height
    geometry = {}
    cursor = 0
    sent_at, delayed = {}, set()
    trips = dock_free = 0

    def layout(order):
        nonlocal cursor
        if order not in geometry:
            require(cursor < len(candidates), "missing candidate check")
            if candidate_slots is not None:
                require(type(candidate_slots[cursor]) is int and candidate_slots[cursor] == slot, "query slot")
            entry = candidates[cursor]
            require(type(entry) is dict and entry.keys() == {"tickets", "ns", "result"}, "candidate fields")
            require(_same_record(entry["tickets"], list(order)), "candidate order or coverage changed")
            require(type(entry["ns"]) is int and entry["ns"] >= 0, "candidate time record")
            data = entry["result"]
            require(type(data) is dict and data.keys() == RESULT_FIELDS, "candidate result fields")
            result = Result(**data)
            require(result.layout is None or (type(result.layout) is list and all(
                type(box) is list and len(box) == 9 and all(type(value) is int for value in box)
                for box in result.layout
            )), "candidate layout record")
            audit_result(case, order, result, budget)
            geometry[order] = result.contract()
            cursor += 1
        return geometry[order]

    def direct_refusal(order, tick):
        units, mass, cube = map(sum, zip(*(case.ledger[i] for i in order)))
        start = max(dock_free, tick + delay_to_dock)
        if start + clock["work"] + units * clock["each"] > min(latest[i] for i in order):
            return "DEADLINE"
        if mass > case.vehicle.payload100:
            return "MASS"
        if cube > volume:
            return "VOLUME"

    def pick(pool, tick, base=(), extra=()):
        refusals = Counter()
        for order in _options(pool, base, extra):
            reason = direct_refusal(order, tick) or layout(order)[0]
            if reason == "PLACED":
                return order, dict(refusals)
            refusals[reason] += 1
        return (), dict(refusals)

    actions = Counter()
    checks = bypasses = forecast_kept = forecast_not_kept = new_boarded = 0
    pending_test = None
    for slot, (tick, event) in enumerate(zip(calendar, events)):
        require(type(event) is dict, f"event at slot {slot}")
        elapsed = event.get("ns")
        require(type(elapsed) is int and elapsed >= 0, "time record")
        visible = [i for i in ids if i not in sent_at and registered[i] <= tick]
        ready = [i for i in visible if ready_at[i] <= tick]
        extra = [i for i in visible if tick < ready_at[i] <= tick + step]
        remaining = case.count - trips
        head = ready[0] if ready else None
        action = "NO_BUDGET" if ready else "EMPTY"
        chosen = forecast = ()
        rejected, forecast_rejections = {}, {}
        if ready and remaining:
            checks += 1
            chosen, rejected = pick(ready, tick)
            action = "SEND" if chosen else "BLOCKED"
        can_wait = chosen and head not in delayed and extra
        if can_wait and slot != cut:
            forecast, forecast_rejections = pick(ready + extra, tick + step, chosen, extra)
            if forecast:
                action = "WAIT"
                delayed.add(head)

        expected = dict(slot=slot, budget=remaining, ready=len(ready), pending=len(extra), head=head,
                        action=action, proposed=list(chosen), rejected=rejected, returned=[],
                        certified=list(chosen), forecast=list(forecast), forecast_rejections=forecast_rejections,
                        sent=[], ns=elapsed)
        if slot == cut:
            ref = reference[slot]
            require(type(ref) is dict and ref.get("action") == "WAIT" and can_wait, "reference wait")
            require(type(ref.get("ns")) is int and ref["ns"] >= 0, "reference time record")
            _reference_forecast(ref, _options(ready + extra, chosen, extra),
                                lambda order: direct_refusal(order, tick + step), geometry)
            ref_expected = {**expected, "action": "WAIT", "forecast": ref["forecast"],
                            "forecast_rejections": ref["forecast_rejections"]}
            require(_same_record(_without_time(ref), _without_time(ref_expected)), "reference wait fields")
        if action == "SEND":
            status, stats, placed = layout(chosen)
            require(status == "PLACED" and remaining > 0 and not set(chosen).intersection(sent_at), "release record")
            start = max(dock_free, tick + delay_to_dock)
            finish = start + clock["work"] + clock["each"] * len(placed)
            require(max(ready_at[i] for i in chosen) <= tick and finish <= min(latest[i] for i in chosen),
                    "time gate")
            expected.update(sent=list(chosen), dock=start, exit=finish, stats=stats, layout=placed)
        require(event.keys() == expected.keys(), f"event fields at slot {slot}")
        for key, value in expected.items():
            require(_same_record(event[key], value), f"event {key} at slot {slot}")
        if slot < cut:
            ref = reference[slot]
            require(type(ref) is dict and _same_record(_without_time(event), _without_time(ref)),
                    f"reference prefix at slot {slot}")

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
        if action == "SEND":
            check_layout(case, chosen, placed)
            bypasses += int(list(chosen) != ready[:len(chosen)])
            sent_at.update((i, finish) for i in chosen)
            trips += 1
            dock_free = finish

    require(cursor == len(candidates), "unused candidate check")
    require(not pending_test and forecast_kept + forecast_not_kept == actions["WAIT"], "wait accounting")
    left = [i for i in ids if i not in sent_at]
    boxes = sum(case.ledger[i][0] for i in sent_at)
    require(boxes == sum(len(e.get("layout", [])) for e in events), "lost units")
    require(boxes + sum(case.ledger[i][0] for i in left) == sum(row[0] for row in case.ledger.values()),
            "closed inventory")
    waits = [finish - registered[i] for i, finish in sent_at.items()]
    return dict(full=not left, trips=trips, used_boxes=boxes, ontime=len(sent_at), late=0, unsent=left,
                wait_s=sum(waits), max_s=max(waits, default=None), elapsed_ns=sum(e["ns"] for e in events),
                decisions=len(events), active=checks, peak_ns=max(e["ns"] for e in events), returns=0,
                return_reasons={}, bypasses=bypasses, holds=actions["WAIT"], actions=dict(actions),
                forecast_kept=forecast_kept, forecast_not_kept=forecast_not_kept, new_boarded=new_boarded)
