import pytest

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_rejoin import twins
from experiments.linyi_notice import signals as s,replay as r
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_transfer.policy import simulate


def line(i,g=(),end=0,reason="BASE",unk=0):
    return dict(slot=i,sent=list(g),exit=end,why=reason,unknown=unk,fallback=None)


def sample():
    a=[line(0),line(1),line(2,[1,2],31120),line(3,[3],45490),line(4,[4],59890)]
    b=[line(0),line(1,[1],16690),line(2,[2,3],31120),line(3),line(4,[4],59890)]
    return a,b


def test_state_and_time_bound():
    a,b=sample()
    assert s.return_end(a,b,1,2)==3
    assert s.return_end(a,b,1,1) is None
    assert s.return_end(a,b,1,0) is None
    assert s.return_end(a,a,1,4) is None
    assert s.join(a,{1:b},2)==(b,[[1,3]])
    assert s.join(a,{1:b},1)==(a,[])
    b[2]["exit"]+=1
    assert s.return_end(a,b,1,3) is None


def test_control_expired_or_wrong_ticket():
    a,b=sample()
    b[2]["sent"]=[2,4]
    assert s.return_end(a,b,1,2) is None
    b[2]["sent"]=[1,2]
    with pytest.raises(ValueError):
        s.return_end(a,b,1,2)


@pytest.mark.parametrize("name,v",[("why","RECOVER"),("unknown",1),("fallback","CAP")])
def test_unknown_or_protection(name,v):
    a,b=sample()
    b[2][name]=v
    assert s.return_end(a,b,1,2) is None
    assert s.return_end(a,b,1,2,False)==3


def test_uses_nothing_horizon_does_not_include():
    a,b=sample()
    b[3]=None
    assert s.join(a,{1:b},1)==(a,[])
    b[2]["sent"]=[2]
    assert s.join(a,{1:b},1)==(a,[])  # same used set by slot 2, still one truck ahead


def test_information_cost():
    rows=[]
    for v in (27000,27001):
        case,scans=twins.fixture(v)
        ref=twins.dispatch(case,scans)
        rows.append(s.observe(case,scans,ref,1,CLOCK))
    assert rows==[dict(P0=True,P2=False,N1=True),dict(P0=True,P2=False,N1=False)]


def test_sustained_requires_two_halves():
    case=single_boxes([(60,w,10,1000) for w in (7,7,2)])
    def build(*t):
        q=tuple(Ticket(i,n,case.customers[i],*case.ledger[i]) for i,n in enumerate(t,1))
        return s.push(q,14400,case.vehicle,case.kinds,CLOCK)
    assert build(6300,6301,13500)==dict(P0=True,P2=True)
    assert build(6300,6300,13500)==dict(P0=True,P2=False)
    assert build(0,6300,13500)==dict(P0=False,P2=False)
    with pytest.raises(ValueError):
        build(3600,6301,14401)


def test_accidental_benefit_is_disallowed():
    data={}
    for f in (381,382):
        for suffix in "AB":
            data[str(f)+suffix]=dict(unknown_slots=0,cap_slots=0,both_full=True,
                    trips=3,base_trips=3,saved_s=90 if f==381 else 0,earlier=1,later=0,
                    unsent=0,extra_missing=0,changes=[],cover_failure=0)
    ans=r.evaluate(data,False)
    assert ans["passed"] and not ans["robust"]
    assert ans["panels"]["all"]["leave_out_failed"]==["381"]
    data["382B"]["trips"]=4
    data["381A"]["trips"]=2
    assert not r.evaluate(data,False)["passed"]
    data["382B"]["unknown_slots"]=1
    assert r.evaluate(data,True)["passed"]
    data["381A"]["later"]=1
    assert not r.evaluate(data,True)["passed"]


@pytest.mark.parametrize("last,eligible",[(27000,True),(27001,False)])
def test_tiny_advance_and_assessment(tmp_path,last,eligible):
    case,scans=twins.fixture(last)
    queries=[]
    def record(name,x):
        if name=="candidate":
            queries.append(x)
    control=r.reference(simulate(case,scans,1,CLOCK,"R",record))
    (tmp_path/"suffix").mkdir()
    data=case,scans,1
    actual=r.materialize(tmp_path,"toy",data,CLOCK,control,queries,1,Budget(),128,False,None)
    assert actual==r.materialize(tmp_path,"toy",data,CLOCK,control,queries,1,Budget(),128,True,None)
    results=r.decisions(data,CLOCK,control,{1:actual},[0,1,2,3])
    assert bool(results["plans"]["H2"]["changes"])==eligible
    assert results["plans"]["P0"]["extra_missing"]==int(not eligible)
    assert results["plans"]["P2"]["trips"]==2
    assert results["plans"]["H1"]["saved_s"]==0
    assert results["plans"]["H2"]["saved_s"]==28800*eligible
    assert not results["plans"]["H2"]["extra_missing"]
