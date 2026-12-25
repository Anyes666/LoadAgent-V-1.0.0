"""Synthetic manifests only. No file, registration source or held-out roster."""
import json

import pytest

from experiments.dispatch_holdcheck import judge, methods
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_notice import replay
from experiments.linyi_rejoin import twins
from experiments.linyi_rolling_v1.examples import fixtures, single_boxes
from experiments.linyi_transfer.policy import simulate


def sample(pair):
    data = (*pair, 1)
    budget = Budget()
    queries = []

    def emit(kind, payload):
        if kind == "candidate":
            queries.append(payload)

    ref = replay.reference(simulate(*data, CLOCK, "R", emit, budget))
    result = methods.run_case(data, CLOCK, ref, queries, None, budget, lambda *args: None)
    return data, CLOCK, ref, queries, budget, json.loads(json.dumps(result))


@pytest.mark.parametrize("last", [27000, 27001])
def test_boundary_and_equal_outcomes(last):
    args = sample(twins.fixture(last))
    times = judge.validate(*args)
    assert len(times) == 19 and times["R"] == {1: 31120, 2: 31120, 3: 45490}
    for h in range(6):
        expected = {1: 16690, 2: 31120, 3: 31120} if last == 27000 and h >= 2 else times["R"]
        assert all(times[m+str(h)] == expected for m in "FWG")
    if last == 27000:
        assert args[-1]["plans"]["G2"]["changes"] == [[1, 3, "F", 3]]


def test_different_endpoints_and_strict_gain():
    args = sample(fixtures()["q2_joint"])
    times = judge.validate(*args)
    assert times["F5"] == {1: 16690, 2: 31120, 3: 31120, 4: 59890}
    assert times["G5"] == times["W5"] == {1: 16690, 2: 31120, 3: 31120, 4: 45490}
    assert args[-1]["plans"]["G5"]["changes"] == [[1, 4, "W", 4]]


def test_incomplete_batch_same_count_different_leftover():
    args = sample(fixtures()["q1_quota"])
    times = judge.validate(*args)
    assert all(set(x) == {1, 2, 3} for x in times.values())
    # Same box type and count, different ticket. Substitute in both the manifest and layout.
    leg = args[-1]["plans"]["W4"]["loads"][-1]
    leg[1][0] = leg[2][0][0] = 4
    with pytest.raises(ValueError):
        judge.validate(*args)


def test_two_waits_incomplete_and_rejected_suffix():
    case = single_boxes([(60, w, 10, 1000) for w in (14, 4, 14)*2], quota=3)
    args = sample((case, (3600, 13500, 27000, 46800, 56700, 70200)))
    assert all(set(x) == set(range(1, 6)) for x in judge.validate(*args).values())
    assert args[-1]["plans"]["G5"]["changes"] == [[1, 3, "F", 3]]
    args[-1]["branches"]["4"].pop()
    with pytest.raises(ValueError):
        judge.validate(*args)


def test_vetoed_f_does_not_contribute_a_phantom_truck():
    data, c, ref, queries, budget, _ = sample(twins.fixture(27000))
    ref[3]["fallback"] = "CAP"
    result = methods.run_case(data, c, ref, queries, None, budget, lambda *args: None)
    times = judge.validate(data, c, ref, queries, budget, result)
    assert times["R"] == times["F2"] != times["G2"] == times["W2"]


def test_boundaries_for_ready_and_due():
    data = (*twins.fixture(27000), 1)
    path = {1: ((1,), (None,))}
    # First departure exactly at the deadline, then one second outside either bound.
    c = dict(CLOCK, due=16690-3600, ready=14400-3600)
    assert judge._route(data, c, path) == {1: 16690}
    for wrong in (dict(c, due=c["due"]-1), dict(c, ready=c["ready"]+1)):
        with pytest.raises(ValueError, match="service window"):
            judge._route(data, wrong, path)


@pytest.mark.parametrize("field", [
    "quota", "exit", "duplicate", "scope", "suffix", "first_return", "mapping", "negative_entry",
    "box", "slot", "count", "summary", "decision", "meter", "missing_offer", "coordinates", "stage",
])
def test_corruption_is_detected(field):
    args = sample(fixtures()["q2_joint"])
    _, _, ref, queries, _, result = args
    g = result["plans"]["G5"]
    w = result["offers"][-1]
    if field == "quota":
        ref[2]["budget"] += 1
    elif field == "exit":
        ref[2]["exit"] += 1
    elif field == "duplicate":
        g["loads"].append(g["loads"][0])
    elif field == "scope":
        queries.clear()
    elif field == "suffix":
        result["branches"]["1"][-1]["why"] = "RECOVER"
    elif field == "first_return":
        w["end"] += 1
    elif field == "mapping":
        w["local_ids"].reverse()
    elif field == "negative_entry":
        w["chosen"][-1]["entry"] = -1
    elif field == "box":
        w["attempts"][0]["layout"][0][3] += 100
    elif field == "slot":
        g["loads"][0][0] = 0
    elif field == "count":
        g["loads"].pop()
    elif field == "summary":
        g["saved_s"] += 1
    elif field == "decision":
        g["decisions"][0]["common"] -= 1
    elif field == "meter":
        result["meters"]["F"]["queries"] += 1
    elif field == "missing_offer":
        result["offers"].pop()
    elif field == "coordinates":
        g["loads"][0][2][0][3] += 1  # geometrically valid but not the certified layout
    elif field == "stage":
        w["attempts"][0]["attempts"][0]["status"] = "UNRESOLVED"
    with pytest.raises(ValueError):
        judge.validate(*args)


def test_common_interval_veto_and_individual_delay():
    # Pure timing comparison, using only the number of boxes and tickets per leg.
    a = ((1,), (None,))
    b = ((2,), (None,))
    w = (4, {1: a, 3: b})
    f = (4, {1: a, 2: b})
    base = {3: a, 4: b}
    assert judge._compare(base, CLOCK, [1], 1, 4, f, w) == "LATER"
    assert judge._compare(base, CLOCK, [1, 2], 1, 4, (None, f[1]), w) == "LATER_DECISION"
    assert judge._compare(base, CLOCK, [1], 1, 4, (None, f[1]), w) == "APPLY"
    assert judge._first_return(base, w[1], CLOCK, 1, 5, blocked={2}) == (None, 2)
    assert judge._first_return(base, w[1], CLOCK, 1, 5) == (4, 4)
