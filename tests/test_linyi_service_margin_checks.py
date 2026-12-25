from dataclasses import asdict
import pytest
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_frontier.library import Library
from experiments.linyi_loading_check.checker import check
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_service_margin import diagnose,report,threshold


def case():
    return single_boxes([(60,5,30,100)]*3,quota=2)


def lib(allow):
    l=Library(case())
    for g in [(1,2),(3,)]+([(1,2,3)] if allow else []):
        r=check([l.jobs[i] for i in g],l.case.kinds,l.case.vehicle)
        assert r.verdict=="PLACED"
        l.add(g,asdict(r),["toy"])
    l.index()
    return l


@pytest.mark.parametrize("cutoff",[0,30,1350,14370,14400])
def test_lattice_finds_first_second(cutoff):
    values=set()
    def ok(x):
        values.add(x)
        return x>=cutoff
    assert threshold.smallest(ok,14400,30)==cutoff
    if cutoff:
        assert cutoff-1 in values
    assert threshold.smallest(lambda x:False,14400,30) is None


@pytest.mark.parametrize("known",[True,False])
def test_minimum_delay_toy_threshold_cannot_use_an_unproven_truck(known):
    base=((0,0,0),1,(16720,16720,31090),2)
    d=threshold.analyze(lib(known),base,CLOCK)
    for tag,r in report.margins("toy",d).items():
        assert r["necessary_s"]==30
        assert r["sufficient_s"]==(30 if known else None)
        assert r["possible"] is known and r["threshold_proved"] is known
        if known:
            assert r["latest"]==[1,2] and r["later"]==2 and r["moved_later"]==0
        assert d[tag]["optimistic"]["best"]["total_wait_s"]==3*16750


def test_volume_can_ignore_floor_and_cannot_certify_shipping():
    c=single_boxes([(60,15,7,100)]*2,quota=1)
    model=diagnose.relaxed.prepare(c,CLOCK)
    results=diagnose.plans(model,c,(0,0),1,CLOCK,(172800,)*2,*diagnose.oracle(c,CLOCK))
    assert results["volume"]["area_violations"]==1
    assert results["area"] is None and results["flat"] is None


def test_saved_wait_decomposes_into_calendar_and_same_truck_box_count():
    l=lib(True)
    row=dict(trips=1,total_wait_s=3*16750,loads=[dict(slot=1,tickets=[1,2,3])],saved_ticket_s=3*14400)
    events=[dict(slot=1,status="WAIT",sent=[],ready=3,pending=0,first=[1,2,3]),
            dict(slot=2,status="SEND",sent=[1,2,3])]
    q=diagnose.divergence(l.case,(0,)*3,1,CLOCK,(31150,)*3,row,events,{(1,2,3):l.proof((1,2,3))})
    assert q["first"]["all_ready"]
    assert all(x["saved_s"]==14400 and x["slots_earlier"]==1 and x["fewer_boxes"]==0 for x in q["tickets"])
    events[0]["status"]="SEND"
    with pytest.raises(ValueError):
        diagnose.divergence(l.case,(0,)*3,1,CLOCK,(31150,)*3,row,events,{(1,2,3):l.proof((1,2,3))})


def test_never_report_comparison_when_prior_service_unknown():
    result=report.margins("fake",{k:dict(optimistic=dict(target=1,best=None),
        certified=dict(target=1,best=None)) for k in ("slot","one")})
    assert result["slot"]["proved_impossible"] is True
    assert not result["one"]["possible"] and result["slot"]["sufficient_s"] is None
