"""End-to-end acceptance tests using paper examples only."""
from pathlib import Path
import pytest

from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_rolling_v1.examples import FOUR, fixtures
from experiments.linyi_rolling_v1.hands import boundary, execute, ticket
from experiments.linyi_rolling_v1.policy import Policy, State
from experiments.linyi_rolling_v1.simulation import simulate

CLOCK = read(Path(__file__).parents[1] / "experiments/linyi_rolling_v1/design.json")["clock"]


def test_fixed_paper_answers_and_full_information(tmp_path):
    values = execute(tmp_path, CLOCK, lambda message: None)
    assert values["passed_questions"] == 8 and values["inputs"] == 16
    assert values["online_runs"] == 82
    assert read(tmp_path/"summary.json") == values
    assert values["controls"]["extra_third"]["restricted"]["score"][0] == 3
    assert values["controls"]["extra_idle"]["physical"]["score"][0] == 1


def test_boundaries():
    assert boundary(CLOCK)["damaged_layouts_rejected"] == 4


@pytest.mark.parametrize("arm", ["G0", "G1", "P", "T0", "J0", "T1", "J1"])
def test_same_history_ignores_future_orders(arm):
    def prefix(key):
        case, scans = fixtures()[key]
        rows = simulate(case, scans, 1, CLOCK, arm, lambda *_: None)
        data = []
        for r in rows[:2]:
            r.pop("ns")
            r["meter"].pop("geometry_ns", None)
            data.append(r)
        return data

    assert prefix("q3_thin") == prefix("q3_wide")


@pytest.mark.parametrize("arm,base", [("T0", "G1"), ("P", "G0"), ("J0", "G1")])
def test_budget_abort_preserves_root(arm, base):
    case, scans = fixtures()["q2_joint"]
    def calls(mode, cap=None):
        return simulate(case, scans, 1, CLOCK, mode, lambda *_: None, cap=cap)
    zero, original = calls(arm, 0), calls(base)
    assert any(e["fallback"] == "CAP" for e in zero)
    assert [(e["sent"], e["action"]) for e in zero] == [(e["sent"], e["action"]) for e in original]


def test_abort_and_incomplete_are_distinct():
    case, scans = fixtures()["q1_quota"]
    queue = tuple(ticket(case, i, a) for i, a in enumerate(scans, 1))
    result = Policy("J0", case.vehicle, case.kinds, CLOCK).decide(State(queue, FOUR, 1))
    assert result["fallback"] == "INCOMPLETE" and result["sent"] == [1, 2]
    assert result["paths"] and all(p["left"] for p in result["paths"])


def test_decline_future_and_corrupted_ledger():
    case, scans = fixtures()["q1_loading"]
    agent = Policy("J0", case.vehicle, case.kinds, CLOCK)
    with pytest.raises(ValueError, match="future"):
        agent.decide(State((ticket(case, 1, FOUR+1),), FOUR, 1))
    case.ledger[1] = (4, 0, 0)
    with pytest.raises(ValueError, match="quantities"):
        simulate(case, scans, 1, CLOCK, "J0", lambda *_: None)


def test_stress_degradation_and_no_clones_in_execution():
    case, scans = fixtures()["q7_wave"]
    r = simulate(case._replace(count=1), scans, 1, CLOCK, "T1", lambda *_: None)
    assert r[2]["drop_wave"] and r[2]["action"] == "WAIT" and r[3]["sent"] == [1, 2]
    assert {i for row in r for i in row["sent"]} == {1, 2}


def test_original_rule_no_alternative_too_short():
    case, scans = fixtures()["q6_conflict"]
    events = simulate(case, scans, 1, CLOCK, "J0", lambda *_: None)
    assert all(e["choice"] != "S1" and not e["alt"] for e in events)
