"""Frozen H宽 (F), window (W) and dual protection (G) for one R journal.

Only the adapter sees the batch. F is simulated once per WAIT, in calendar
order. Each window gets an independent engine.cut view. The selector receives
the matching slices only, never the final score or the rest of either branch.
"""
import json
from time import perf_counter_ns

from experiments.linyi_notice import replay, signals
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_shadow_fill import fill, review
from experiments.linyi_window_plan import engine


HORIZONS = range(6)
F_CAP = 128


def _branch(data, c, ref, queries, k, budget, guard):
    """In-memory equivalent of replay.materialize, including the JSON boundary."""
    prefix = replay.kickoff(data[0], ref, queries, k, c)
    rows = fill.simulate(*data, c, "F", ref, prefix, budget, F_CAP, guard)
    rows = json.loads(json.dumps(rows, separators=(",", ":")))
    check = review.validate(*data, c, "F", rows, budget, F_CAP, ref, prefix)
    path = prefix + rows
    require(len(path) == len(ref) and sum(bool(r["sent"]) for r in path) == check["trips"],
            "incomplete F continuation")
    return path, rows


def _window(case, scans, c, ref, k, h, worker, guard):
    view, ids = engine.cut(case, scans, ref, k, h, c)
    settings = dict(nodes=297216, seed=0, per_offer=16)
    proposal = engine.plan(view, c, worker, settings, lambda: guard(True))
    proposal["local_ids"] = list(ids)
    end = proposal["end"]
    if end is None:
        return proposal, []
    require(k < end <= k+h and proposal["saved_s"] > 0, "invalid W interval")
    restored = engine.restore(proposal, ids, case, c)
    rows = [restored.get(t, dict(slot=t, sent=[], why="IDLE", exit=None,
                                 layout=[], unknown=0, fallback=None)) for t in range(k, end+1)]
    require(signals.return_end(ref[:end+1], ref[:k]+rows, k, end-k, False) == end,
            "invalid W return")
    return proposal, rows


def _detect(base, branch):
    """isolate.detect(strict=False). Unknown trials are reported, CAP still vetoes."""
    old, new = {}, {}
    trips = departures = checks = 0
    touched = False
    start = base[0]["slot"]
    for t, (a, b) in enumerate(zip(base, branch, strict=True), start):
        require(a["slot"] == b["slot"] == t, "misaligned F interval")
        checks += len(b.get("queries", ()))
        capped = a.get("fallback") == "CAP" or b.get("fallback") == "CAP"
        touched |= bool(capped or a.get("unknown") or b.get("unknown"))
        if capped or b["why"] in ("NO_TRUCK", "BLOCKED", "RECOVER"):
            return None, touched, checks
        trips += bool(a["sent"])
        departures += bool(b["sent"])
        for exits, row in ((old, a), (new, b)):
            for i in row["sent"]:
                require(i not in exits, "repeated F ticket")
                exits[i] = row["exit"]
        if any(i not in new or new[i] > due for i, due in old.items()):
            return None, touched, checks
        if trips == departures and old.keys() == new.keys() and t > start:
            return t, touched, checks
    return None, touched, checks


def _approve(base, candidate, intervening, c):
    """gate.approve with gate.price recomputed from certified coordinates."""
    if intervening:
        return "LATER_DECISION"
    n = sum(bool(r["sent"]) for r in candidate)
    if not n or n != sum(bool(r["sent"]) for r in base):
        return "COUNT"

    def leaving(rows):
        exits = {}
        fixed = c["gate"] + c["response"] + c["work"]
        for r in rows:
            for i in r["sent"]:
                require(i not in exits, "repeated gate ticket")
                exits[i] = r["slot"]*c["step"] + fixed + len(r["layout"])*c["each"]
        return exits

    old, new = leaving(base), leaving(candidate)
    if old.keys() != new.keys():
        return "SET"
    if any(new[i] > due for i, due in old.items()):
        return "LATER"
    return "EQUAL" if old == new else "APPLY"


def _select(method, c, base, branch, window, offer):
    """Return a local commitment and its evidence. Both blocks include their start."""
    k = base[0]["slot"]
    f_end, touched, checks = _detect(base, branch) if method != "W" else (None, False, 0)
    w_end = offer["end"] if method != "F" else None
    common = max(f_end or k, w_end or k)
    take = 0 if f_end is None else f_end-k+1
    action = "NO_W" if method != "F" else "F_ONLY"
    selected = "F" if take else None
    rows = branch[:take]
    if w_end is not None:
        span = base[:common-k+1]
        alternative = window + span[len(window):]
        if method == "G":
            # F already owns its closed interval. A later WAIT might need
            # observations beyond k+h, so never price its future decision.
            other = any(r["action"] == "WAIT" for r in span[(f_end or k)-k+1:])
            action = _approve(rows + span[take:], alternative, other, c)
        else:
            action = "APPLY"
        if action == "APPLY":
            selected, rows = "W", alternative
    end = w_end if selected == "W" else f_end
    change = [k, end, selected, common] if selected else None
    decision = dict(start=k, f_end=f_end, w_end=w_end, common=common, action=action,
                    selected=selected, f_touched=touched, f_queries=checks,
                    w_queries=len(offer["attempts"]) if method != "F" else 0,
                    w_unknown=offer["unknown"] if method != "F" else 0,
                    w_cap=offer["cap"] if method != "F" else False)
    return rows, change, decision


def _assemble(ref, paths, windows, method, h, c):
    actual = ref.copy()
    changes, decisions = [], []
    until = -1
    for k, path in paths.items():  # inserted strictly in calendar order
        if k <= until:
            continue
        offer, window = windows[k, h]
        rows, change, decision = _select(method, c, ref[k:k+h+1], path[k:k+h+1], window, offer)
        decisions.append(decision)
        if change:
            changes.append(change)
            until = k + len(rows) - 1
            actual[k:until+1] = rows
    return actual, changes, decisions


def run_case(data, c, ref, queries, worker, budget, guard):
    """Return JSON-ready public evidence, without exposing registration times."""
    case, scans, _ = data
    paths, branches, windows, plans = {}, {}, {}, {}
    meters = {x: dict(ns=0, queries=0, unknown=0, caps=0) for x in "FW"}
    for k, event in enumerate(ref):
        if event["action"] != "WAIT":
            continue
        guard()
        before = perf_counter_ns()
        paths[k], suffix = _branch(data, c, ref, queries, k, budget, guard)
        meters["F"]["ns"] += perf_counter_ns() - before
        branches[str(k)] = suffix
        for row in suffix:
            meters["F"]["queries"] += len(row["queries"])
            meters["F"]["unknown"] += row["unknown"]
            meters["F"]["caps"] += int(row["fallback"] == "CAP")
        for h in HORIZONS:
            guard()
            before = perf_counter_ns()
            windows[k, h] = _window(case, scans, c, ref, k, h, worker, guard)
            meters["W"]["ns"] += perf_counter_ns() - before
            offer, _ = windows[k, h]
            meters["W"]["queries"] += len(offer["attempts"])
            meters["W"]["unknown"] += offer["unknown"]
            meters["W"]["caps"] += int(offer["cap"])

    # Reuse only post-decision trajectory audits, never a placement query.
    audits = {}

    def audit(rows):
        key = tuple((r["slot"], tuple(r["sent"]), r["exit"], r.get("budget"),
                     tuple(map(tuple, r["layout"]))) for r in rows if r["sent"])
        if key not in audits:
            audits[key] = replay.audit(case, scans, c, rows)
        return audits[key]

    original = audit(ref)
    for h in HORIZONS:
        for method in "FWG":
            guard()
            rows, changes, decisions = _assemble(ref, paths, windows, method, h, c)
            actual = audit(rows)
            score = replay.score(original, actual, ref, rows)
            require(score["trips"] == score["base_trips"] and
                    score["extra_missing"] == score["recovered"] == score["later"] == 0,
                    "R service changed")
            if method == "F":
                protected = actual
            if method == "G":
                require(not replay.score(protected, actual, ref, rows)["later"], "G delayed F")
            if method == "W":
                require(score["saved_s"] == sum(windows[k, h][0]["saved_s"] for k, *_ in changes),
                        "W savings mismatch")
            loads = [[r["slot"], list(r["sent"]), list(map(list, r["layout"]))]
                     for r in rows if r["sent"]]
            plans[method+str(h)] = dict(changes=changes, decisions=decisions, loads=loads, **score)
    return dict(offers=[offer for offer, _ in windows.values()], branches=branches,
                plans=plans, meters=meters)
