import random
from itertools import combinations

import pytest

from experiments.linyi_frontier import crosscheck
from experiments.linyi_frontier.frontier import Graph, Scenario, inspect, caps
from experiments.linyi_frontier.library import Library
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_rolling_v1.examples import single_boxes

C=dict(response=1800,gate=45,work=415,each=30,ready=1800,step=14400,due=172800)


def fit(g):
    return len(g)<=2


def lowest(case,scans,deadline,necessary,classify):
    graph=Graph(case,C,necessary)
    w=Scenario(graph,scans,1,C,deadline)
    flags=[classify(g) for g in graph.list]
    lower=w.solve(flags)
    upper=w.solve(flags,"certified")
    for item in (lower,upper):
        if item:
            inspect(case,scans,1,C,deadline,item)
    return tuple(p.cost if p else None for p in (lower,upper))


def test_first_three_wait():
    c=single_boxes([(60,12,30,10)]*3)
    graph=Graph(c,C,fit)
    sc=Scenario(graph,(0,0,0),1,C,[172800]*3)
    r=sc.solve([1]*len(graph.list))
    assert r.cost==(2,2*(14400+2320)+28800+2290)
    assert len(r.loads[0][1])==2 and r.loads[1][0]==2


def test_missing_is_not_no():
    c=single_boxes([(60,10,30,10)]*2)
    graph=Graph(c,C,fit)
    sc=Scenario(graph,(0,0),1,C,[172800]*2)
    for v in (0,-2):
        flags=[1 if len(g)==1 else v for g in graph.list]
        assert sc.solve(flags).cost[0]==1
        assert sc.solve(flags,"certified").cost[0]==2
        assert sc.solve(flags,"bypass").cost[0]==(1 if v==0 else 2)


def test_nested_limits():
    c=caps(C,(0,19000,20000),(18820,33350,61900))
    assert c["slot"][0]==28799 and c["one"][0]==33220
    assert c["exact"][2]==c["one"][2]==c["slot"][2]
    assert c["due"][0]==172800


def test_empty_and_quota():
    c=single_boxes([],quota=0)
    assert lowest(c,(),(),fit,lambda _:1)==((0,0),(0,0))
    c=single_boxes([(60,12,30,10)]*3,quota=1)
    assert lowest(c,(0,)*3,(120000,)*3,fit,lambda _:1)==(None,None)
    with pytest.raises(ValueError):
        Graph(c,dict(C,each=5000),fit)


def test_different_allowed_counts_have_no_index_gap():
    c=single_boxes([(60,i,30,1000) for i in (5,20,7,5,13)])
    lib=Library(c)
    graph=Graph(c,C,lib.necessary)
    path=Scenario(graph,(0,)*5,1,C,[172800]*5)
    ans=path.solve([1]*len(graph.list))
    assert ans.cost[0]==2 and [g for _,g in ans.loads]==[(1,2),(3,4,5)]
    inspect(c,(0,)*5,1,C,[172800]*5,ans)


@pytest.mark.parametrize("seed",list(range(75)))
def test_against_forward_queue(seed):
    rng=random.Random(1000+seed)
    n=rng.randrange(1,10)
    dims=[rng.randint(1,21) for i in range(n)]
    c=single_boxes([(60,i,30,10) for i in dims],quota=rng.randint(1,n))
    scans=sorted(rng.randint(0,86399) for i in dims)
    deadlines=[s+rng.randint(10000,172800) for s in scans]
    def needed(g):
        return sum(dims[i-1] for i in g)<=25
    def state(g):
        if not needed(g):
            return -1
        return int((sum(g)+seed)%3>0)
    assert lowest(c,scans,deadlines,needed,state)==crosscheck.solve(c,scans,1,C,deadlines,state)


def test_certificates_remap_orders_by_shape_and_renumber_boxes():
    c=single_boxes([(60,12,30,10),(60,12,30,10),(12,60,30,20)])
    lib=Library(c)
    lib.add([1,2],dict(verdict="PLACED",reason="PLACED",layout=[
        [1,1,1,0,0,0,60,12,30],[2,1,1,0,12,0,60,12,30]]),"direct")
    assert lib.classify((2,3))==1 and lib.classify((3,))==1
    assert lib.proof((3,))["layout"][0][:3]==[3,2,1]
    assert lib.classify((1,2,3))==-1


def test_rebuild_different_layers_and_mass():
    truck=Vehicle(60,25,30,2000)
    k={1:Kind(60,25,12,200,0,10**8),2:Kind(60,25,12,200,0,0),3:Kind(60,25,12,3000,0,10**8)}
    d={1:{1:1},2:{1:1},3:{2:1},4:{2:1},5:{3:1}}
    r={i:(1,k[next(iter(row))].mass100,18000) for i,row in d.items()}
    lib=Library(Case(truck,10,k,d,r))
    lib.add((3,),dict(verdict="PLACED",reason="PLACED",layout=[[3,2,1,0,0,0,60,25,12]]),"A")
    assert lib.classify((1,2))==1 and len(lib.proof((1,2))["layout"])==2
    assert lib.classify((3,4))==-1 and lib.classify((5,))==-1


def test_geometry_state_changes_and_invalid_placements():
    c=single_boxes([(60,7,30,10)]*3)
    lib=Library(c)
    assert lib.classify((1,2))==0
    lib.add((1,2),dict(verdict="UNRESOLVED",reason="UNRESOLVED"),"X")
    assert lib.classify((1,2))==0
    lib.add((1,2,3),dict(verdict="PLACED",reason="PLACED",
        layout=[[i,1,1,0,7*(i-1),0,60,7,30] for i in range(1,4)]),"parent")
    assert lib.classify((1,2))==1
    with pytest.raises(ValueError):
        lib.add((1,),dict(verdict="PLACED",reason="PLACED",layout=[[1,1,1,7,0,0,60,7,30]]),"bad")


def test_superset_exclusion_and_attempted_contradiction():
    # Test index semantics with hand-injected negative and contradictory records.
    c=single_boxes([(60,5,30,10)]*3)
    lib=Library(c)
    lib.add((1,2),dict(verdict="INFEASIBLE",reason="NO_PACKING",method="CP_SAT"),"synthetic")
    assert lib.classify((1,))==0 and lib.classify((2,3))==-1 and lib.classify((1,2,3))==-1
    lib.add((1,2,3),dict(verdict="PLACED",reason="PLACED",layout=[
        [i,1,1,0,5*(i-1),0,60,5,30] for i in range(1,4)]),"contradiction")
    with pytest.raises(ValueError):
        lib.index()
