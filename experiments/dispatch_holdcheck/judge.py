"""Independently reconstruct releases from an audited R and local certificates.

No optimizer, selection routine, registration output or file access.  R's prior
policy review is upstream. Here we also audit its physical release history.
"""
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout, reproduce
from experiments.linyi_shadow_fill import review


def _exit(c, slot, coords):
    return slot*c["step"] + c["response"] + c["gate"] + c["work"] + len(coords)*c["each"]


def _load(case, ids, coords, checked):
    """Memoize only byte-for-byte equivalent integer manifests within this case."""
    group = tuple(ids)
    boxes = tuple(tuple(p) for p in coords)
    require(group and all(type(i) is int and i in case.customers for i in group)
            and group == tuple(sorted(set(group))), "invalid ticket group")
    require(all(len(p) == 9 and all(type(v) is int for v in p) for p in boxes), "box columns")
    load = group, boxes
    if load not in checked:
        check_layout(case, group, boxes)
        require(sum(case.ledger[i][0] for i in group) == len(boxes), "manifest quantity")
        checked.add(load)
    return load


def _times(path, c):
    out = {}
    for t, (ids, coords) in path.items():
        require(out.keys().isdisjoint(ids), "duplicate departure")
        out.update(dict.fromkeys(ids, _exit(c, t, coords)))
    return out


def _route(data, c, path):
    case, scans, days = data
    pending = list(range(1, len(scans)+1))
    require(len(path) <= case.count, "truck quota")
    free = 0
    for t, (ids, coords) in sorted(path.items()):
        tick = t*c["step"]
        require(type(t) is int and free <= tick < days*DAY+c["due"], "calendar or dock")
        require(pending and pending[0] == ids[0] and set(ids) <= set(pending[:len(ids)+1]),
                "head or skip limit")
        free = _exit(c, t, coords)
        require(free < tick+c["step"], "dock spans slots")
        for i in ids:
            require(scans[i-1]+c["ready"] <= tick and free <= scans[i-1]+c["due"], "service window")
            pending.remove(i)
    return _times(path, c)


def _baseline(data, c, ref, checked):
    case, scans, days = data
    calendar = range(0, days*DAY+c["due"], c["step"])
    require(len(ref) == len(calendar) and sorted(scans) == list(scans)
            and all(type(s) is int and 0 <= s < days*DAY for s in scans)
            and case.ledger.keys() == case.customers.keys() == set(range(1, len(scans)+1)),
            "R coverage")
    base = {}
    for k, row in enumerate(ref):
        require(_same_record(row["slot"], k) and _same_record(row["budget"], case.count-len(base))
                and bool(row["sent"]) == (row["action"] == "SEND"), "R slot or quota")
        if row["sent"]:
            base[k] = _load(case, row["sent"], row["layout"], checked)
            require(_same_record(row["exit"], _exit(c, k, row["layout"])), "R exit")
    return base


def _branch(data, c, ref, queries, budget, k, suffix, checked):
    """Find the unique already-known first certificate, then replay every F query."""
    case, scans, _ = data
    past = {i for row in ref[:k] for i in row["sent"]}
    first = [i for i, s in enumerate(scans, 1) if i not in past and s+c["ready"] <= k*c["step"]]
    require(first and _same_record(ref[k]["certified"], first) and ref[k]["ready"] == len(first),
            "WAIT must certify all ready tickets")
    proofs = [q["result"]["layout"] for q in queries if q["slot"] <= k and q["scope"] == "real"
              and q["result"]["verdict"] == "PLACED" and _same_record(q["tickets"], first)]
    require(len(proofs) == 1, "missing or ambiguous WAIT proof")
    advance = dict(ref[k], action="SEND", why="ADVANCE", sent=first, layout=proofs[0],
                   exit=_exit(c, k, proofs[0]))
    review.validate(*data, c, "F", suffix, budget, 128, ref, ref[:k]+[advance])
    rows = [advance, *suffix]
    path = {r["slot"]: _load(case, r["sent"], r["layout"], checked) for r in rows if r["sent"]}
    return rows, path


def _first_return(base, path, c, k, last, blocked=()):
    """Return (first rejoin, last inspected slot), even on an early veto."""
    regular, other = {}, {}
    for t in range(k, last+1):
        if t in blocked:
            return None, t
        if t in base:
            regular[t] = base[t]
        if t in path:
            other[t] = path[t]
        old, new = _times(regular, c), _times(other, c)
        if any(i not in new or new[i] > v for i, v in old.items()):
            return None, t
        if t > k and len(regular) == len(other) and old.keys() == new.keys():
            return t, t
    return None, last


def _replace(base, k, end, path):
    result = {t: v for t, v in base.items() if not k <= t <= end}
    result.update({t: v for t, v in path.items() if k <= t <= end})
    return result


def _witness(case, group, stages, boxes):
    """Replay the original placement. Later searches supply witnesses, never infeasibility proofs."""
    status, _, layout = reproduce(case, group)
    require(stages and stages[0] == dict(method="ORIGINAL", status=status), "W initial stage")
    if status == "PLACED":
        require(len(stages) == 1 and _same_record(boxes, layout), "W original witness")
        return
    require(status == "UNRESOLVED" and len(stages) in (2, 3), "W retry")
    for j, item in enumerate(stages[1:], 1):
        solved = j == len(stages)-1 and boxes is not None
        require(item["method"] == ("corner" if j == 1 else "slicing")
                and item["status"] == ("FEASIBLE" if solved else "UNKNOWN")
                and type(item["nodes"]) is int and 0 <= item["nodes"] <= 297216, "W stage budget")
    require(boxes is not None or len(stages) == 3, "W incomplete retry")


def _offer(data, c, ref, base, original, offer, checked):
    case, scans, _ = data
    k, h, end = offer["start"], offer["horizon"], offer["end"]
    past = {i for r in ref[:k] for i in r["sent"]}
    ids = [i for i, s in enumerate(scans, 1) if i not in past and s <= (k+h)*c["step"]]
    require(_same_record(offer["local_ids"], ids), "W information window")

    def public(i):
        require(type(i) is int and 1 <= i <= len(ids), "W local ticket")
        return ids[i-1]

    attempts = offer["attempts"]
    missing = sum(a["layout"] is None for a in attempts)
    require(len(attempts) <= 16 and _same_record(offer["unknown"], missing)
            and (not offer["cap"] or (len(attempts) == 16 and end is None)), "W budget")
    proofs = {}
    attempted = set()
    for j, attempt in enumerate(attempts):
        group = [public(i) for i in attempt["tickets"]]
        require(group and group == sorted(set(group)) and tuple(group) not in attempted,
                "W attempted tickets")
        attempted.add(tuple(group))
        coords = attempt["layout"]
        boxes = None if coords is None else [[public(i), *values] for i, *values in coords]
        _witness(case, group, attempt["attempts"], boxes)
        if boxes is not None:
            proofs[j] = _load(case, group, boxes, checked)
    if end is None:
        require(not offer["chosen"] and offer["saved_s"] == 0, "unclosed W")
        return None, {}
    require(type(end) is int and k < end <= min(k+h, len(ref)-1), "W horizon")
    path = {}
    for leg in offer["chosen"]:
        t, j = leg["slot"], leg["entry"]
        require(type(j) is int and j in proofs and type(t) is int and k <= t <= end and t not in path,
                "W certificate index or slot")
        path[t] = proofs[j]
    require(k in path and list(path[k][0]) == ref[k]["certified"], "W first truck")
    require(_first_return(base, path, c, k, end)[0] == end, "W first rejoin")
    exits = _route(data, c, _replace(base, k, end, path))
    saving = sum(original.values()) - sum(exits.values())
    require(saving > 0 and _same_record(offer["saved_s"], saving), "W saving")
    return end, path


def _compare(base, c, waits, k, common, f, w):
    """Compare through the later return, including unchanged trips on either side."""
    if any((f[0] or k) < j <= common for j in waits):
        return "LATER_DECISION"
    block = {t: load for t, load in base.items() if k <= t <= common}
    left, right = (_replace(block, k, end, path) if end is not None else block
                   for end, path in (f, w))
    old, new = _times(left, c), _times(right, c)
    require(len(left) == len(right) and old.keys() == new.keys(), "G common state")
    if any(new[i] > v for i, v in old.items()):
        return "LATER"
    return "EQUAL" if old == new else "APPLY"


def _reconstruct(mode, base, c, alternatives):
    changes, decisions = [], []
    expected = base
    resume = 0
    for k, (f, w, touched, checks, offer) in sorted(alternatives.items()):
        if k < resume:
            continue
        f_end = f[0] if mode != "W" else None
        w_end = w[0] if mode != "F" else None
        common = max(f_end or k, w_end or k)
        if w_end is None:
            action = "F_ONLY" if mode == "F" else "NO_W"
        elif mode == "W":
            action = "APPLY"
        else:
            action = _compare(base, c, alternatives, k, common, f, w)
        choice = "W" if action == "APPLY" else ("F" if f_end is not None else None)
        decisions.append(dict(start=k, f_end=f_end, w_end=w_end, common=common, action=action,
                              selected=choice, f_touched=touched if mode != "W" else False,
                              f_queries=checks if mode != "W" else 0,
                              w_queries=len(offer["attempts"]) if mode != "F" else 0,
                              w_unknown=offer["unknown"] if mode != "F" else 0,
                              w_cap=offer["cap"] if mode != "F" else False))
        end, path = (w_end, w[1]) if choice == "W" else (f_end, f[1])
        if end is not None:
            changes.append([k, end, choice, common])
            expected = _replace(expected, k, end, path)
            resume = (common if choice == "W" else end)+1
    return changes, expected, decisions


def _meters(result):
    for mode, records in (("F", [r for suffix in result["branches"].values() for r in suffix]),
                          ("W", result["offers"])):
        meter = result["meters"][mode]
        calls = sum(len(r["queries" if mode == "F" else "attempts"]) for r in records)
        unknown = sum(r["unknown"] for r in records)
        capped = sum(r.get("fallback") == "CAP" if mode == "F" else r["cap"] for r in records)
        require(type(meter["ns"]) is int and meter["ns"] >= 0 and
                _same_record(meter, dict(ns=meter["ns"], queries=calls, unknown=unknown, caps=capped)),
                "aggregate query counts "+mode)


def _trajectory_counts(ref, branches, changes):
    # Search totals and diagnostics for the selected releases have different scopes.
    unknown = {r["slot"] for r in ref if r["unknown"]}
    cap = {r["slot"] for r in ref if r.get("fallback") == "CAP"}
    checks = 0
    for k, end, mode, _ in changes:
        if mode == "F":
            for r in branches[str(k)][:end-k]:
                if r["unknown"]:
                    unknown.add(r["slot"])
                if r["fallback"] == "CAP":
                    cap.add(r["slot"])
                checks += len(r["queries"])
    return dict(checks=checks, unknown_slots=len(unknown), cap_slots=len(cap), cover_failure=0)


def validate(data, c, ref, queries, budget, result):
    """Return only public ticket -> simulated exit second for R and 18 alternatives."""
    checked = set()
    base = _baseline(data, c, ref, checked)
    out = {"R": _route(data, c, base)}
    waits = [k for k, row in enumerate(ref) if row["action"] == "WAIT"]
    require(set(result["branches"]) == {str(k) for k in waits}, "F coverage")
    require(_same_record([[o["start"], o["horizon"]] for o in result["offers"]],
                         [[k, h] for k in waits for h in range(6)]), "W coverage")
    require(set(result["plans"]) == {m+str(h) for m in "FWG" for h in range(6)}, "plan coverage")
    choices = [{} for _ in range(6)]
    offers = iter(result["offers"])
    for k in waits:
        rows, path = _branch(data, c, ref, queries, budget, k, result["branches"][str(k)], checked)
        blocked = {r["slot"] for r in rows if r["why"] in ("BLOCKED", "NO_TRUCK", "RECOVER")
                   or r.get("fallback") == "CAP" or ref[r["slot"]].get("fallback") == "CAP"}
        for h, options in enumerate(choices):
            end, stop = _first_return(base, path, c, k, min(k+h, len(ref)-1), blocked)
            touched = any(r.get("unknown") or r.get("fallback") == "CAP"
                          for seq in (rows[:stop-k+1], ref[k:stop+1]) for r in seq)
            checks = sum(len(r.get("queries", ())) for r in rows[:stop-k+1])
            offer = next(offers)
            window = _offer(data, c, ref, base, out["R"], offer, checked)
            options[k] = ((end, path), window, touched, checks, offer)
    if "meters" in result:
        _meters(result)
    for h, options in enumerate(choices):
        for mode in "FWG":
            name = mode+str(h)
            row = result["plans"][name]
            changes, expected, decisions = _reconstruct(mode, base, c, options)
            require(_same_record(row["changes"], changes), "decision mismatch "+name)
            actual = {}
            for t, ids, boxes in row["loads"]:
                require(type(t) is int and t not in actual, "duplicate slot")
                actual[t] = _load(data[0], ids, boxes, checked)
            exits = _route(data, c, actual)
            require(actual == expected and len(actual) == len(base), "actual loads "+name)
            prior = out["F"+str(h)] if mode == "G" else out["R"]
            require(exits.keys() == prior.keys() and all(exits[i] <= v for i, v in prior.items()),
                    "changed unsent set or later ticket "+name)
            delta = [out["R"][i]-v for i, v in exits.items()]
            left = len(data[1])-len(exits)
            summary = dict(decisions=decisions, trips=len(actual), base_trips=len(base), unsent=left,
                           base_unsent=left, extra_missing=0, recovered=0, earlier=sum(d > 0 for d in delta),
                           later=0, max_delay_s=0, both_full=not left, saved_s=sum(delta))
            summary.update(_trajectory_counts(ref, result["branches"], changes))
            require(all(_same_record(row[key], value) for key, value in summary.items() if key in row),
                    "plan summary "+name)
            out[name] = exits
    return out
