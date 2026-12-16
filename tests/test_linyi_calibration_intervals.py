import pytest
from experiments.linyi_calibration import intervals as ix, supply

FLEET=((2,3,100),(10,15,420))
DIMS=supply.catalog(FLEET,0)
B=ix.BIN

def bounds(rows):
    cert=ix.witness(rows,DIMS)
    n,k=ix.confirm(rows,cert,FLEET)
    return n,k,ix.cost(rows,n,DIMS)

def test_distant_delivery_windows_cannot_share_a_trip():
    assert bounds([(0,B-1,2,3),(B,2*B,2,3)])==(2,2,200)
    assert bounds([(0,B,2,3),(B,2*B,2,3)])[0]==1

def test_optimistic_disjoint_vehicle_count_covers_mass_volume_and_time():
    rows=[(0,0,1,15),(0,0,1,2),(2*B,2*B,10,1),(2*B,2*B,5,3)]
    assert bounds(rows)[:2]==(4,4)
    together=[(0,B,x,y) for _,_,x,y in rows]
    assert bounds(together)[:2]==(2,4)
    assert bounds(rows)[2]>=bounds(together)[2]

@pytest.mark.parametrize("bad",[
  [[0,1,1,1,1],[1,B,1,1,1]],[[0,B,1,1,2]],[[0,B,3,3,1]],[]])
def test_reject_overlap_invented_count_weight_missing(bad):
    with pytest.raises((ValueError,RuntimeError,AssertionError)):
        ix.confirm([(1,1,1,1)],bad,FLEET)

def test_floor_never_exceeds_known_vehicle_example():
    known=[(0,2,3,100),(B,10,15,420),(2*B,10,15,420),(8*B,2,3,100)]
    for left in (0,B,2*B):
        for right in (0,B,5*B):
            rows=[(max(0,t-left),t+right,m,v) for t,m,v,_ in known]
            count,_,floor=bounds(rows)
            assert count<=len(known) and floor<=sum(x[-1] for x in known)
