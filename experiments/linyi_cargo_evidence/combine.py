"""Join anonymized synthetic gauges back to research aliases only in the controlled directory."""
from __future__ import annotations

from collections import Counter, defaultdict
from experiments.linyi_cargo_fit.inputs import check, unique
from experiments.linyi_cargo_fit.study import measures
from experiments.linyi_cargo_fit.reference import services

CHECKS = ("grasp", "grip_boxes", "carton_clearance", "film_courses",
          "label", "wrapper_interlock", "tool_fixed")
BINS = ("COMPATIBLE", "LABEL_ONLY", "GRASP_ONLY", "BOTH")


def coordinate_group(c):
    return BINS[(not c["label_ok"]) + 2 * (not c["index_ok"])]


def key(unit):
    return (*unit["article_mm"], unit["pieces"])


def select(rows, units):
    selected = unique((r for r in rows if r["narrow"] and r["check"]["nominal_pack"]), "ticket")
    grouped = defaultdict(list)
    for u in units:
        if u["ticket"] in selected:
            grouped[u["ticket"]].append(u)
    check(set(grouped) == set(selected), "missing selected unit group")
    labels = {}
    for ticket, ticket_units in grouped.items():
        row, c = selected[ticket], selected[ticket]["check"]
        check(len(ticket_units) == c["unit_count"] and
              sum(u["pieces"] for u in ticket_units) == row["pieces"] and
              len({u["unit"] for u in ticket_units}) == len(ticket_units), "incomplete unit list")
        for u in ticket_units:
            kind = key(u)
            check(kind[:3] == tuple(c["mm"]), "unit dimensions inconsistent")
            check(labels.setdefault(kind, coordinate_group(c)) == coordinate_group(c),
                  "identical gauge with contradictory conditions")
    return selected, grouped, sorted(labels), labels


def collapse(selected, grouped, keys, labels, result):
    check(len(set(keys)) == len(keys) == len(result["cases"]) and keys == sorted(labels), "gauge coverage")
    by_shape = {}
    stats = {k:Counter() for k in (*CHECKS, "native", "pieces", "all")}
    by_class = {k:Counter() for k in BINS}
    raw_cases = Counter()
    expected_vs_check = Counter()
    for spec, case in zip(keys, result["cases"], strict=True):
        check(spec == key(case) and case["status"] in ("PASS","FAIL"), "wrong gauge identity")
        native = case["native"]
        check(set(case["checks"]) == set(CHECKS), "incomplete verifier set")
        for name, item in case["checks"].items():
            check(item["status"] in ("PASS", "FAIL", "NOT_RUN"), "invalid unit status")
            stats[name][item["status"]] += 1
        n = spec[-1]
        audit = case["piece_results"]
        check(len(audit) <= n and [p["piece"] for p in audit] == list(range(1, len(audit)+1)),
              "piece audit sequence")
        check(all(p["status"] in ("PASS","FAIL") for p in audit), "invalid piece status")
        if native["status"] == "PASS":
            check(native["completed"] == ["ISSUE","ASSEMBLE","RECYCLE","FILM"] and len(audit) == n,
                  "incomplete native pass")
        else:
            check(native["status"] == "FAIL", "unknown native status")
        durations = services(n)
        check(all(v == durations[k] for k,v in native["stage_durations_s"].items()) and
              set(native["stage_durations_s"]) == set(native["completed"]), "service mismatch")
        passed = (native["status"] == "PASS" and len(audit) == n
                  and all(v["status"] == "PASS" for v in case["checks"].values())
                  and all(p["status"] == "PASS" for p in audit))
        check((case["status"] == "PASS") == passed, "wrong pass flag")
        stats["native"][native["status"]] += 1
        stats["pieces"].update(p["status"] for p in audit)
        stats["pieces"]["NOT_RUN"] += n - len(audit)
        stats["all"][case["status"]] += 1
        label = labels[spec]
        by_class[label][case["status"]] += 1
        by_shape[spec] = case
        for name, positives in (("grasp", {"COMPATIBLE", "LABEL_ONLY"}), ("label", {"COMPATIBLE", "GRASP_ONLY"})):
            observed = case["checks"][name]["status"]
            expected = "PASS" if label in positives else "FAIL"
            expected_vs_check[name + ("_matches" if observed == expected else "_differs")] += 1
        raw_cases["checked_pieces"] += len(audit)
        raw_cases["planned_pieces"] += n
    check(result["passed"] == stats["all"]["PASS"], "invalid gauge total")
    indices = {s:i for i,s in enumerate(keys,1)}
    ticket_rows, accepted = [], []
    units_pass, pieces_pass = 0, 0
    tab = {name:Counter() for name in BINS}
    for ticket, parent in selected.items():
        cases = [by_shape[key(u)] for u in grouped[ticket]]
        label = coordinate_group(parent["check"])
        hits = [c["status"] == "PASS" for c in cases]
        units_pass += sum(hits)
        pieces_pass += sum(c["pieces"] for c in cases if c["status"] == "PASS")
        if all(hits):
            accepted.append(parent)
        tab[label]["PASS" if all(hits) else "FAIL"] += 1
        ticket_rows.append(dict(ticket=ticket, group=label,
                           gauge_ids=[indices[key(u)] for u in grouped[ticket]],
                           unit_results=[c["status"] for c in cases], all_units_pass=all(hits),
                           physical_release=False))
    c = Counter(r["group"] for r in ticket_rows)
    base = [r for r in ticket_rows if r["group"] == BINS[0]]
    eligible = {r["ticket"] for r in accepted}
    summary = dict(type="isolated model gauges, no equipment certification or enterprise trip simulation",
                   distinct_shapes=len({s[:3] for s in keys}), count=len(keys), counts=dict(raw_cases),
                   checks={name:dict(values) for name, values in stats.items()},
                   checks_against_static=dict(expected_vs_check),
                   by_gauge={k:dict(v) for k,v in by_class.items()},
                   by_ticket={k:dict(v) for k,v in tab.items()},
                   mapped=dict(parent=measures(list(selected.values())), all_units=sum(map(len,grouped.values())),
                               gauged_units_pass=units_pass, gauged_pieces_in_passing_units=pieces_pass,
                               static=c[BINS[0]], dynamic_all_units=measures(accepted),
                               units_for_accepted_tickets=sum(len(grouped[t]) for t in eligible),
                               static_pass_dynamic_fail=sum(not r["all_units_pass"] for r in base),
                               static_fail_dynamic_pass=sum(r["group"] != BINS[0] and r["all_units_pass"] for r in ticket_rows)),
                   known_interlocks_only=True, mass_force_validated=False, end_to_end=False)
    return summary, ticket_rows
