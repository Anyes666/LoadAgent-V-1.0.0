"""Result preservation for the independent transfer query filter."""
from unittest.mock import patch

import pytest

from experiments.linyi_rolling_v1.hands import public_action
from experiments.linyi_transfer import policy
from experiments.linyi_transfer.hands import examples
from experiments.linyi_transfer_audit.pruning import LeanDispatch, evaluate

CLOCK=dict(ready=1800,step=14400,due=172800,response=1800,gate=45,work=415,each=30)


@pytest.mark.parametrize("name",list(examples()))
@pytest.mark.parametrize("arm",("G2","E2"))
def test_does_not_change_releases(name,arm):
    case,scans=examples()[name]
    out=[]
    def go(cls,cap):
        captured=[]
        with patch.object(policy,"Dispatch",cls):
            def emit(tag,body):
                if tag=="candidate" and body["phase"]=="exchange":
                    captured.append(body["tickets"])
            events=policy.simulate(case,scans,1,CLOCK,arm,emit,cap=cap)
        return events,len(captured)
    for limit in (0,1,128):
        original,n=go(policy.Dispatch,limit)
        alternative,j=go(LeanDispatch,limit)
        count,_=evaluate(case,scans,CLOCK,arm,original)
        assert [public_action(e) for e in original]==[public_action(e) for e in alternative]
        assert 0<=j<=n
        assert count["before"]==n and count["after"]==j
        out.append((n,j))
    if name=="extra_third":
        assert out[-1][0]==out[-1][1]>0
    if name=="q1_loading":
        assert out[-1][0]==out[-1][1]>0


def test_avoid_dominated_pair():
    from experiments.linyi_rolling_v1.examples import single_boxes
    case=single_boxes([(60,i,30,1000) for i in (11,7,9,8)])
    scans=(0,0,0,0)
    original=policy.simulate(case,scans,1,CLOCK,"E2",lambda *args:None)
    counts,detail=evaluate(case,scans,CLOCK,"E2",original)
    with patch.object(policy,"Dispatch",LeanDispatch):
        new=policy.simulate(case,scans,1,CLOCK,"E2",lambda *args:None)
    assert counts["removed"]==2 and detail[0][1]=="NO_GAIN"
    assert new[1]["exchange"]["reason"]=="NO_GAIN" and new[1]["exchange"]["meter"]["checks"]==1
    assert new[1]["sent"]==original[1]["sent"]==[1,2]
