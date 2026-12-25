"""Decision boundary, information restriction, and constructive regressions."""
from copy import deepcopy

import pytest

from experiments.linyi_public_fifo.inputs import Case, Vehicle, Kind
from experiments.linyi_visible_capacity.examples import CLOCK, strip, scenario, pack, pair, missing_prefix
from experiments.linyi_visible_capacity.screen import (
    select, assess, ready, manifest, residual, choices_of_size, fixed,
)


def cut(case, scans, h=0, exact=True):
    return select(case, scans, CLOCK, 1, [dict(slot=0, sent=[])], h, exact_prefix=exact)


@pytest.mark.parametrize("h", range(6))
def test_indistinguishable_actions(h):
    out=pair(h)
    assert out["orders"]==13+2*h and out["length"]==115+10*h
    assert out["vehicles"]==12+h and out["known"]==1+2*h
    for key,world in out["worlds"].items():
        for action,row in world.items():
            assert row["visible"]=="OPEN"
            assert (row["lower_missing"]==0)==((key=="rush")== (action=="SEND"))


def test_exact_prefix_is_essential():
    x=missing_prefix()
    assert (x["incomplete_treated_as_exact"],x["correct_order"],x["fallback_to_registered"])==(3,2,0)


def test_poison_after_cutoff_does_not_enter_decision():
    case,scans,_=scenario(5,"split")
    before=deepcopy(case)
    partial=case._replace(customers={i:case.customers[i] for i in range(1,12)},
                          ledger={i:case.ledger[i] for i in range(1,12)},kinds={5:case.kinds[5]})
    a,b=cut(case,scans,5),cut(partial,scans,5)
    assert a==b and set(a.kinds)=={5} and len(a.orders)==11
    assert assess(a)==assess(b) and len(ready(a))==1
    assert cut(case,scans,5,False)==cut(case,scans,0)
    assert case==before


def test_release_forecast_boundary_and_invalid_history():
    c=strip([1]*5,2)
    scans=[12600,12601,14400,28800,28801]
    a,b=cut(c,scans),cut(c,scans,1)
    assert len(a.orders)==3 and len(b.orders)==4
    assert len(ready(a))==len(ready(b))==1
    with pytest.raises(ValueError):
        manifest(b,(1,2))
    with pytest.raises(ValueError):
        select(c,scans,CLOCK,1,[],1,exact_prefix=True)
    with pytest.raises(ValueError):
        select(c,scans,CLOCK,1,[dict(slot=0,sent=[1],exit=2600)],1,exact_prefix=True)


def test_no_queue_bypass_and_no_unverified_release():
    c=strip([1]*5,2)
    a=cut(c,[0]*5)
    assert choices_of_size(a,3)==[(1,2,3),(1,2,4),(1,3,4)]
    for ids in [(2,3),(1,4),(1,1),(1,2,3,5,4)]:
        with pytest.raises(ValueError):
            manifest(a,ids)
    with pytest.raises(ValueError):
        residual(a,[1,3],pack(c,[1]))
    with pytest.raises(ValueError):
        residual(a,[],pack(c,[1]))
    with pytest.raises(ValueError):
        manifest(cut(c._replace(count=0),[0]*5),(1,))
    scoped=assess(a,(1,3),pack(c,[1,3]))
    assert scoped["quota"]==1 and scoped["known_left"]==3
    assert scoped["public_plan"]==[[2,[2,4,5]]]


def test_due_exact_and_one_second_late():
    c=strip([2],1)
    threshold=fixed(CLOCK)+CLOCK["each"]
    hist=[dict(slot=i,sent=[]) for i in range(12)]
    for delta in (0,-1):
        v=select(c,[threshold+delta],CLOCK,12,hist,0,exact_prefix=True)
        if delta==0:
            assert assess(v,[1],pack(c,[1]))["state"]=="OPEN"
        else:
            with pytest.raises(ValueError):
                manifest(v,[1])
        assert assess(v)["lower_missing"]==1


def test_area_open_cannot_authorize_departure():
    # Any two 6-by-6 footprints must overlap on both axes, yet 72 <= 100.
    c=Case(Vehicle(10,10,1,200),1,{1:Kind(6,6,1,1,0,0)},
           {1:{1:1},2:{1:1}},{1:(1,1,36),2:(1,1,36)})
    v=cut(c,[0,0])
    assert assess(v)["state"]=="OPEN" and assess(v)["area"]==1
    with pytest.raises(ValueError,match="overlap"):
        assess(v,[1,2],[[1,1,1,0,0,0,6,6,1],[2,1,1,4,4,0,6,6,1]])


def test_height_and_bearing_change_only_the_stack_bound():
    one=Kind(10,10,1,1,0,999)
    c=Case(Vehicle(10,10,2,200),1,{1:one},
           {1:{1:1},2:{1:1}},{1:(1,1,100),2:(1,1,100)})
    no=assess(cut(c,[0,0]))
    yes=assess(cut(c._replace(kinds={1:Kind(10,10,1,1,0,1000)}),[0,0]))
    assert no["volume"]==yes["volume"]==1
    assert (no["area"],yes["area"])==(2,1)


def test_partial_audit_last_ticket_and_tight_deadline():
    from experiments.linyi_visible_capacity.diagnostic import independent_partial
    case=strip([10,1],1)
    scans=(0,1)
    assert independent_partial(case,scans,CLOCK,1,[(1,[1])])==1
    single=strip([3],1)
    last=fixed(CLOCK)+CLOCK["each"]
    assert independent_partial(single,(last,),CLOCK,12,[(12,[1])])==1
    with pytest.raises(ValueError, match="partial deadline"):
        independent_partial(single,(last-1,),CLOCK,12,[(12,[1])])


@pytest.mark.parametrize("first", [1, 7, 13])
def test_do_not_crop_the_last_legal_slot(first):
    from experiments.linyi_visible_capacity.minimum import analyze
    from experiments.linyi_visible_capacity.independent import audit
    c=strip([10]*12,12)
    scans=[first*CLOCK["step"]-CLOCK["ready"]]*12
    z=analyze(c,scans,CLOCK,first)
    assert z["state"]=="OPEN" and z["area"]==z["volume"]==12
    assert z["plan"][-1][0]==first+11
    assert audit(c,scans,CLOCK,first,z)
    late=analyze(c,scans,CLOCK,first+1)
    assert late["state"]=="IMPOSSIBLE" and audit(c,scans,CLOCK,first+1,late)
