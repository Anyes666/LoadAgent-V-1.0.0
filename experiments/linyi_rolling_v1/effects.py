"""Paired development-set statistics with positive differences denoting improvements."""

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, permutations
from pathlib import Path


FOUR = ("G0", "P", "T0", "J0")
METHODS = ("G1", *FOUR)
SCOPES = ("all", "A", "B", "both")
METRICS = ("trips", "ticket_wait_s", "mean_wait_s", "longest_wait_s")
SAVED_METRICS = tuple(f"saved_{metric}" for metric in METRICS)
INTERACTION_METRICS = tuple(f"interaction_{metric}" for metric in METRICS)
PAIR_COLUMNS = ("control", "candidate", "combination", "clean")
TICKET_CHANGES = ("earlier", "same", "later", "later_at_least_4h", "max_postponement_s")
EXTERNAL_CHECKS = ("data", "no_future_leakage", "loading", "deadline", "vehicle_quota")

# Frozen public keys from 八十组合全表.csv in 临沂六组冻结验装复验_20261217_020154.
HISTORICAL_COMMON = frozenset("""
    381A 381B 382A 382B 383A 383B 384A 384B 385A 385B 411A 411B 412A 412B
    413A 413B 414A 414B 415A 415B 441A 441B 442A 443A 443B 444A 445A 445B
    471A 471B 472A 473A 473B 474A 474B 475A 475B
""".split())
HISTORICAL_G1 = HISTORICAL_COMMON | {"442B", "444B", "472B"}
HISTORICAL_ELIGIBLE = HISTORICAL_G1 | {"396B", "400B", "429B"}


@dataclass(frozen=True)
class Outcome:
    trips: int
    waits: tuple[int | None, ...]
    unknown: int
    fallback: int

    @property
    def full(self):
        return None not in self.waits

    def metrics(self):
        seconds = sum(self.waits)
        return (self.trips, seconds, Fraction(seconds, len(self.waits)), max(self.waits))


def _nonnegative_int(value):
    return type(value) is int and value >= 0


def _validate(scores):
    if any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*[AB]", key)
           for key in scores):
        raise ValueError("combination keys must be public file identifiers with an A/B suffix")
    table = {}
    for key, records in sorted(scores.items()):
        table[key] = {}
        for method in METHODS:
            try:
                record = records[method]
                trips, unknown, fallback, late = (record[k] for k in ("trips", "unknown", "fallback", "late"))
                waits = tuple(record["waits"])
            except (KeyError, TypeError) as exc:
                raise ValueError(f"missing or invalid scores for {key}/{method}") from exc
            if not all(_nonnegative_int(n) for n in (trips, unknown, fallback, late)):
                raise ValueError(f"invalid count for {key}/{method}")
            if late:
                raise ValueError(f"late departures violate the replay contract for {key}/{method}")
            if not waits or any(n is not None and not _nonnegative_int(n) for n in waits):
                raise ValueError(f"invalid ticket wait vector for {key}/{method}")
            table[key][method] = Outcome(trips, waits, unknown, fallback)
        if len({len(outcome.waits) for outcome in table[key].values()}) != 1:
            raise ValueError(f"ticket vectors must cover the same public tickets for {key}")
    return table


def _complete(table, keys, methods):
    return [key for key in keys if all(table[key][method].full for method in methods)]


def _split(keys):
    by_scope = {scope: [key for key in keys if key.endswith(scope)] for scope in ("A", "B")}
    dual = {key[:-1] for key in by_scope["A"]} & {key[:-1] for key in by_scope["B"]}
    return {"all": keys, **by_scope, "both": [key for key in keys if key[:-1] in dual]}


def _direction(value):
    return "win" if value > 0 else "loss" if value < 0 else "tie"


def _directions(values):
    labels = [_direction(value) for value in values]
    return {label: labels.count(label) for label in ("win", "tie", "loss")}


def _distribution(values):
    by_file = defaultdict(list)
    for key, value in values.items():
        by_file[key[:-1]].append(value)
    total = sum(values.values())
    file_means = {key: Fraction(sum(rows), len(rows)) for key, rows in by_file.items()}
    sum_of_file_means = sum(file_means.values())
    file_rows = {}
    for key, rows in by_file.items():
        enough_files = len(by_file) > 1
        file_rows[key] = {
            "mean": file_means[key],
            "direction": _direction(file_means[key]),
            "leave_out_total": total - sum(rows) if enough_files else None,
            "leave_out_file_mean": ((sum_of_file_means - file_means[key]) / (len(by_file) - 1)
                                    if enough_files else None),
        }
    ranges = {}
    for measure in ("leave_out_total", "leave_out_file_mean"):
        estimates = [row[measure] for row in file_rows.values() if row[measure] is not None]
        ranges[f"{measure}_range"] = [min(estimates), max(estimates)] if estimates else None
    return {
        "total": total if values else None,
        "combination_mean": Fraction(total, len(values)) if values else None,
        "file_mean": Fraction(sum_of_file_means, len(file_means)) if file_means else None,
        "combination_directions": _directions(values.values()),
        "file_directions": _directions(file_means.values()),
        "by_file": file_rows,
        **ranges,
    }


def _scope_statistics(table, keys, values):
    return {
        name: {
            "combinations": sample,
            "files": len({key[:-1] for key in sample}),
            "tickets": sum(len(table[key]["G0"].waits) for key in sample),
            "metrics": {metric: _distribution({key: values[key][metric] for key in sample})
                        for metric in METRICS},
        }
        for name, sample in _split(keys).items()
    }


def _service(table, keys, control, candidate):
    cases = []
    for key in keys:
        before, after = table[key][control], table[key][candidate]
        lost, restored = [], []
        for number, (old, new) in enumerate(zip(before.waits, after.waits, strict=True), 1):
            if old is not None and new is None:
                lost.append(number)
            if old is None and new is not None:
                restored.append(number)
        cases.append({"combination": key, "control_full": before.full, "candidate_full": after.full,
                      "lost": lost, "restored": restored})
    lost_batches = [row["combination"] for row in cases if row["control_full"] and not row["candidate_full"]]
    restored_batches = [row["combination"] for row in cases
                        if row["candidate_full"] and not row["control_full"]]
    lost = sum(len(row["lost"]) for row in cases)
    restored = sum(len(row["restored"]) for row in cases)
    old_lost = sum(len(row["lost"]) for row in cases if row["combination"] in HISTORICAL_ELIGIBLE)
    historical_scope = sum(key in HISTORICAL_ELIGIBLE for key in keys)
    old_passed = False if lost_batches or old_lost else True if historical_scope else None
    return {
        "combinations": len(keys), "control_complete": sum(row["control_full"] for row in cases),
        "candidate_complete": sum(row["candidate_full"] for row in cases),
        "lost_complete": lost_batches, "restored_complete": restored_batches,
        "lost_tickets": lost, "restored_tickets": restored,
        "passed": not (lost_batches or lost) if keys else None,
        "old_rule": {"evaluated_from_43": historical_scope, "lost_tickets_within_43": old_lost,
                     "passed": old_passed},
    }, cases


def _ticket_changes(deltas):
    counts = _directions(deltas)
    return {"earlier": counts["win"], "same": counts["tie"], "later": counts["loss"],
            "later_at_least_4h": sum(value <= -14400 for value in deltas),
            "max_postponement_s": max(0, -min(deltas, default=0))}


def _absolute_longest(table, keys, method):
    if not keys or any(len(table[key][method].waits) == 1 for key in keys):
        return None
    return max(max(table[key][method].waits) for key in keys)


def _pair(table, keys, control, candidate, differences, deltas):
    scopes = _scope_statistics(table, keys, differences)
    for section in scopes.values():
        sample = section["combinations"]
        saved = section["metrics"]
        net_trips = saved["trips"]["total"]
        saved_seconds = saved["ticket_wait_s"]["total"]
        control_longest = _absolute_longest(table, sample, control)
        candidate_longest = _absolute_longest(table, sample, candidate)
        section.update({
            "ticket_changes": _ticket_changes([value for key in sample for value in deltas[key]]),
            "ticket_weighted_mean_wait_saved_s": (Fraction(saved_seconds, section["tickets"])
                                                  if sample else None),
            "longest_wait_increased": [key for key in sample if differences[key]["longest_wait_s"] < 0],
            "control_max_wait_s": control_longest,
            "candidate_max_wait_s": candidate_longest,
            "max_wait_saved_s": (max(max(table[key][control].waits) for key in sample)
                                 - max(max(table[key][candidate].waits) for key in sample) if sample else None),
        })
        if net_trips is not None and net_trips > 0:
            section["extra_ticket_hours_per_trip_saved"] = Fraction(-saved_seconds, 3600 * net_trips)
    return scopes


def _interaction(table, keys, methods, values):
    scopes = _scope_statistics(table, keys, values)
    for section in scopes.values():
        sample = section["combinations"]
        section["trips_by_method"] = {
            method: sum(table[key][method].trips for key in sample) if sample else None
            for method in methods
        }
    return scopes


def _assertion(value, predicate):
    return predicate(value) if value is not None else None


def _gate(checks):
    status = False if False in checks.values() else None if None in checks.values() else True
    return {"passed": status, "checks": checks}


def _gates(service, pairs, interaction):
    statistics = {}
    for candidate in ("P", "T0", "J0"):
        waiting = pairs[f"G1_{candidate}"]
        trips = pairs[f"G0_{candidate}"]
        versus_g1 = service[f"G1_{candidate}"]["passed"]
        versus_g0 = service[f"G0_{candidate}"]["passed"]
        waiting_checks = {
            "service_vs_G1": versus_g1,
            "no_combination_longest_wait_increases": (
                not waiting["all"]["longest_wait_increased"] if waiting["all"]["combinations"] else None),
        }
        trip_checks = {"service_vs_G0": versus_g0}
        for scope in SCOPES:
            wait_metrics = waiting[scope]["metrics"]
            trip_metrics = trips[scope]["metrics"]["trips"]
            waiting_checks[f"no_extra_trips_{scope}"] = _assertion(wait_metrics["trips"]["total"], lambda v: v >= 0)
            waiting_checks[f"file_mean_wait_improves_{scope}"] = _assertion(
                wait_metrics["mean_wait_s"]["file_mean"], lambda v: v > 0)
            trip_checks[f"fewer_trips_{scope}"] = _assertion(trip_metrics["total"], lambda v: v > 0)
        overall_trips = trips["all"]["metrics"]["trips"]
        trip_checks["file_mean_trips_improves"] = _assertion(overall_trips["file_mean"], lambda v: v > 0)
        trip_checks["every_leave_one_total_positive"] = _assertion(
            overall_trips["leave_out_total_range"], lambda bounds: bounds[0] > 0)
        statistics[candidate] = {
            "basic_service_passed": versus_g1,
            "shorter_wait_vs_G1_statistics": _gate(waiting_checks),
            "stable_trip_savings_vs_G0": _gate(trip_checks),
        }
    joint = {f"service_vs_{control}": service[f"{control}_J0"]["passed"]
             for control in ("G0", "G1", "P", "T0")}
    for scope in SCOPES:
        joint[f"positive_file_mean_{scope}"] = _assertion(
            interaction[scope]["metrics"]["trips"]["file_mean"], lambda v: v > 0)
    overall = interaction["all"]
    joint["every_leave_one_file_mean_positive"] = _assertion(
        overall["metrics"]["trips"]["leave_out_file_mean_range"], lambda bounds: bounds[0] > 0)
    for control in ("P", "T0"):
        joint[f"J0_fewer_trips_than_{control}_on_four_way_intersection"] = (
            overall["trips_by_method"]["J0"] < overall["trips_by_method"][control]
            if overall["combinations"] else None)
    return {"methods": statistics, "stable_extra_trip_savings": _gate(joint)}


def _historical(table):
    groups = {method: (method,) for method in METHODS}
    groups.update({f"{a}_{b}": (a, b) for a, b in combinations(METHODS, 2)})
    groups.update({"four": FOUR, "five": METHODS})
    result = {}
    evaluated = set(table)
    for name, reference in (("old_common_37", HISTORICAL_COMMON), ("old_G1_complete_40", HISTORICAL_G1)):
        performance = {}
        for group, methods in groups.items():
            current = set(_complete(table, table, methods))
            performance[group] = {
                "entered": sorted(current - reference),
                "exited": sorted((reference & evaluated) - current),
                "still_complete": sorted(reference & current),
                "still_incomplete": sorted(evaluated - reference - current),
            }
        result[name] = {"reference_not_evaluated": sorted(reference - evaluated), "transitions": performance}
    return result


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: float(value) if isinstance(value, Fraction) else value
                          for key, value in row.items()} for row in rows)


def _file_rows(panels):
    for mode, panel in panels.items():
        for comparison, scopes in (panel["pairs"] | panel["interactions"]).items():
            for scope, section in scopes.items():
                for metric, distribution in section["metrics"].items():
                    for key, row in distribution["by_file"].items():
                        yield dict(mode=mode, comparison=comparison, scope=scope, metric=metric, public_file=key, **row)


def analyze(scores, out: Path):
    """Summarize validated scores keyed by public file and A/B clock.

    Waits follow public ticket order starting at 1. The caller checks alignment,
    boxes, and replay invariants and supplies an existing output directory.
    """
    table = _validate(scores)
    unknown = {key: [m for m in METHODS if row[m].unknown] for key, row in table.items()}
    fallback = {key: [m for m in METHODS if row[m].fallback] for key, row in table.items()}
    eligible = {
        "all": list(table),
        "clean": [key for key in table if not (unknown[key] or fallback[key])],
    }
    clean = set(eligible["clean"])
    panels = {mode: {"service": {}, "pairs": {}, "interactions": {}} for mode in eligible}
    service_rows, pair_rows, ticket_rows, interaction_rows, combination_rows = [], [], [], [], []
    for key, outcomes in table.items():
        for method, row in outcomes.items():
            ontime = sum(wait is not None for wait in row.waits)
            record = dict(combination=key, method=method, clean=key in clean, complete=row.full,
                          ontime=ontime, late=0, unsent=len(row.waits) - ontime, trips=row.trips,
                          unknown=row.unknown, budget_fallback=row.fallback)
            if row.full and len(row.waits) > 1:
                record.update(dict(zip(METRICS, row.metrics(), strict=True)))
            combination_rows.append(record)

    for control, candidate in permutations(METHODS, 2):
        name = f"{control}_{candidate}"
        for mode, keys in eligible.items():
            summary, cases = _service(table, keys, control, candidate)
            panels[mode]["service"][name] = summary
            if mode == "all":
                service_rows.extend({
                    "control": control, "candidate": candidate, **row,
                    "clean": row["combination"] in clean,
                    "lost": " ".join(map(str, row["lost"])),
                    "restored": " ".join(map(str, row["restored"])),
                } for row in cases)

    for control, candidate in combinations(METHODS, 2):
        name = f"{control}_{candidate}"
        keys = _complete(table, table, (control, candidate))
        values, deltas = {}, {}
        for key in keys:
            before, after = table[key][control], table[key][candidate]
            values[key] = dict(zip(METRICS, (a - b for a, b in zip(before.metrics(), after.metrics(), strict=True)),
                                   strict=True))
            deltas[key] = [a - b for a, b in zip(before.waits, after.waits, strict=True)]
            tag = dict(control=control, candidate=candidate, combination=key, clean=key in clean)
            named_savings = dict(zip(SAVED_METRICS, values[key].values(), strict=True))
            pair_rows.append({**tag, **named_savings, **_ticket_changes(deltas[key]), "tickets": len(deltas[key])})
            ticket_rows.extend({**tag, "public_ticket": number, "wait_saved_s": value}
                               for number, value in enumerate(deltas[key], 1))
        for mode, sample in eligible.items():
            panels[mode]["pairs"][name] = _pair(table, [key for key in sample if key in values],
                                                control, candidate, values, deltas)

    for group, methods in (("four", FOUR), ("five", METHODS)):
        keys = _complete(table, table, methods)
        values = {}
        for key in keys:
            g0, p, t0, j0 = (table[key][method].metrics() for method in FOUR)
            values[key] = dict(zip(METRICS, (c - d - (a - b) for a, b, c, d in zip(g0, p, t0, j0, strict=True)),
                                   strict=True))
            named_interaction = dict(zip(INTERACTION_METRICS, values[key].values(), strict=True))
            interaction_rows.append(dict(group=group, combination=key, clean=key in clean, **named_interaction))
        for mode, sample in eligible.items():
            panels[mode]["interactions"][group] = _interaction(table, [key for key in sample if key in values], methods,
                                                               values)

    for mode, panel in panels.items():
        panel["service_by_method"] = {
            method: {"complete": sum(table[key][method].full for key in eligible[mode]),
                     "ontime": sum(sum(wait is not None for wait in table[key][method].waits)
                                   for key in eligible[mode]),
                     "unsent": sum(table[key][method].waits.count(None) for key in eligible[mode]),
                     "late": 0}
            for method in METHODS
        }
        panel["gates"] = _gates(panel["service"], panel["pairs"], panel["interactions"]["four"])

    all_sections = panels["all"]["pairs"] | panels["all"]["interactions"]
    lost_intersections = {name: [key for key in section["all"]["combinations"] if key not in clean]
                          for name, section in all_sections.items()}
    excluded = {key: {"unknown_methods": unknown[key], "fallback_methods": fallback[key]}
                for key in table if key not in clean}
    summary = {
        "evaluated_combinations": list(table),
        "positive_difference": "control minus candidate, or added savings from combining timing and selection",
        "scope_definitions": {"all": "all available combinations in the intersection", "A": "clock A",
                              "B": "clock B", "both": "only files with both clocks in the intersection"},
        "null_gate_status": "insufficient comparable combinations, clock scopes, or distinct source files",
        "external_checks_required_for_basic_usability_and_shorter_wait_claim": list(EXTERNAL_CHECKS),
        "historical_cohorts": _historical(table),
        "sensitivity": {"rule": "exclude combination if any of the five methods has unknown or budget fallback",
                        "clean_combinations": eligible["clean"],
                        "excluded_combinations": excluded,
                        "lost_from_complete_intersections": lost_intersections},
        **panels,
    }
    combination_columns = ("combination", "method", "clean", "complete", "ontime", "late", "unsent",
                           "unknown", "budget_fallback", *METRICS)
    _write_csv(out / "effects_combinations.csv", combination_columns, combination_rows)
    _write_csv(out / "effects_service.csv", (*PAIR_COLUMNS, "control_full", "candidate_full", "lost", "restored"),
               service_rows)
    _write_csv(out / "effects_paired.csv", (*PAIR_COLUMNS, "tickets", *SAVED_METRICS, *TICKET_CHANGES), pair_rows)
    _write_csv(out / "effects_tickets.csv", (*PAIR_COLUMNS, "public_ticket", "wait_saved_s"), ticket_rows)
    _write_csv(out / "effects_interactions.csv", ("group", "combination", "clean", *INTERACTION_METRICS),
               interaction_rows)
    _write_csv(out / "effects_files.csv", ("mode", "comparison", "scope", "metric", "public_file", "mean", "direction",
                                         "leave_out_total", "leave_out_file_mean"), _file_rows(panels))
    rendered = json.dumps(summary, default=float, ensure_ascii=False, indent=2)
    (out / "effects_summary.json").write_text(rendered + "\n", encoding="utf-8")
    return json.loads(rendered)
