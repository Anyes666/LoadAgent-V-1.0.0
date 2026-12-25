"""Synthetic T trajectories. Two separated waves make a second advance observable."""
import pytest

from experiments.linyi_guarded.policy import ARMS, Guard, play
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_shadow_fill import once
from experiments.linyi_signal.hands import strip
from experiments.linyi_six_recheck.journal import journal, read_trace
from experiments.linyi_transfer import policy, review


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)
WIDTHS = (10, 10, 4, 14, 10, 10, 4)
SCANS = (1000, 1200, 13500, 16500, 44200, 44400, 56700)


def _run(root, arm="D1", widths=WIDTHS, scans=SCANS, cap=128, quota=4):
    catalog = [(60, w, 30, 1000) for w in WIDTHS]
    case = single_boxes([(60, w, 30, 1000) for w in widths], quota, catalog)
    budget = Budget(0, 0)
    (root / "traces").mkdir(parents=True)
    data = case, scans, 1, CLOCK
    with journal(root / "traces/toy_R.jsonl.gz") as emit:
        policy.simulate(*data, "R", emit, budget, cap)
    ref, queries = read_trace(root, "toy", "R", scans, CLOCK["step"])
    review.validate(*data, "R", ref, queries, budget, cap)
    with journal(root / "traces/toy_T.jsonl.gz") as emit:
        rows = once.simulate(*data, arm, emit, ref, budget, cap)
    events, candidates = read_trace(root, "toy", "T", scans, CLOCK["step"])
    assert events == rows
    return dict(case=case, scans=scans, days=1, clock=CLOCK, arm=arm, events=events,
                candidates=candidates, budget=budget, cap=cap, reference=ref)


@pytest.mark.parametrize("arm", ARMS)
def test_only_first_advance_even_when_guard_would_fire_again(tmp_path, arm):
    data = _run(tmp_path, arm)
    rows, ref = data["events"], data["reference"]
    _, repeated = play(data["case"], SCANS, 1, CLOCK, arm, lambda *_: None, ref, data["budget"])
    assert [e["slot"] for e in repeated if e["why"] == "ADVANCE"] == [1, 4]
    assert [strip(e) for e in rows[:2]] == [strip(e) for e in repeated[:2]]
    assert rows[1]["sent"] == [1, 2] and rows[1]["why"] == "ADVANCE"
    assert ref[2]["sent"] == [1, 2, 3] and rows[2]["sent"] == [3, 4]
    assert rows[4]["action"] == "WAIT" and rows[5]["sent"] == [5, 6, 7]
    for row in rows[2:]:
        assert (row["why"], row["details"], row["queries"]) == ("R", {}, [])
        assert row["sent"] == row["original"]["sent"]
    assert once.validate(**data) == dict(trips=3, waits=[15720, 15520, 17620, 14620,
                                                       30150, 29950, 17650],
                                        late=0, unknown=0, fallback=0)


def test_one_dispatcher_and_no_forecasts_after_change_or_planning_in_review(tmp_path, monkeypatch):
    calls, forecasts = [], []
    dispatch, forecast = policy.Dispatch.decide, Guard.forecast

    def track(self, state):
        calls.append(self)
        return dispatch(self, state)

    def count(self, state, *args):
        forecasts.append(state.time)
        return forecast(self, state, *args)

    monkeypatch.setattr(policy.Dispatch, "decide", track)
    monkeypatch.setattr(Guard, "forecast", count)
    data = _run(tmp_path)
    n = len(data["events"])
    assert len(calls) == 2 * n and len(set(calls[n:])) == 1 and calls[n] is not calls[0]
    assert forecasts == [0, 14400]

    def forbidden(*args):
        raise AssertionError("review must use certificates only")

    monkeypatch.setattr(policy.Dispatch, "decide", forbidden)
    monkeypatch.setattr(Guard, "decide", forbidden)
    once.validate(**data)


def test_future_arrivals_do_not_change_first_decision(tmp_path):
    wave = _run(tmp_path / "wave")
    quiet = _run(tmp_path / "quiet", widths=WIDTHS[:3], scans=SCANS[:3])
    assert [strip(e) for e in wave["events"][:2]] == [strip(e) for e in quiet["events"][:2]]
    assert once.validate(**quiet)["trips"] == 2


@pytest.mark.parametrize("cap,quota", [(0, 4), (1, 4), (128, 1)])
def test_no_change_under_checker_or_quota_limits(tmp_path, cap, quota):
    data = _run(tmp_path, cap=cap, quota=quota)
    assert all(e["why"] != "ADVANCE" and e["sent"] == r["sent"]
               for e, r in zip(data["events"], data["reference"], strict=True))
    result = once.validate(**data)
    assert result["trips"] <= quota and result["fallback"] == (2 if cap < 2 else 0)


@pytest.mark.parametrize("change", [
    lambda d: d["events"][1].update(why="R"),
    lambda d: d["events"][1]["queries"][1]["result"].update(layout=[]),
    lambda d: d["events"][2].update(sent=[1, 2, 3]),
    lambda d: d["events"][2].update(exit=999999),
    lambda d: d["events"][2]["original"].update(budget=4),
    lambda d: d["events"][4].update(why="ADVANCE"),
    lambda d: d["events"][4].update(details={"lead": 0}),
    lambda d: d["events"][4].update(queries=d["events"][1]["queries"]),
    lambda d: d["events"][5].update(layout=[]),
    lambda d: d["candidates"].pop(),
    lambda d: d["candidates"].append(d["candidates"][0]),
    lambda d: d["reference"].pop(),
])
def test_reject_tampered_journal(tmp_path, change):
    data = _run(tmp_path)
    change(data)
    with pytest.raises(ValueError):
        once.validate(**data)
