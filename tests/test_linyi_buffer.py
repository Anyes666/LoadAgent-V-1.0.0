import pytest
from experiments.linyi_rejoin import twins
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_window_plan.engine import cut
from experiments.linyi_buffer import robust


def exercise(case,scans,slot,lag,whole):
    base=twins.dispatch(case,scans)
    view,_=cut(case,scans,base,1,slot-1,CLOCK)
    late=robust.shifted(view,CLOCK,lag)
    ans=robust.solve(view,CLOCK,late,whole,None,dict(per_offer=16,nodes=297216,seed=0),lambda *_:None)
    robust.audit(view,CLOCK,late,ans)
    return ans


@pytest.mark.parametrize("delta",[0,1,60,300,600,1200])
@pytest.mark.parametrize("whole",[False,True])
def test_twins(delta,whole):
    case,scans=twins.fixture(26700)
    r=exercise(case,scans,3,delta,whole)
    assert r["status"]==("OPTIMAL" if delta<=300 else "IMPOSSIBLE")
    assert r["saved_s"]==(28800 if delta<=300 else None)


def test_multiple_kickoffs():
    case=single_boxes([(60,w,10,1000) for w in (4,4,17,5,6,9)],quota=3)
    scans=(3600,7200,13500,18000,21600,25200)
    assert exercise(case,scans,4,600,True)["status"]=="IMPOSSIBLE"
    assert exercise(case,scans,4,600,False)["saved_s"]==43200


def test_invalid_reference():
    case,scans=twins.fixture(27000)
    with pytest.raises(ValueError):
        exercise(case,scans,3,-1,True)
    with pytest.raises(ValueError):
        exercise(case,scans,3,14401,True)
