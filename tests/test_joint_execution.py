"""Hand-checkable, single-process regressions for the research execution contract."""
from copy import deepcopy

import pytest

from workbench.joint_research.execution import Execution, simulate
from workbench.joint_research.execution_rules import DEFAULTS, at_window, exact_split_basis
from workbench.joint_research.packing import pack


def fixture(spec=None, **settings):
    spec = spec or [("A", "A1", "never", [0])]
    lines, orders, hus = {}, [], []
    for idx, (line, node, rule, times) in enumerate(spec):
        lines.setdefault(line, {"id": line, "dock": "dock-" + line, "nodes": [], "travel": []})
        if node not in lines[line]["nodes"]:
            lines[line]["nodes"].append(node)
            lines[line]["travel"].append(11)
        oid = f"O{idx}"
        orders.append({"id": oid, "line": line, "node": node, "due": 600, "split": rule,
                       "total_hus": len(times), "min_qty": 1, "max_parts": len(times)})
        for n, at in enumerate(times):
            physical = {"l": 600, "w": 500, "h": 600, "kg": 100, "rotate": False,
                        "top_load_kg": 0, "can_stack": False, "group": "ordinary"}
            hus.append({"id": f"{oid}H{n}", "order_id": oid, "node": node, "special_class": "normal",
                        "arrival": at, "ready": at, "known": at, "dimensions_certified": True,
                        "mass_certified": True, "observed": physical.copy(), **physical})
    truck = {"id": "V", "l": 2200, "w": 1800, "h": 1800, "door_h": 1800, "door_w": 1800,
             "price": 10000, "kg": 2000, "lead_min": 3}
    return {"lines": list(lines.values()), "orders": orders, "hus": hus, "vehicles": [truck],
            "settings": {"tail_minutes": 200, "review_min": 10, **settings}}


def candidate(req, hs):
    v = req["vehicles"][0]
    stops = [n for n in req["line"]["nodes"] if n in {h["node"] for h in hs}]
    p = pack(hs, v, stops, "P0")
    if p["status"] != "feasible":
        return {"action": "WAIT"}
    return {"action": "RELEASE", "hu_ids": [h["id"] for h in hs], "vehicle_id": v["id"],
            "stops": stops, "packing": p, "snapshot": req["snapshot"]}


def immediate(req, method, config):
    if not req["vehicles"]:
        return {"action": "WAIT"}
    return candidate(req, req["hus"])


def single(req, method, config):
    return candidate(req, req["hus"][:1])


def run(world, fn=immediate):
    return simulate(world, "P0D0", {"decision_fn": fn})


def test_cents_complete_at_node_and_due_boundary():
    w = fixture()
    w["orders"][0]["due"] = 25
    r = run(w)
    # 0 reserve, 3 load, 9 depart, 20 node start, 25 handoff.
    p = r["plans"][0]
    assert (p["book"], p["arrived"], p["load_start"], p["depart"], p["closed_at"]) == (0, 3, 3, 9, 25)
    assert r["order_results"][0]["on_time"]
    assert r["metrics"]["cash_cents"] == 1200 + 10000 + 5000 + 160 + 140
    assert r["metrics"]["ready_wait_hu_min"] == r["metrics"]["max_wait_min"] == 3
    assert r["metrics"]["known_to_depart_hu_min"] == 9
    w["orders"][0]["due"] = 24
    late = run(w)
    assert late["metrics"]["on_time_orders"] == 0
    assert late["metrics"]["cash_cents"] == r["metrics"]["cash_cents"] + 10


def test_future_truth_does_not_change_visible_actions():
    w = fixture([("A","N","never",[0]), ("A","N","never",[60])])
    other = deepcopy(w)
    h = other["hus"][1]
    h.update(arrival=75, ready=76, known=90, kg=550, l=900)
    other["environment"] = {"traffic_delay_by_hour": {"2": 99}}
    for world in (w, other):
        world["hus"][0].update(ready=1,known=5)
    def early(world):
        result = run(world)
        return [(d["at"],d["line"],d["action"],d["visible_hus"],d.get("hu_ids"),d.get("vehicle_id"))
                for d in result["decisions"] if d["at"] < 60]
    assert early(w) == early(other) == [(5, "A", "RELEASE", ["O0H0"], ["O0H0"], "V")]


def test_partial_arrivals_never_and_necessary_proof():
    w = fixture([("A","N","never",[0, 33])])
    r = run(w)
    assert all(p["book"] >= 33 and len(p["hu_ids"])==2 for p in r["plans"])
    assert r["metrics"]["completed_orders"] == 1
    w["orders"][0]["split"] = "necessary"
    r = run(w, single)
    assert not r["plans"] and r["metrics"]["exception_orders"] == 1
    for h in w["hus"]:
        h["kg"] = h["observed"]["kg"] = 1100
    r = run(w, single)
    assert len(r["plans"]) == 2
    assert min(p["book"] for p in r["plans"]) >= 33
    assert r["metrics"]["completed_orders"] == 1
    # Unverified aggregate dimensions cannot authorize splitting a physically possible order.
    assert exact_split_basis([{"l":999999,"w":888888,"h":333333,"kg":1}],w["vehicles"]) is None


def test_max_gap_and_parts_survive_actual_handoffs():
    w = fixture([("A","N","allowed",[0, 75])])
    w["orders"][0]["max_gap"] = 5
    r = run(w, single)
    assert r["metrics"]["partial_orders"] == 1
    assert r["order_results"][0]["delivered_hus"] == 1 and r["order_results"][0]["complete_at"] is None
    assert r["order_results"][0]["exception"] == ["handoff_gap_exceeded"]
    assert r["metrics"]["cost_by_category"]["split"] == DEFAULTS["split_cents"]
    assert r["metrics"]["cost_by_category"]["exception"] == DEFAULTS["exception_cents"]
    assert len([a for a in r["allocations"] if a["state"]=="HANDOFF"]) == 1


def test_four_docks_sharing_one_fork_and_waiting_capacity():
    w = fixture([(k,k,"never",[0]) for k in "ABCD"], forklifts=1, crews=1, booking_slots=4,
                yard_slots=1, origin_free_min=6, node_free_min=1)
    r = run(w)
    assert r["metrics"]["completed_orders"] == 4
    spans = [(x["start"],x["end"]) for x in r["events"] if x.get("resource")=="fork:1"]
    assert sorted(spans) == [(3,9),(9,15),(15,21),(21,27)]
    assert len({p["dock"] for p in r["plans"]}) == 4
    assert r["metrics"]["peak_yard"] == 1
    assert any(e["kind"]=="YARD_FULL" for e in r["events"])
    wait = [c for c in r["costs"] if c["category"]=="origin_wait"]
    assert sorted(c["quantity"] for c in wait)==[0,0,6,12]
    for row in wait:
        assert row["start"] == 3 and row["end"] >= row["start"]


def test_stage_block_delayed_vehicle_shift_node_window_and_overflow_fee():
    w = fixture([("A","same","never",[0]),("B","same","never",[0])], staging_slots=1,
                shift_open=12, shift_close=20, tail_minutes=2900)
    w["environment"] = {"vehicle_delay_min": 5}
    for line in w["lines"]:
        line["node_windows"] = {"same":[60,90]}
    r = run(w)
    first,second = r["plans"]
    assert first["arrived"]==8 and first["load_start"] == 12 and first["depart"] == 18
    assert first["stops_actual"][0]["arrive"] == 29 and first["closed_at"] == 65
    assert second["load_start"] == 1452 and r["metrics"]["peak_staging"] == 1
    assert r["metrics"]["cost_by_category"]["overflow"] == 18*3
    assert r["metrics"]["cost_by_category"]["node_wait"] == (31-15)*100*2
    assert r["metrics"]["completed_orders"]==2
    assert at_window(1370,100,[1320,180])==1370


def ready_execution():
    sim = Execution(fixture(), "P0D0", {})
    sim.process("ARRIVAL", "O0H0")
    sim.admission()
    sim.process("READY", "O0H0")
    sim.announce("O0H0")
    req = sim.request("A")
    cand = candidate(req, req["hus"])
    return sim, req, cand


def test_idempotency_stale_quote_route_and_rollback():
    sim, req, cand = ready_execution()
    assert sim.commit(req, {**cand, "stops":["X"]}) == (None,"illegal_stop_sequence")
    assert sim.commit(req, {**cand, "quote_version":"expired"}) == (None,"quote_or_vehicle_expired")
    assert not sim.costs[-1]["amount_cents"] and not sim.trips and not sim.bookings
    cand["idempotency_key"] = "op1"
    trip, problem = sim.commit(req, cand)
    assert trip and not problem
    snapshot = (list(sim.costs),list(sim.allocations),list(sim.events),set(sim.bookings))
    assert sim.commit(req,cand) == (trip,None)
    assert sim.commit(req,{**cand,"hu_ids":[]}) == (None,"idempotency_payload_conflict")
    assert sim.commit(req,{**cand,"idempotency_key":"second"}) == (None,"stale_dependencies")
    assert (sim.costs,sim.allocations,sim.events,sim.bookings) == snapshot


def test_causal_truth_recheck_charges_for_attempt_and_replanning():
    w = fixture()
    h = w["hus"][0]
    h["l"] = 2000
    # With declared 600 mm centred in 2200 mm, actual 2000 mm crosses the wall.
    r = run(w)
    assert [p["status"] for p in r["plans"]] == ["cancelled","closed"]
    assert r["metrics"]["cost_by_category"]["rework"] == DEFAULTS["rework_cents_per_hu"]
    assert r["metrics"]["cost_by_category"]["cancel"] == DEFAULTS["cancel_cents"]
    first, second = r["plans"]
    assert first["book"] < first["load_start"] < first["cancelled_at"] <= second["book"]
    assert r["metrics"]["ready_wait_hu_min"] == second["load_start"]
    assert r["metrics"]["completed_orders"] == 1
    del w["hus"][0]["observed"]["l"]
    r = run(w)
    assert not r["plans"] and r["order_results"][0]["exception"] == ["missing_or_invalid_physical_declaration"]
    del w["hus"][0]["observed"]
    assert not run(w)["plans"]


def test_unseen_or_unapproved_special_type_never_allocated():
    w = fixture()
    w["hus"][0]["special_class"] = "unknown"
    r = run(w)
    assert not r["plans"] and not r["allocations"] and r["metrics"]["exception_orders"] == 1


def test_source_declared_obligation_required():
    w = fixture()
    del w["orders"][0]["total_hus"]
    with pytest.raises(ValueError, match="申报数量"):
        run(w)


def test_announcement_before_arrival_is_not_available_or_dispatched():
    w = fixture([("A","N","never",[20])])
    w["hus"][0].update(known=2, ready=25)
    r = run(w)
    timing = {e["kind"]: e["at"] for e in r["events"] if e["kind"] in ("ARRIVAL","INFO_RECEIVED","READY","KNOWN","BOOK")}
    assert timing == {"INFO_RECEIVED":2, "ARRIVAL":20, "READY":25, "KNOWN":25, "BOOK":25}
    assert r["metrics"]["ready_wait_hu_min"] == 3


def test_unserved_physical_wait_stops_at_explicit_exception():
    w = fixture([("A","N","never",[0, 5])], tail_minutes=40)
    r = run(w, single)
    assert r["metrics"]["max_wait_min"] == 45
    assert r["metrics"]["unshipped_ready_wait_hu_min"] == r["metrics"]["ready_wait_hu_min"] == 85
    assert r["metrics"]["never_ready_hus"] == 0


def test_shared_heavy_equipment_is_finite_and_receiving_limit_is_binding():
    w = fixture([(k,k,"never",[0]) for k in "AB"], forklifts=3, crews=3, heavy_forklifts=1)
    w["vehicles"][0]["kg"] = 20000
    for h in w["hus"]:
        h["kg"] = h["observed"]["kg"] = 10000
    r = run(w)
    span = [(e["resource"],e["start"],e["end"]) for e in r["events"] if str(e.get("resource")).startswith("fork:")]
    assert span == [("fork:1",3,9),("fork:1",9,15)]
    assert r["metrics"]["completed_orders"] == 2
    w["settings"]["node_lift_max_kg"] = 2000
    rejected = run(w)
    assert rejected["metrics"]["exception_orders"] == 2
    assert all(d["reason"] == "forklift_max_kg" for d in rejected["decisions"])


def test_paid_measurement_cannot_certify_an_unobserved_fragility_rule():
    w = fixture([("A", "N", "never", [0, 0])], tail_minutes=160)
    w["vehicles"][0].update(l=750, w=600, h=1500, door_w=600, door_h=1500)
    for h in w["hus"]:
        h.update(fragile=True, can_stack=True, top_load_kg=1000)
        h["observed"].update(fragile=False, can_stack=True, top_load_kg=1000)
    r = run(w)
    assert [p["status"] for p in r["plans"]] == ["cancelled"]
    p = r["plans"][0]
    assert p["execution_checks"]["reason"] == "forbidden_stack_or_bearing"
    assert r["order_results"][0]["exception"] == ["manual_after_measurement"]
    assert r["metrics"]["cash_cents"] == DEFAULTS["booking_cents"] + DEFAULTS["cancel_cents"] + (
        2 * DEFAULTS["rework_cents_per_hu"]) + DEFAULTS["exception_cents"]
    measured = [e for e in r["events"] if e["kind"] == "MEASURED"]
    assert len(measured) == 2 and all(set(e["physical_fields"]) == {"l", "w", "h", "kg"} for e in measured)
    assert all(e["at"] == p["cancelled_at"] for e in measured)

