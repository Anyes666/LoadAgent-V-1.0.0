"""LY-EARLY-1.0 paired regression. Export service and differences only."""

import json
import re
from fractions import Fraction
from pathlib import Path

from experiments.linyi_rolling_v1 import effects as base


METHODS = ("G1", "E1", "T0")
PAIRS = (("G1", "E1"), ("G1", "T0"), ("T0", "E1"))


def _validate(panel):
    if any(not isinstance(k, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*[AB]", k)
           for k in panel):
        raise ValueError("expected public file identifiers with an A/B suffix")
    table = {}
    for key, records in sorted(panel.items()):
        table[key] = {}
        for method in METHODS:
            try:
                stats = records[method]
                trips, unknown, fallback, late = (stats[k] for k in ("trips", "unknown", "fallback", "late"))
                waits = stats["waits"]
            except (TypeError, KeyError) as exc:
                raise ValueError(f"missing scores for {key}/{method}") from exc
            if not all(base._nonnegative_int(n) for n in (trips, unknown, fallback, late)):
                raise ValueError(f"invalid count for {key}/{method}")
            if late:
                raise ValueError(f"late departures violate the replay contract for {key}/{method}")
            if not isinstance(waits, (list, tuple)) or not waits or any(
                    n is not None and not base._nonnegative_int(n) for n in waits):
                raise ValueError(f"invalid waits for {key}/{method}")
            unsent = [i for i, wait in enumerate(waits, 1) if wait is None]
            if stats.get("unsent", unsent) != unsent or stats.get("full", not unsent) != (not unsent):
                raise ValueError(f"inconsistent ticket ledger for {key}/{method}")
            table[key][method] = base.Outcome(trips, tuple(waits), unknown, fallback)
        if len({len(row.waits) for row in table[key].values()}) != 1:
            raise ValueError(f"unaligned ticket vectors for {key}")
    return table


def _service(cases):
    lost = [k for k, row in cases.items() if row["control_full"] and not row["candidate_full"]]
    restored = [k for k, row in cases.items() if not row["control_full"] and row["candidate_full"]]
    lost_tickets = sum(len(row["lost"]) for row in cases.values())
    return {
        "combinations": len(cases), "tickets": sum(row["tickets"] for row in cases.values()),
        "control_complete": sum(row["control_full"] for row in cases.values()),
        "candidate_complete": sum(row["candidate_full"] for row in cases.values()),
        "common_complete": sum(row["control_full"] and row["candidate_full"] for row in cases.values()),
        "lost_complete": lost, "restored_complete": restored,
        "lost_tickets": lost_tickets,
        "restored_tickets": sum(len(row["restored"]) for row in cases.values()),
        "control_unsent": sum(len(row["control_unsent"]) for row in cases.values()),
        "candidate_unsent": sum(len(row["candidate_unsent"]) for row in cases.values()),
        "passed": bool(cases) and not (lost or lost_tickets),
    }


def _checks(trips, wait, longer):
    return {"nonempty": trips is not None, "no_extra_trips": trips is not None and trips >= 0,
            "shorter_file_mean": wait is not None and wait > 0, "no_longer_max": not longer}


def _scope(keys, values, deltas):
    # The original distributions use Fraction through both averaging stages and deletion.
    metrics = {m: base._distribution({k: values[k][m] for k in keys}) for m in base.METRICS}
    changes = [value for k in keys for value in deltas[k]]
    longer = [k for k in keys if values[k]["longest_wait_s"] < 0]
    trips, wait = metrics["trips"], metrics["mean_wait_s"]
    checks = _checks(trips["total"], wait["file_mean"], longer)
    left_out = {}
    for file, row in wait["by_file"].items():
        remaining = [k for k in keys if k[:-1] != file]
        saved = trips["by_file"][file]["leave_out_total"]
        improved = row["leave_out_file_mean"]
        after = _checks(saved, improved, [k for k in longer if k[:-1] != file])
        left_out[file] = {
            "remaining_combinations": len(remaining), "remaining_files": len(wait["by_file"]) - 1,
            "remaining_tickets": sum(len(deltas[k]) for k in remaining),
            "saved_trips": saved, "mean_wait_saved_s": improved, **after, "passed": all(after.values()),
        }
    seconds = metrics["ticket_wait_s"]["total"]
    result = {
        "combinations": keys, "files": len(left_out), "tickets": len(changes), "metrics": metrics,
        "ticket_changes": base._ticket_changes(changes),
        "ticket_weighted_mean_wait_saved_s": Fraction(seconds, len(changes)) if changes else None,
        "longest_wait_increased": longer, "checks": checks, "passed": all(checks.values()),
        "leave_out": left_out, "leave_out_failures": [f for f, row in left_out.items() if not row["passed"]],
        "leave_out_wait_failures": [f for f, row in left_out.items() if not row["shorter_file_mean"]],
    }
    if keys and trips["total"] > 0:
        result["extra_ticket_hours_per_trip_saved"] = Fraction(-seconds, 3600 * trips["total"])
    return result


def _compare(table, control, candidate, exports):
    cases, values, deltas = {}, {}, {}
    for key, methods in table.items():
        old, new = methods[control], methods[candidate]
        clean = not (old.unknown or old.fallback or new.unknown or new.fallback)
        tag = dict(control=control, candidate=candidate, combination=key, clean=clean)
        before = {n for n, w in enumerate(old.waits, 1) if w is None}
        after = {n for n, w in enumerate(new.waits, 1) if w is None}
        missing = dict(control_unsent=sorted(before), candidate_unsent=sorted(after),
                       lost=sorted(after - before), restored=sorted(before - after))
        row = dict(**tag, tickets=len(old.waits), control_full=old.full, candidate_full=new.full)
        cases[key] = {**row, **missing}
        exports["service"].append({**row, **{k: " ".join(map(str, v)) for k, v in missing.items()}})
        if before or after:
            continue
        savings = [a - b for a, b in zip(old.metrics(), new.metrics(), strict=True)]
        values[key] = dict(zip(base.METRICS, savings, strict=True))
        shifts = [a - b for a, b in zip(old.waits, new.waits, strict=True)]
        deltas[key] = shifts
        exports["paired"].append({**tag, "tickets": len(shifts), **base._ticket_changes(shifts),
                                  **dict(zip(base.SAVED_METRICS, savings, strict=True))})
        exports["tickets"].extend(dict(**tag, public_ticket=i, wait_saved_s=v)
                                  for i, v in enumerate(shifts, 1))
    return cases, values, deltas


def _combination_rows(panel, table):
    for key, methods in table.items():
        for method, record in methods.items():
            stats = panel[key][method]
            unsent = record.waits.count(None)
            yield dict(combination=key, method=method, complete=record.full, trips=record.trips,
                       unknown=record.unknown, budget_fallback=record.fallback,
                       ontime=len(record.waits) - unsent, unsent=unsent, late=0,
                       used_boxes=stats.get("used_boxes"), left_boxes=stats.get("left_boxes"))


def _export(out, summary, exports):
    fields = {
        "combinations": ("combination", "method", "complete", "trips", "unknown", "budget_fallback",
                         "ontime", "late", "unsent", "used_boxes", "left_boxes"),
        "service": (*base.PAIR_COLUMNS, "tickets", "control_full", "candidate_full", "control_unsent",
                    "candidate_unsent", "lost", "restored"),
        "paired": (*base.PAIR_COLUMNS, "tickets", *base.SAVED_METRICS, *base.TICKET_CHANGES),
        "tickets": (*base.PAIR_COLUMNS, "public_ticket", "wait_saved_s"),
        "files": ("mode", "comparison", "scope", "metric", "public_file", "mean", "direction",
                  "leave_out_total", "leave_out_file_mean"),
        "leave_out": ("mode", "comparison", "scope", "public_file", "remaining_combinations",
                      "remaining_files", "remaining_tickets", "saved_trips", "mean_wait_saved_s",
                      "nonempty", "no_extra_trips", "shorter_file_mean", "no_longer_max", "passed"),
    }
    for name, cols in fields.items():
        base._write_csv(out / f"effects_{name}.csv", cols, exports[name])
    rendered = json.dumps(summary, default=float, ensure_ascii=False, indent=2, allow_nan=False)
    (out / "effects_summary.json").write_text(rendered + "\n", encoding="utf-8")
    return json.loads(rendered)


def analyze(panel, out: Path):
    """Score aligned public ticket vectors. Caller verifies cohort, replay and feasibility."""
    table = _validate(panel)
    summary = {
        "evaluated_combinations": list(table), "primary": "G1_E1",
        "positive_difference": "control minus candidate",
        "clean_rule": "both arms of this pair have zero unresolved queries and zero budget fallbacks",
        "scope_rule": "pairwise complete only, both requires A and B, average clocks within file first",
        "gate_rule": "service on all eligible rows and all four complete scopes pass; empty fails",
        "leave_out_rule": "remove the entire source file from one complete scope; descriptive only",
        "sensitivity": {},
    }
    exports = dict(combinations=_combination_rows(panel, table), service=[], paired=[], tickets=[],
                   files=[], leave_out=[])
    for mode in ("all", "clean"):
        summary[mode] = {"service": {}, "pairs": {}, "gates": {}}
    for control, candidate in PAIRS:
        name = f"{control}_{candidate}"
        cases, values, deltas = _compare(table, control, candidate, exports)
        clean = {k: row for k, row in cases.items() if row["clean"]}
        summary["sensitivity"][name] = {
            "clean_combinations": list(clean), "excluded_combinations": [k for k in cases if k not in clean],
            "lost_from_complete_intersections": [k for k in values if k not in clean],
        }
        for mode, sample in (("all", cases), ("clean", clean)):
            service = _service(sample)
            summary[mode]["service"][name] = service
            scopes = {}
            for scope, keys in base._split([k for k in sample if k in values]).items():
                section = _scope(keys, values, deltas)
                scopes[scope] = section
                tag = dict(mode=mode, comparison=name, scope=scope)
                exports["leave_out"].extend(dict(**tag, public_file=f, **row)
                                            for f, row in section["leave_out"].items())
                for metric, distribution in section["metrics"].items():
                    exports["files"].extend(dict(**tag, metric=metric, public_file=f, **row)
                                            for f, row in distribution["by_file"].items())
            summary[mode]["pairs"][name] = scopes
            checks = {"service": service["passed"], **{k: v["passed"] for k, v in scopes.items()}}
            summary[mode]["gates"][name] = {"checks": checks, "passed": all(checks.values())}
    return _export(Path(out), summary, exports)
