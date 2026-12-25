"""Only artificial single-box cases. No reserved inputs or study output paths."""
from copy import deepcopy
import json

import pytest

from experiments.dispatch_holdcheck import methods
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_notice import replay
from experiments.linyi_rejoin import twins
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_transfer.policy import simulate
from experiments.linyi_window_plan import panel


def _reference(data):
    queries = []

    def emit(kind, record):
        if kind == "candidate":
            queries.append(record)

    return replay.reference(simulate(*data, CLOCK, "R", emit)), queries


def _run(data, ref, queries, guard=lambda request=False: None):
    return methods.run_case(data, CLOCK, ref, queries, None, Budget(), guard)


@pytest.mark.parametrize("last", [27000, 27001])
def test_full_panel_matches_frozen_window_and_one_second_boundary(last):
    data = (*twins.fixture(last), 1)
    ref, queries = _reference(data)
    before = deepcopy((ref, queries))
    calls = []
    result = _run(data, ref, queries, lambda request=False: calls.append(request))
    assert (ref, queries) == before
    assert json.loads(json.dumps(result)) == result
    assert len(result["plans"]) == 18
    assert len(result["offers"]) == 6
    cfg = dict(per_offer=16, nodes=297216, seed=0, horizons=range(6))
    old = panel.evaluate(data, CLOCK, ref, None, cfg, lambda *args: None)
    assert result["offers"] == old["offers"]
    assert sum(calls) == result["meters"]["W"]["queries"] == sum(
        len(s["attempts"]) for s in result["offers"])
    assert result["meters"]["F"]["queries"] == int(last == 27000)
    for h in range(6):
        saving = 28800 if last == 27000 and h >= 2 else 0
        for method in "FWG":
            plan = result["plans"][method+str(h)]
            assert plan["saved_s"] == old["plans"][f"W{h}"]["saved_s"] == saving
            assert len(plan["loads"]) == plan["trips"] == 2
            assert all(len(p) == 9 for _, _, coords in plan["loads"] for p in coords)
            selected = "W" if method == "W" else "F"
            assert plan["changes"] == ([[1, 3, selected, 3]] if saving else [])


def test_partial_r_still_tests_every_wait_and_keeps_actual_unsent(monkeypatch):
    case = single_boxes([(60, w, 10, 1000) for w in (14, 4, 14)*2], quota=3)
    data = case, (3600, 13500, 27000, 46800, 56700, 70200), 1
    ref, queries = _reference(data)
    starts = []
    original = methods.fill.simulate

    def counted(*args):
        starts.append(args[6][-1]["slot"])
        assert args[8] == 128
        return original(*args)

    monkeypatch.setattr(methods.fill, "simulate", counted)
    out = _run(data, ref, queries)
    assert starts == [1, 4]
    assert list(out["branches"]) == ["1", "4"]
    assert [rows[0]["slot"] for rows in out["branches"].values()] == [2, 5]
    assert len(out["offers"]) == 12
    assert out["plans"]["G5"]["changes"] == [[1, 3, "F", 3]]
    assert out["plans"]["G5"]["saved_s"] == 28800
    for p in out["plans"].values():
        assert p["unsent"] == 1 and p["trips"] == 3
        assert sorted(i for _, g, _ in p["loads"] for i in g) == [1, 2, 3, 4, 5]


def test_unknown_is_reported_but_cap_vetoes_only_f():
    data = (*twins.fixture(27000), 1)
    ref, queries = _reference(data)
    ref[3]["unknown"] = 1
    trial = _run(data, ref, queries)["plans"]
    assert trial["F2"]["changes"] == [[1, 3, "F", 3]]
    assert trial["G2"]["decisions"][0]["action"] == "EQUAL"
    assert trial["F2"]["decisions"][0]["f_touched"]
    assert not trial["F1"]["decisions"][0]["f_touched"]
    ref[3]["fallback"] = "CAP"
    trial = _run(data, ref, queries)["plans"]
    assert not trial["F2"]["changes"]
    assert trial["G2"]["changes"] == trial["W2"]["changes"] == [[1, 3, "W", 3]]
    assert trial["G2"]["decisions"][0]["action"] == "APPLY"


def test_veto_for_intervening_wait_and_later_exit_even_with_equal_ticket_sets():
    # Gate re-prices each departure from its box count, including same-slot delays.
    def row(k, g, boxes):
        return dict(slot=k, sent=g, layout=[None]*boxes)

    base = [row(2, [1], 1), row(3, [2], 1)]
    early = [row(1, [1], 1), row(3, [2], 1)]
    assert methods._approve(base, early, True, CLOCK) == "LATER_DECISION"
    assert methods._approve(base, early, False, CLOCK) == "APPLY"
    assert methods._approve(base, [early[0], row(3, [2], 2)], False, CLOCK) == "LATER"
    assert methods._approve(base, [early[0]], False, CLOCK) == "COUNT"
    assert methods._approve(base, [early[0], row(3, [3], 1)], False, CLOCK) == "SET"


def test_guard_interrupt_and_no_wait():
    data = (*twins.fixture(27000), 1)

    def stop(request=False):
        if request:
            raise TimeoutError("stop window")

    with pytest.raises(TimeoutError, match="stop window"):
        _run(data, *_reference(data), guard=stop)
    data = data[0], (0, 0, 0), 1
    result = _run(data, *_reference(data), guard=stop)
    assert not result["branches"] and not result["offers"]
    assert all(not p["changes"] and p["trips"] == 2 for p in result["plans"].values())
