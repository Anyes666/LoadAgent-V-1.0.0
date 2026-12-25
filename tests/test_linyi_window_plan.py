from copy import deepcopy
from random import Random

import pytest

from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_notice import replay
from experiments.linyi_rejoin import twins
from experiments.linyi_window_plan import engine as e,panel
from experiments.linyi_rolling_v1.examples import single_boxes

OPTIONS=dict(per_offer=16,nodes=297216,seed=0,horizons=[0,1,2,3])

@pytest.mark.parametrize("t",[27000,27001])
def test_announce_or_keep(t):
    case,scans=twins.fixture(t)
    base=replay.reference(twins.dispatch(case,scans))
    r=panel.evaluate((case,scans,1),CLOCK,base,None,OPTIONS,lambda *args:None)
    for h in OPTIONS["horizons"]:
        q=r["plans"][f"W{h}"]
        assert q["trips"]==2 and not q["later"]
        assert q["saved_s"]==28800*int(t==27000 and h>=2)
        assert q==r["plans"][f"K{h}"]


def test_unobserved_suffix_and_misaligned_input():
    case,scans=twins.fixture(27000)
    ref=replay.reference(twins.dispatch(case,scans))
    other=deepcopy(case)
    other.customers[3]={2:9000}
    alt=ref[:2]+[None]
    assert e.cut(case,scans,ref,1,0,CLOCK)==e.cut(other,(3600,13500,86400),alt,1,0,CLOCK)
    view,_=e.cut(case,scans,ref,1,2,CLOCK)
    with pytest.raises(ValueError):
        e.plan(view._replace(initial=(2,)),CLOCK,None,OPTIONS)
    with pytest.raises(ValueError):
        e.plan(view._replace(reference=((2,(1,2),31121),)),CLOCK,None,OPTIONS)


def test_capped_unknown_and_rejected_preservation(monkeypatch):
    case,scans=twins.fixture(27000)
    ref=replay.reference(twins.dispatch(case,scans))
    view,ids=e.cut(case,scans,ref,1,2,CLOCK)
    valid=e.plan(view,CLOCK,None,OPTIONS)
    assert e.plan(view,CLOCK,None,dict(OPTIONS,per_offer=1))["cap"]
    ref[3]["unknown"]=1
    _,unfiltered=panel.apply(case,CLOCK,ref,{(1,2):(ids,valid)},2,False)
    _,filtered=panel.apply(case,CLOCK,ref,{(1,2):(ids,valid)},2,True)
    assert unfiltered["changes"]==[[1,3]] and not filtered["changes"]
    bad=deepcopy(valid)
    bad["attempts"][0]["layout"][0][3]+=100
    with pytest.raises(ValueError):
        e.restore(bad,ids,case,CLOCK)
    monkeypatch.setattr(e,"position",lambda *args:dict(layout=None))
    missed=e.plan(view,CLOCK,None,OPTIONS)
    assert missed["unknown"]==1 and not missed["chosen"] and missed["saved_s"]==0
    assert missed["relaxed_best_s"]==28800


@pytest.mark.parametrize("seed",range(33))
def test_width_bound_against_three_ticket_orders(seed):
    rng=Random(seed)
    a,b,c=(rng.randint(1,12),rng.randint(1,12),rng.randint(10,20))
    case=single_boxes([(60,w,10,1000) for w in (a,b,c)],quota=2)
    t=rng.choice((27000,27001))
    view=e.Offer(case,(3600,13500,t),(1,),((2,(1,2),31120),(3,(3,),45490)),3,1)
    plan=e.plan(view,CLOCK,None,OPTIONS)
    assert plan["saved_s"]==(28800 if t==27000 and b+c<=25 else 0)
