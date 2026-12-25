"""Compare the queue envelope to a slot-by-slot bit-mask DP on artificial strip loads."""
from itertools import combinations
from random import Random

import pytest

from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_transfer_audit.bounds import exact_queue_bounds, legal_groups, metrics, verify_path

CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)


@pytest.mark.parametrize("n",range(1,11))
def test_queue_transitions(n):
    for i in range(1,n+1):
        for j in range(i+1,n+2):
            rest = (i,*range(j,n+1))
            legal = {group for size in range(1,len(rest)+1) for group in combinations(rest,size)
                     if i in group and set(group) <= set(rest[:size+1])}
            data = [pair for row in legal_groups(n,i,j) for pair in row]
            assert len(data) == len(legal) and {g for g,_ in data} == legal
            for group,(p,q) in data:
                left = tuple(k for k in rest if k not in group)
                assert left == ((p, *range(q,n+1)) if p<=n else ())


def _enumerate(case,scans,c,legal):
    # No state compression by head or next suffix. Each lane is a single
    # full-length strip, so exact packing reduces to the sum of widths.
    n=len(scans)
    all_set = (1<<n)-1
    costs={all_set:0}
    for tick in range(0,86400+c["due"],c["step"]):
        new = costs.copy()
        for state,used in costs.items():
            if used>=case.count:
                continue
            ready = [i for i in range(n) if state&(1<<i) and scans[i]+c["ready"] <= tick]
            for size in range(1,len(ready)+1):
                for take in combinations(ready[:size+1],size):
                    if ready[0] not in take:
                        continue
                    g=tuple(i+1 for i in take)
                    if not legal(g):
                        continue
                    end = tick+c["response"]+c["gate"]+c["work"]+c["each"]*size
                    if any(end>scans[i]+c["due"] for i in take):
                        continue
                    nxt = state ^ sum(1<<i for i in take)
                    new[nxt]=min(used+1,new.get(nxt,n+1))
        costs = new
    return costs.get(0)


@pytest.mark.parametrize("seed",range(48))
def test_random_strip_bounds(seed):
    r=Random(seed)
    n=1+seed%6
    widths=[r.randint(3,22) for _ in range(n)]
    case=single_boxes([(60,w,30,1000) for w in widths],r.randint(1,n))
    scans=tuple(sorted(r.randrange(0,60000) for _ in range(n)))
    c=dict(CLOCK,due=r.choice([12500,17200,36000,172800]))
    legal=lambda g:sum(widths[i-1] for i in g) <= 25
    known={g:"PLACED" for m in range(1,n+1) for g in combinations(range(1,n+1),m)
           if legal(g) and r.choice([True,True,False])}
    a=exact_queue_bounds(case,scans,1,c,known)
    assert a["lower"] == _enumerate(case,scans,c,legal)
    assert a["upper"] == _enumerate(case,scans,c,lambda g:g in known)


def test_unknown_never_closes_gap():
    case=single_boxes([(60,12,30,100)]*2,1)
    z=exact_queue_bounds(case,[0,0],1,CLOCK,{(1,2):"UNRESOLVED"})
    assert (z["lower"],z["upper"]) == (1,None)
    x=exact_queue_bounds(case,[0,0],1,CLOCK,{(1,2):"PLACED"})
    assert x["upper"]==1
    cert={(1,2):[[1,1,1,0,0,0,60,12,30],[2,1,1,0,12,0,60,12,30]]}
    verify_path(case,[0,0],1,CLOCK,x["certified_path"],cert)
    cert[(1,2)][1][4]=11
    with pytest.raises(ValueError):
        verify_path(case,[0,0],1,CLOCK,x["certified_path"],cert)


def test_orientation_midline_and_stacking():
    case=single_boxes([(12,40,15,100,10**7)]*4)
    measure,limits=metrics(case)
    assert measure([1,2,3,4])[2:] == (960,24,0)
    assert limits[2:] == (1500,25,60)
    case=single_boxes([(36,13,30,100)]*2,1)
    assert exact_queue_bounds(case,[0,0],1,CLOCK,{})["conflict"]=="WINDOW_OR_QUOTA"
    with pytest.raises(ValueError):
        exact_queue_bounds(case,[0,0],1,dict(CLOCK,step=1600),{})
