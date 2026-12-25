"""The optional observer must not search, and its predictions use only the saved request."""
from collections import Counter

from experiments.joint_research.proposal_trace import predict, remaining, trace
from workbench.joint_research import policy
from workbench.joint_research.execution import simulate
from workbench.joint_research.execution_rules import DEFAULTS
from workbench.joint_research.scenarios import make_world


def small_world():
    world = make_world(seed=691, family="normal", scale="four", period="dev")
    world["orders"] = world["orders"][:2]
    ids = {o["id"] for o in world["orders"]}
    world["hus"] = [h for h in world["hus"] if h["order_id"] in ids]
    for h in world["hus"]:
        h.update(arrival=0, ready=1, known=1)
    return world


def test_trace_preserves_allocations_cash_and_number_of_solver_calls(monkeypatch):
    world = small_world()
    runs = Counter()
    original = policy.pack
    def counted(*args, **kwargs):
        runs["calls"] += 1
        return original(*args, **kwargs)
    monkeypatch.setattr(policy, "pack", counted)
    cfg = {"d1_min": 0, "call_cap": 6}
    baseline = simulate(world, "J", cfg)
    first = runs["calls"]
    assert first > 0
    trip = baseline["plans"][0]["trip_id"]
    report = trace(world, "J", cfg, trip=trip, reference=baseline)
    assert report["comparison"]["all_identical"] and runs["calls"] == 2*first
    assert set(report["comparison"]["checks"]) == {"events","plans","allocations","order_results","decisions","costs"}
    event, = report["matched_decisions"]
    chosen, = [p for p in event["candidates"] if p["disposition"] == "committed"]
    assert chosen["packing_source"] == "selected_result" and chosen["packing"]["checks"]["ok"]
    assert chosen["actual_trip_id"] == event["realized"]["trip_id"] == trip
    assert "environment" not in event["observed_request"]
    assert all("observed" not in h for h in event["observed_request"]["hus"])
    assert any(p["packing_source"] == "planner_cache_at_return" for p in event["candidates"])
    assert event["realized"]["trip_charge_subtotal_cents"] == sum(c["amount_cents"] for c in event["realized"]["ledger"])
    pred = chosen["prediction"]
    assert pred["status"] == "conditional_no_additional_queue" and pred["timing"]["load_start"] >= event["decision"]["at"]


def test_skipped_leg_node_window_partial_order_and_unretained_layout():
    line = {"id":"L", "dock":"D", "nodes":["N1","N2","N3"], "travel":[45,20,30],
            "node_windows":{"N2":[100,140]}}
    request = {"now":0, "line":line, "settings":dict(DEFAULTS), "vehicles":[{"id":"V","price":10000,"lead_min":3}],
               "resources":{"earliest_by_vehicle":{"V":5}}, "hus":[{"id":"H","node":"N2","order_id":"O","kg":600}],
               "orders":{"O":{"total_hus":3,"parts":1,"remaining_hus":2,"split":"allowed","due":110,"node":"N2"}}}
    item = {"vehicle":"V","hu_ids":["H"]}
    orders = remaining(request, item["hu_ids"])
    assert orders["O"]["currently_unavailable_uncommitted_qty"] == 1
    assert orders["O"]["remaining_qty_if_committed"] == 1
    incomplete = predict(request, item, None, orders)
    assert incomplete["timing"] is None and incomplete["cash_estimate_cents"] is None
    pred = predict(request, item, {"status":"feasible","placements":[{"id":"H","z":0}]}, orders)
    stop, = pred["timing"]["stops"]
    assert (stop["travel_minutes"], stop["arrival"], stop["unload_start"], stop["handoff"]) == (65,76,100,105)
    assert pred["cash_estimate_cents"]["node_wait"] == (24-15)*100
    assert pred["cash_estimate_cents"]["split"] == DEFAULTS["split_cents"]
    assert pred["estimated_order_service"]["O"]["whole_order_completion"] is None

