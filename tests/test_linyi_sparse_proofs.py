"""Tiny exact checks of strict-calendar values and sparse physical evidence."""
from dataclasses import asdict

import pytest

from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_loading_check.checker import check
from experiments.linyi_frontier.library import Library
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_sparse_proofs import selection,opportunities


def setup(width):
    case=single_boxes([(60,width,30,100)]*2,quota=2)
    lib=Library(case)
    for g in ((1,),(2,),(1,2)):
        d=asdict(check([lib.jobs[i] for i in g],case.kinds,case.vehicle))
        lib.add(g,d,["test"])
    lib.index()
    return lib


def empty():
    return dict(slot=0,status="EMPTY",ready=0,sent=[])


def wait(k,ready=1):
    return dict(slot=k,status="WAIT",first=list(range(1,ready+1)),ready=ready,pending=2-ready,sent=[])


def send(k,*group):
    return dict(slot=k,status="SEND",sent=list(group))


def test_force_wait_or_full_advance_on_known_two_trip_case():
    lib=setup(15)
    base=((0,14500),1,(31090,45490),2)
    trace=dict(timeline=[empty(),wait(1),send(2,1),send(3,2)])
    r=opportunities.explain(lib,base,CLOCK,trace,16690+31090-14500,{})
    q,=r["waits"]
    assert q["send_class"]=="ADVANCE_BETTER" and q["send_attains_optimum"]
    assert q["baseline_loss_min"]==q["baseline_loss_max"]==28800


def test_no_extra_trip_forbids_shipping_part_of_a_single_truck():
    lib=setup(5)
    base=((0,14500),1,(31120,31120),1)
    trace=dict(timeline=[empty(),wait(1),send(2,1,2)])
    q=opportunities.explain(lib,base,CLOCK,trace,2*31120-14500,{})["waits"][0]
    assert q["send_class"]=="NEEDS_TRIP_OR_DELAY"
    assert q["baseline_loss_min"]==q["baseline_loss_max"]==0


def test_telescope_after_repeated_idle_slots():
    lib=setup(5)
    base=((0,0),1,(45520,45520),1)
    trace=dict(timeline=[empty(),wait(1,2),wait(2,2),send(3,1,2)])
    r=opportunities.explain(lib,base,CLOCK,trace,2*16720,{})
    assert [e["baseline_loss_min"] for e in r["waits"]]==[28800,28800]
    with pytest.raises(ValueError,match="root mismatch"):
        opportunities.explain(lib,base,CLOCK,trace,2*16720-1,{})


def test_earlier_actions_are_fixed():
    lib=setup(15)
    base=((0,0),1,(16690,45490),2)
    trace=dict(timeline=[empty(),send(1,1),dict(wait(2),first=[2]),send(3,2)])
    validation={}
    v=opportunities.explain(lib,base,CLOCK,trace,16690+31090,validation)
    assert v["saved_s"]==14400 and len(validation)==2
    for branch in v["waits"][0]["variants"].values():
        assert all(x["loads"][0]==dict(slot=1,tickets=[1]) for x in branch.values())


def test_unknown_can_only_widen_interval():
    def p(x):return {"total_wait_s":x} if x else None
    def pair(a,b):return {"optimistic":p(a),"certified":p(b)}
    x=opportunities.comparison(dict(free=pair(2,4),hold=pair(4,4),send=pair(2,None)))
    assert x["send_class"]=="OPEN" and not x["send_attains_optimum"]
    assert x["baseline_loss_min"]==0 and x["baseline_loss_max"]==2


def test_certification_requires_untampered_physical_witness():
    lib=setup(5)
    entry=dict(tickets=[1,2],pieces=[[5,60],[5,60]])
    cfg=dict(seed=0,initial=100,extra=1000,methods=["corner","slicing","corner_extra"])
    with selection.corner.Runner() as worker:
        calls=selection.search(cfg,entry["pieces"],worker)
        assert selection.validate(cfg,lib,entry,calls)["tickets"]==[1,2]
        assert list(calls)==["corner"]
        calls["corner"]["coords"][1]=calls["corner"]["coords"][0]
        with pytest.raises(ValueError):
            selection.validate(cfg,lib,entry,calls)


def test_unconfirmed_packing_stays_open():
    lib=setup(5)
    entry=dict(tickets=[1,2],pieces=[[5,60],[5,60]])
    cfg=dict(seed=0,initial=0,extra=0,methods=["corner","slicing","corner_extra"])
    with selection.corner.Runner() as worker:
        calls=selection.search(cfg,entry["pieces"],worker)
    assert selection.validate(cfg,lib,entry,calls) is None and len(calls)==3


def test_must_continue_after_the_last_wait():
    lib=setup(5)
    base=((0,0),1,(31120,31120),1)
    with pytest.raises(ValueError,match="reference incomplete"):
        opportunities.explain(lib,base,CLOCK,dict(timeline=[empty(),wait(1,2)]),2*16720,{})
