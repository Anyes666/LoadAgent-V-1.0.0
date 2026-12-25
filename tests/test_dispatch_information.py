"""Necessary conditions for the order-preserving counterexamples."""
import pytest
from experiments.dispatch_information import proof

C={"step":100,"ready":20}

def rows(*tickets):
    return [dict(slot=i,sent=list(g)) for i,g in enumerate(tickets)]


@pytest.mark.parametrize("size,cut,after",[(2,2,[240,280]),(1,3,[280,380])])
def test_counterpart_retains_every_ticket(size,cut,after):
    x=dict(ready=1,pending=1,action="WAIT",forecast=[1,2] if size==2 else [1])
    if size==1:
        x.update(ready=1,pending=2,forecast=[1,2])
        source=[30,90,95,132,181]
        visible=[30,90,95]
    else:
        source=[30,90,132,181]
        visible=[30,90]
    alt,end=proof.schedule(source,1,C,1,x)
    assert len(alt)==len(source) and alt==visible+after and end==cut


def test_same_last_job_is_preserved():
    x=dict(ready=1,pending=1,action="WAIT",forecast=[1,2])
    assert proof.schedule([30,90],1,C,1,x)==([30,90],2)


def test_window_will_not_be_extended():
    x=dict(ready=1,pending=1,action="WAIT",forecast=[1,2])
    assert proof.schedule([1000,71000,82000],1,dict(step=14400,ready=1800),5,x) is None


def test_prefix_witness_forces_one_postponed_truck():
    s=[30,90,270,275]
    e=rows([],[],[1,2],[3],[4])
    assert proof.forced(s,C,e,1,2)==("CERTIFIED",[[2]])
    assert proof.interval_bound(s,C,e,1)==3   # 1,2,3. The last two could share without workload.
    assert proof.forced([30,70,270,275],C,e,1,2)[0]=="NO_FORCED_TRUCK"
    assert proof.forced(s,C,rows([],[],[1,2],[],[3],[4]),1,2)[0]=="TAIL_WAIT"
    assert proof.forced([30,90,180,275],C,e,1,2)[0]=="NO_RESET"


def test_two_required_slots_and_extra_ticket():
    assert proof.forced([30,90,95,280,380],C,rows([],[],[1,2],[3,4],[5]),1,3)==("CERTIFIED",[[2],[4]])
    assert proof.forced([30,90,95,180,380],C,rows([],[],[1,2],[3,4],[5]),1,3)[0]=="NO_FORCED_TRUCK"


def test_invalid_history_and_unready_ticket():
    with pytest.raises(ValueError):
        proof.schedule([10,20,30],1,C,1,dict(action="SEND",ready=1,pending=0))
    with pytest.raises(ValueError):
        proof.interval_bound([199],C,rows([],[],[1]),1)
