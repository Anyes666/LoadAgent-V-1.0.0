"""Independent enumeration on tiny full-length strips plus invalid cases."""
from itertools import product,combinations
from random import Random

import pytest

from experiments.linyi_rejoin import segments as m, twins
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_frontier.hands import CLOCK


def test_unobservable_last_second():
    proof=twins.prove()
    assert len(proof["fast"]["strict"])==2
    assert len(proof["slow"]["strict"])==1
    assert proof["fast"]["least_delay_if_send_two"]==0


def test_continuation_and_witness():
    ref=(31120,31120,45490)
    early={2:(1,2),3:(3,)}
    for arrival,expected in [(27000,{3:m.Score(-28800,0,((1,(1,)),(2,(2,3))))}),(27001,{})]:
        case,scans=twins.fixture(arrival)
        for strict in [True,False]:
            out,_=m.search(case,scans,CLOCK,ref,early,1,(1,),lambda g:1,strict,True)
            assert out==expected
        with pytest.raises(ValueError):
            m.search(case,scans,CLOCK,ref,early,1,(1,2),lambda g:1,True,False)
    case,scans=twins.fixture(27000)
    state=lambda g:0 if g==(2,3) else 1
    before,_=m.search(case,scans,CLOCK,ref,early,1,(1,),state,False,True)
    after,_=m.search(case,scans,CLOCK,ref,early,1,(1,),state,True,True)
    assert not after and before[3].missing==1


def test_overlap_and_local():
    rows={1:{3:m.Score(-20,0,()),4:m.Score(-30,0,())},3:{6:m.Score(-10,0,())},
          4:{5:m.Score(-15,0,())},7:{}}
    assert m.window(rows,None)==(35,((1,3),(4,5)))
    assert m.window(rows,None,True)==(30,((1,4),))
    assert m.window(rows,1).saved==15
    assert m.window(rows,0).saved==0
    with pytest.raises(ValueError):
        m.full({},rows,((1,3),(3,6)))


@pytest.mark.parametrize("seed",range(20))
def test_weighted_schedule_by_exhaustion(seed):
    rng=Random(seed)
    starts=list(range(1,6))
    menu={k:{e:m.Score(-rng.randint(1,400),0,()) for e in (k+1,k+2) if rng.randrange(3)} for k in starts}
    for h in (0,1,2,None):
        options=[(k,e) for k,es in menu.items() for e in es if h is None or e-k<=h]
        best=max(sum(-menu[k][e].lost for k,e in pick) for size in range(len(options)+1)
                 for pick in combinations(options,size)
                 if all(a[1]<b[0] for a,b in zip(pick,pick[1:])))
        assert m.window(menu,h).saved==best


@pytest.mark.parametrize("seed",range(40))
def test_early_closure_against_ticket_assignments(seed):
    rng=Random(seed)
    widths=[rng.randint(1,12) for _ in range(5)]
    case=single_boxes([(60,w,10,1000) for w in widths],quota=3)
    scans=tuple(sorted([3600,rng.choice([3600,13500]),13500,rng.choice([13500,27000]),27001]))
    first=(1,2) if scans[1]==3600 else (1,)
    base={2:(1,2),3:(3,4),4:(5,)}
    ref=twins.sequence(case,scans,(2,2,3,3,4))
    assert ref
    def status(g):
        return -1 if sum(widths[i-1] for i in g)>25 else 1
    for fixed in [False,True]:
        results,_=m.search(case,scans,CLOCK,ref,base,1,first,status,True,fixed)
        best={}
        for slots in product((1,2),(1,2),range(2,4),range(2,4),range(2,5)):
            if slots[0]!=1 or len(set(slots))!=3 or (fixed and tuple(i+1 for i,k in enumerate(slots) if k==1)!=first):
                continue
            ex=twins.sequence(case,scans,slots)
            if not ex or any(t>cap for t,cap in zip(ex,ref)):
                continue
            for r in (2,3,4):
                done={i+1 for i,k in enumerate(slots) if k<=r}
                if len({k for k in slots if k<=r})==r-1 and done=={i for k,g in base.items() if k<=r for i in g}:
                    best[r]=max(best.get(r,0),sum(ref[i-1]-ex[i-1] for i in done))
                    break
        assert {k:-v.lost for k,v in results.items()}==best
