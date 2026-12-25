"""Post-hoc equal-size alternatives in completed G1 histories. No online API.

The caller supplies the frozen panel in memory. Only anonymous ticket numbers,
slot indices, relative departure changes and public cargo can leave this module.
"""
import csv
import io
import json
from collections import Counter
from hashlib import sha256
from itertools import combinations

import ortools

from experiments.linyi_floor_check.inputs import protected
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_loading_check.checker import Budget, Result
from experiments.linyi_loading_check.integration import audit_result, trial
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_six_recheck.inputs import DESIGN, pin
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_six_recheck.review import validate


SIX = "artifacts/linyi_six_recheck/RUN_20261217_020154_six/manifest.json"
CUTS = "artifacts/linyi_wait_mechanism/RUN_20261217_024823_one_hold/manifest.json"
TABLE = "acceptance/临沂数学模型与算法方案复核_20261217_032429/213班同票数备选证据.csv"
FIXED = {
    SIX: "1c3869a2295654ffc062f4b1cedc2f6df9a3c7d82b1c2bdea5b85e02f2a3d796",
    CUTS: "cac99c109d9a00d8a5fb5cefbd3851cc3218dc5553decfd3b1350bc0330c9c37",
    TABLE: "30bb778961d85563f73dfb1c2270ac36ada39f079466ce9f17ce98b7baef485f",
    "experiments/linyi_six_recheck/design.json": DESIGN,
}
VERDICTS = ("PLACED", "INFEASIBLE", "UNRESOLVED")
OLD = (*VERDICTS, "NO_RECORD")
STATUS = ("HAS_ALTERNATIVE", "NO_ALTERNATIVE", "UNRESOLVED")
POSITIVE = {("382A", 12): (47, 43), ("383A", 10): (57, 54), ("412A", 10): (48, 44),
            ("412A", 11): (52, 51), ("412B", 17): (46, 42)}
NEGATIVE = {("441A", 10): 9, ("442A", 6): 6, ("473A", 11): 7}


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _classify(counts):
    if counts["PLACED"]:
        return "HAS_ALTERNATIVE"
    if counts["UNRESOLVED"] or counts["NO_RECORD"]:
        return "UNRESOLVED"
    require(counts["INFEASIBLE"] > 0, "empty slot")
    return "NO_ALTERNATIVE"


def _frames(key, scans, events, clock):
    """Consume actual G1 shipments only. Hypothetical swaps never change this state."""
    gone = set()
    for e in events:
        if e["action"] != "SEND":
            continue
        now = e["slot"] * clock["step"]
        ready = [i for i, t in enumerate(scans, 1) if i not in gone and t + clock["ready"] <= now]
        sent = e["sent"]
        m = len(sent)
        require(len(ready) == e["ready"] and e["budget"] > 0 and
                ready[0] == sent[0] == e["head"] and sent == sorted(set(sent)) and
                set(sent) <= set(ready[:m+1]), "G1 queue drift")
        gone.update(sent)
        if 1 < m < len(ready):
            yield dict(key=key, slot=e["slot"], ready=ready, pending=e["pending"],
                       budget=e["budget"], sent=sent, boxes=e["stats"]["boxes"],
                       dock=e["dock"], exit=e["exit"])


def _pool(frame):
    """Include every omission except the actual shipment and omission of the head."""
    sent = frame["sent"]
    prefix = frame["ready"][:len(sent)+1]
    return [list(p) for p in combinations(prefix, len(sent)) if p[0] == prefix[0] and list(p) != sent]


def _history(inputs, clock):
    require(all(digest(ROOT/p) == h for p, h in FIXED.items()), "changed alternative reference")
    cfg, six, cuts = pin(), read(ROOT/SIX), read(ROOT/CUTS)
    require(cfg == six["parameters"] and _same_record(clock, cfg["clock"]) and
            cfg["geometry"] == cuts["parameters"]["checker"] == "LY-LOAD-CHECK-1.1" and
            ortools.__version__ == cfg["solver"]["version"] and cfg["solver"]["workers"] == 1 and
            all(cfg[k] == cuts["parameters"][k] for k in ("clock", "budget", "solver")) and
            all(m["status"] == "SUCCESS" and m["exit_code"] == 0 for m in (six, cuts)), "checker drift")
    require(all(digest(ROOT/p) == h for p, h in six["source_hashes"].items()), "six source drift")
    root = (ROOT/SIX).parent
    require(digest(root/"results.json") == six["outputs"]["results.json"], "six results drift")
    stats = read(root/"results.json")
    complete = sorted(k for k, v in stats.items() if v["G1"]["full"])
    require(len(inputs) == 80 and inputs.keys() == stats.keys() and len(complete) == 40, "panel")
    budget = Budget(**cfg["budget"])
    frames, old = [], {}
    branches = 0
    for key in complete:
        case, scans, days = inputs[key]
        for source, meta in ((SIX, six), (CUTS, cuts)):
            base = (ROOT/source).parent
            names = sorted(name for name in meta["outputs"] if name.startswith(f"traces/{key}_"))
            if source == SIX:
                require(len(names) == 6, "six coverage")
            else:
                branches += len(names)
            for name in names:
                require(digest(base/name) == meta["outputs"][name], "trace drift")
                arm = name.removeprefix(f"traces/{key}_").removesuffix(".jsonl.gz")
                events, candidates = read_trace(base, key, arm, scans, clock["step"])
                if arm == "G1":
                    checked = validate(case, scans, days, clock, arm, events, candidates, budget)
                    require(_same_record(protected(checked), stats[key][arm]), "G1 history drift")
                    frames.extend(_frames(key, scans, events, clock))
                # Keep only a digest for comparison after the new check. No search hints.
                for row in candidates:
                    identity = key[:-1], tuple(row["tickets"])
                    fingerprint = _hash(row["result"])
                    match = old.setdefault(identity, dict(source=f"{key}_{arm}",
                                                           verdict=row["result"]["verdict"],
                                                           sha256=fingerprint))
                    require(match["sha256"] == fingerprint, "inconsistent prior evidence")
    require(branches == 71 and len(frames) == 213 and sum(len(f["sent"])-1 for f in frames) == 1455,
            "historical coverage")
    return frames, old, budget


def _timing(case, scans, clock, frame, ids):
    boxes = sum(case.ledger[i][0] for i in ids)
    end = frame["dock"] + clock["work"] + boxes * clock["each"]
    # This fixed panel has ample slack for EVERY same-head substitution. A violation
    # indicates input drift and must stop the audit before the placement search.
    require(all(scans[i-1]+clock["ready"] <= frame["slot"]*clock["step"] and
                end <= scans[i-1]+clock["due"] for i in ids), "ready or deadline drift")
    return end - frame["exit"]


def _record(case, scans, clock, frame, ids, old, budget):
    delta = _timing(case, scans, clock, frame, ids)
    checked = trial(case, ids, budget)
    prior = old.get((frame["key"][:-1], tuple(ids)))
    return dict(key=frame["key"], slot=frame["slot"], prior=prior,
                exit_delta_s=delta, **checked)


def _review_slot(case, scans, clock, f, records, old, budget):
    """Reconstruct by omitted index, independent of the producer's combinations."""
    sent, key, slot = f["sent"], f["key"], f["slot"]
    m = len(sent)
    prefix = f["ready"][:m+1]
    others = [prefix[:j] + prefix[j+1:] for j in range(m, 0, -1)]
    others.remove(sent)
    counts, previous = Counter(), Counter()
    selected = known = None
    for ids, row in zip(others, records, strict=True):
        prior = old.get((key[:-1], tuple(ids)))
        require(row.keys() == {"key", "slot", "tickets", "ns", "result", "prior", "exit_delta_s", "before"}
                and row["key"] == key and type(row["slot"]) is int and row["slot"] == slot
                and _same_record(row["tickets"], ids) and _same_record(row["prior"], prior)
                and type(row["ns"]) is int and row["ns"] >= 0, "candidate identity or coverage")
        result = Result(**row["result"])
        require(audit_result(case, ids, result, budget) == row["before"], "legacy bound or layout")
        delta = (result.stats["boxes"] - f["boxes"]) * clock["each"]
        require(_same_record(delta, row["exit_delta_s"]) and
                f["exit"] + delta <= min(scans[i-1] for i in ids) + clock["due"], "departure")
        if prior:
            require(_hash(row["result"]) == prior["sha256"], "prior result changed")
        previous[prior["verdict"] if prior else "NO_RECORD"] += 1
        counts[result.verdict] += 1
        if result.verdict == "PLACED":
            require(ids > sent, "G1 skipped an earlier feasible list")
            selected = selected or ids
            if prior:
                require(POSITIVE[key, slot] == (f["boxes"], result.stats["boxes"]), "positive control")
                known = ids
        if (key, slot) in NEGATIVE:
            require(result.reason == "FLOOR" and m-1 == NEGATIVE[key, slot], "negative control")
    require(sum(counts.values()) == m-1, "slot coverage")
    return dict(key=key, slot=slot, ready=len(f["ready"]), pending=f["pending"], budget=f["budget"],
                sent=sent, boxes=f["boxes"], first_alternative=selected, known=known,
                prior_status=_classify(previous), status=_classify(counts),
                prior_counts={v: previous[v] for v in OLD}, counts={v: counts[v] for v in VERDICTS})


def _controls(slots):
    """Match the original table row by row, including all unknowns."""
    yes, no = set(), set()
    with (ROOT/TABLE).open(encoding="utf-8-sig", newline="") as src:
        table = csv.reader(src)
        next(table)
        for s, row in zip(slots, table, strict=True):
            key, slot, ready, size, sent, n, proof, bad, unknown, absent = row
            require((key, int(slot), int(ready), int(size), list(map(int, sent.split()))) ==
                    (s["key"], s["slot"], s["ready"], len(s["sent"]), s["sent"]), "static frame")
            require([s["prior_counts"][v] for v in OLD] == list(map(int, (n, bad, unknown, absent))),
                    "static prior counts")
            if s["known"]:
                require(s["known"] == list(map(int, proof.split()[1:])), "static positive list")
                yes.add((key, int(slot)))
            if s["prior_status"] == "NO_ALTERNATIVE":
                require(s["status"] == "NO_ALTERNATIVE", "negative control changed")
                no.add((key, int(slot)))
    require(yes == set(POSITIVE) and no == set(NEGATIVE), "control coverage")
    require([sum(s["prior_counts"][v] for s in slots) for v in OLD] == [5, 255, 10, 1185],
            "incomplete controls")


def _slot_table(slots):
    data = io.StringIO()
    writer = csv.writer(data, lineterminator="\n")
    writer.writerow(["组合", "班次序号_从0计", "已齐", "待齐", "余车额", "原G1实发", "原箱数",
                     "既有结论", "新结论", "可装", "已证不可行", "未定", "首张合格备选",
                     "首个位置行号_从1计", "末个位置行号_含"])
    line = 1
    for s in slots:
        last = line + len(s["sent"]) - 2
        writer.writerow([s["key"], s["slot"], s["ready"], s["pending"], s["budget"],
                         " ".join(map(str, s["sent"])), s["boxes"], s["prior_status"], s["status"],
                         *(s["counts"][v] for v in VERDICTS),
                         " ".join(map(str, s["first_alternative"] or [])), line, last])
        line = last + 1
    return data.getvalue().encode("utf-8-sig")


def _totals(slots):
    has = [s for s in slots if s["status"] == "HAS_ALTERNATIVE"]
    return dict(slots=len(slots), positions=sum(len(s["sent"])-1 for s in slots),
                slot_counts={k: sum(s["status"] == k for s in slots) for k in STATUS},
                prior_slot_counts={k: sum(s["prior_status"] == k for s in slots) for k in STATUS},
                verdicts={k: sum(s["counts"][k] for s in slots) for k in VERDICTS},
                prior_verdicts={k: sum(s["prior_counts"][k] for s in slots) for k in OLD},
                slots_with_unresolved=sum(s["counts"]["UNRESOLVED"] > 0 for s in slots),
                cases_with_alternative=len({s["key"] for s in has}),
                files_with_alternative=len({s["key"][:-1] for s in has}))


def _review(inputs, clock, out, history):
    frames, old, budget = history
    slots, reasons, methods = [], Counter(), Counter()
    fresh, checked_boxes = {}, 0
    with (out/"positions.jsonl").open(encoding="utf-8") as src:
        for f in frames:
            key = f["key"]
            case, scans, _ = inputs[key]
            batch = [json.loads(src.readline()) for _ in range(len(f["sent"])-1)]
            slots.append(_review_slot(case, scans, clock, f, batch, old, budget))
            for row in batch:
                r = row["result"]
                identity = key[:-1], tuple(row["tickets"])
                fingerprint = _hash(r)
                require(fresh.setdefault(identity, fingerprint) == fingerprint, "repeat check drift")
                checked_boxes += len(r["layout"] or [])
                reasons[r["reason"]] += 1
                methods[r["method"]] += 1
        require(not src.read(), "extra position records")
    _controls(slots)
    result = _totals(slots)
    require(sum(reasons.values()) == result["positions"], "position totals")
    result.update(by_profile={p: _totals([s for s in slots if s["key"].endswith(p)]) for p in ("A", "B")},
                  reasons=dict(reasons), methods=dict(methods), checked_boxes=checked_boxes,
                  unique_lists=len(fresh), checker="LY-LOAD-CHECK-1.1",
                  positions_sha256=digest(out/"positions.jsonl"), sources=FIXED)
    table = _slot_table(slots)
    result["slots_sha256"] = sha256(table).hexdigest()
    return result, table


def verify(inputs, clock, out):
    """Re-read the sealed traces, all witnesses and tallies without any solver calls.

    For CP-SAT negatives and UNKNOWN this checks the archived solver response
    contract and budgets. Reproducing a negative solve requires a fresh audit.
    """
    result, table = _review(inputs, clock, out, _history(inputs, clock))
    require((out/"slots.csv").read_bytes() == table and
            _same_record(read(out/"summary.json"), result), "alternative report mismatch")
    return result


def audit(inputs, clock, out, log):
    """Run one fresh frozen check per other position and verify the saved witnesses."""
    require(out.is_dir() and not any(out.iterdir()), "expected empty alternatives folder")
    history = _history(inputs, clock)
    frames, old, budget = history
    log("Verified 40 completed G1 histories. Checking all 1455 other positions.")
    n = 0
    with (out/"positions.jsonl").open("x", encoding="utf-8", newline="\n") as dst:
        for j, f in enumerate(frames, 1):
            case, scans, _ = inputs[f["key"]]
            for ids in _pool(f):
                row = _record(case, scans, clock, f, ids, old, budget)
                dst.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
                n += 1
            dst.flush()
            if j % 20 == 0 or j == len(frames):
                log(f"Alternative checks {j}/{len(frames)} slots, {n} positions")
    result, table = _review(inputs, clock, out, history)
    with (out/"slots.csv").open("xb") as dst:
        dst.write(table)
    with (out/"summary.json").open("x", encoding="utf-8") as dst:
        json.dump(result, dst, indent=2, ensure_ascii=False)
    require((out/"slots.csv").read_bytes() == table and
            _same_record(read(out/"summary.json"), result), "alternative report readback")
    log(f"Verified positions and historical controls. {result['slot_counts']}")
    return result
