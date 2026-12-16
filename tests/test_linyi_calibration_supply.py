import itertools
import pytest
from experiments.linyi_calibration.supply import supports,catalog,minimum,evaluate,group

TRUCKS=((3,5,70),(7,8,100),(9,7,101),(12,19,134))

@pytest.mark.parametrize("goal",[0,20,100])
def test_lower_bound_under_every_small_fleet(goal):
    dims=catalog(TRUCKS,goal)
    for n in range(1,6):
        for subset in itertools.combinations_with_replacement(TRUCKS,n):
            cost=sum(y+goal for w,v,y in subset)
            maxg=sum(a for a,_,_ in subset)
            maxv=sum(b for _,b,_ in subset)
            for g,v in [(1,1),(maxg,1),(1,maxv),(maxg,maxv),(maxg-1,maxv-1)]:
                vehicles,lower=minimum(dims,g,v)
                assert lower<=cost
                assert vehicles<=n

def test_catalog_line_must_be_nonnegative_and_valid_with_duplicate_sizes():
    pts=[(5,230),(8,17),(5,14),(9,21)]
    for a,b,c in supports(pts):
        assert a>=0 and b>=0 and c>0
        assert all(a+b*x<=y*c for x,y in pts)

@pytest.mark.parametrize("value",[[],[(0,1)],[(2,-1)],[(True,10)]])
def test_reject_catalog(value):
    with pytest.raises((ValueError,AssertionError,RuntimeError)):
        supports(value)

def test_no_cross_income():
    records=[("X",1,"RISK",1,1,79),("X",1,"NORMAL",1,1,1),("X",2,"FALLBACK",1,1,70),("Y",2,"SPECIAL",1,1,90)]
    a=evaluate(group(records),records,TRUCKS,0,210)
    assert a["oversizeOrders"]==0
    s=a["tests"]
    assert [x["groups"] for x in s.values()]==[1,2,3,4]
    assert s["departure"]["buyerBalanceCeilingFen"]==1
    assert not s["departure"]["excluded"]
    assert s["segregated"]["outsideSalesAtInvoiceFen"]==40
    assert s["segregated"]["outsideSalesAtBudgetFen"]==70
    assert s["segregated"]["noCrossSubsidyGapFen"]==69

def test_unsplittable_cannot_use_two_different_maxima():
    rows=[("X",1,"NORMAL",9,8,900)]
    e=evaluate(group(rows),rows,TRUCKS[:-1],0,500)
    assert e["oversizeOrders"]==1
    assert e["tests"]["unrestricted"]["excluded"]
    assert not e["tests"]["unrestricted"]["monetaryExclusion"]
