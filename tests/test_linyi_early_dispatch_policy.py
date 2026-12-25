"""Visible-prefix, hard overflow and gate coverage. Artificial tickets only."""
from dataclasses import replace
from pathlib import Path

import pytest

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_rolling_v1.examples import FOUR, single_boxes
from experiments.linyi_rolling_v1.hands import public_action
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.simulation import simulate as previous
from experiments.linyi_early_dispatch.hands import EXPECTED, example_inputs, strip_time
from experiments.linyi_early_dispatch.policy import Departure, _verdict
from experiments.linyi_early_dispatch.replay import audit, simulate, verify_times

CLOCK = read(Path(__file__).resolve().parents[1]/"experiments/linyi_rolling_v1/design.json")["clock"]
BUDGET = Budget()


def toy(key="quiet", *, arm="E1", cap=128):
    case, scans = example_inputs()[key]
    q = []
    events = simulate(case, scans, 1, CLOCK, arm, lambda tag,row:q.append(row) if tag=="candidate" else None,
                      BUDGET, cap)
    stats = audit(case, scans, 1, CLOCK, arm, events, q, BUDGET, cap)
    return events, q, stats


def state(case, scans, now=FOUR):
    jobs = tuple(Ticket(i, at, case.customers[i], *case.ledger[i]) for i, at in enumerate(scans,1))
    return State(jobs, now, case.count)


@pytest.mark.parametrize("key", EXPECTED)
def test_expected(key):
    case, scans = example_inputs()[key]
    old = previous(case, scans, 1, CLOCK, "G1", lambda *_: None)
    base, _, control = toy(key, arm="G1")
    early, _, candidate = toy(key)
    assert list(map(public_action, old)) == list(map(public_action, base))
    assert not control["unsent"]
    assert (control["trips"],candidate["trips"],candidate["unsent"],early[1]["why"]) == EXPECTED[key]
    assert not control["late"] and not candidate["late"]


@pytest.mark.parametrize("first,second", [
    ("quiet","four"), ("four","five"), ("five","third"), ("five","late"), ("q3_thin","q3_wide")])
def test_identical_prefix(first, second):
    assert [strip_time(v) for v in toy(first)[0][:2]] == [strip_time(v) for v in toy(second)[0][:2]]


def test_quiet_per_ticket_not_just_mean():
    rows, queries, _ = toy()
    decision = rows[1]
    assert decision["screen"]["ready_floor"] == 1680
    # Full height: volume is 50,400 > 45,000 and minimum floor is 1,680 > 1,500.
    assert decision["screen"]["bounds"] == ["VOLUME", "FLOOR"]
    assert decision["paths"] == {
        "early":dict(loads=[[1],[2,3]], exits=[16690,31120], left=[]),
        "hold":dict(loads=[[1,3],[2]], exits=[31120,45490], left=[])}
    assert decision["sent"] == [1]
    assert {t["scope"] for t in queries if t["tickets"]==[2,3]} == {"real","look"}
    assert toy("one_later")[0][1]["why"] == "LATER"
    assert toy("weight")[0][1]["screen"]["bounds"] == ["MASS"]


def test_cap_applies_per_slot_even_if_both_paths_share_results():
    first, _, _ = toy()
    n = first[1]["meter"]["extra"]
    assert n > 1
    at, _, _ = toy(cap=n)
    below, _, _ = toy(cap=n-1)
    assert at[1]["why"] == "EARLY" and at[1]["meter"]["extra"] == n
    assert below[1]["choice"] == "WAIT" and below[1]["fallback"] == "CAP" and below[1]["paths"] == {}
    assert toy(cap=0)[0][1]["why"] == "CAP"
    case, scans = example_inputs()["quiet"]
    method = Departure("E1", case.vehicle, case.kinds, CLOCK, cap=n)
    st = state(case, scans)
    fresh, reuse = method.decide(st), method.decide(st)
    assert fresh["meter"]["extra"] == reuse["meter"]["extra"] == n
    assert reuse["meter"]["hits"] == reuse["meter"]["logical"]
    method.cap = n-1
    assert method.decide(st)["fallback"] == "CAP"


def test_eligibility_boundary_and_same_head():
    case, scans = example_inputs()["quiet"]
    st = state(case, scans)
    method = Departure("E1", case.vehicle, case.kinds, CLOCK)
    one = method.decide(replace(st,budget=1))
    assert one["why"] == "QUOTA" and one["action"] == "WAIT"
    assert method.decide(replace(st,budget=0))["action"] == "NO_BUDGET"
    already = method.decide(replace(st,waited=frozenset({1})))
    assert already["why"] == "NO_PERMIT" and already["sent"] == [1] and not already["forecast"]
    with pytest.raises(ValueError):
        method.decide(replace(st,time=0))
    with pytest.raises(ValueError):
        method.decide(replace(st,queue=st.queue[::-1]))
    with pytest.raises(ValueError):
        Departure("T0",case.vehicle,case.kinds,CLOCK)


def test_unknown_lookups_count_on_reuse():
    sq = (30,25,30,1000)
    case = single_boxes((sq,(50,15,30,1000),sq))
    st = state(case, (900,1200,13500))
    agent = Departure("E1",case.vehicle,case.kinds,CLOCK,limit=Budget(0,0,0))
    fresh, hit = agent.decide(st), agent.decide(st)
    for e in (fresh,hit):
        assert e["forecast"]==[1,3] and e["choice"]=="WAIT" and e["why"]=="UNKNOWN"
        assert e["meter"]["touches"] and not e["paths"]
    assert fresh["meter"]["unknown"] >= 1 and hit["meter"].get("unknown",0) == 0
    assert hit["meter"]["hits"] == hit["meter"]["logical"]


def test_column_aggregation_equality_not_overflow():
    # 750*100*100000 = (30*25)*10000000, exactly at the stacking limit.
    sq = (30,25,15,750,10**7)
    case = single_boxes((sq,sq,sq,sq))
    st = state(case,(1000,1100,1200,13500))
    v = Departure("E1",case.vehicle,case.kinds,CLOCK).decide(st)
    assert v["why"]=="NO_BOUND" and v["screen"]["ready_floor"]==1500
    assert v["screen"]["ready_ids"]==[1,2,3] and v["screen"]["pending_ids"]==[4]
    assert v["screen"]["permit_floor"]==1500
    for shape in ((30,25,15,751,10**7),(30,25,15,1000,10**7),(30,25,16,750,10**7)):
        weak = single_boxes((shape,shape,shape,shape))
        trial = state(weak,(1000,1100,1200,13500))
        illegal = Departure("E1",weak.vehicle,weak.kinds,CLOCK).decide(trial)
        assert illegal["why"]=="NO_PERMIT" and illegal["sent"]==[1,2]


def test_floor_only_and_precise_leaving_boundary():
    shapes = [(60,w,16,1000)for w in (16,12,9)]
    case = single_boxes(shapes)
    st = state(case,(3600,4200,13500))
    v = Departure("E1",case.vehicle,case.kinds,CLOCK).decide(st)
    assert v["why"]=="EARLY" and v["screen"]["bounds"]==["FLOOR"]
    assert v["screen"]["ready_volume"] == 26880
    one = single_boxes([(1,1,1,1000)])
    method = Departure("E1",one.vehicle,one.kinds,CLOCK)
    assert method.decide(state(one,(FOUR-1799,)))["action"]=="EMPTY"
    assert method.decide(state(one,(FOUR-1800,)))["sent"]==[1]
    assert method.decide(state(one,(2290,),now=172800))["exit"] == 172800+2290
    assert method.decide(state(one,(2289,),now=172800))["action"]=="BLOCKED"


def test_verdict_allows_equal_dock_deadline():
    a = dict(loads=[[1],[2]],exits=[9,30],left=[])
    b = dict(loads=[[1],[2]],exits=[19,30],left=[])
    both = dict(early=a,hold=b)
    assert _verdict(both,0,30)=="EARLY"
    assert _verdict(both,0,29)=="DOCK"
    assert _verdict(both,1,40)=="UNKNOWN"
    assert _verdict(dict(early=b,hold=b),0,40)=="NO_GAIN"


@pytest.mark.parametrize("field",["ns","phase","slot","overhead","geometry","bad_type","log"])
def test_damaged_times(field):
    ev, q, _ = toy()
    e = ev[1]
    if field=="ns":
        e["ns"]+=1
    elif field=="phase":
        q[0]["phase"]="hold"
    elif field=="slot":
        q[0]["slot"]+=1
    elif field=="overhead":
        e["timing"]["overhead_ns"]+=1
    elif field=="geometry":
        q[0]["ns"]+=1
    elif field=="bad_type":
        e["timing"]["permit"]["log_ns"]=False
    elif field=="log":
        e["timing"]["screen"]["log_ns"]+=1
        e["timing"]["screen"]["other_ns"]-=1
    with pytest.raises(ValueError):
        verify_times(ev,q)
