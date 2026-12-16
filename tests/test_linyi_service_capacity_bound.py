from experiments.linyi_service.capacity_bound import prefixes,minimum_rejections
import pytest


def test_prefixes():
    g=prefixes([(24,3),(24,3),(24,3),(24,1),(48,1)],2,8)
    # By t=24 only 3*2 credits. The fourth lot at exactly 24 is too late.
    assert g['rows'][0]==dict(close=24,closingBills=4,demand=10,lots=3,supplyCeiling=6,shortfall=4,missAtLeast=2)
    assert g['rows'][1]['shortfall']==0 and g['maxNecessaryMiss']==2


def test_nonintegral_or_zero():
    g=prefixes([(0,1),(13,3),(17,1)],2,8)
    assert [r['lots'] for r in g['rows']]==[0,2,3]
    assert g['maxNecessaryMiss']==1


@pytest.mark.parametrize('q,n,result',[([10,1,1],10,1),([10,1,1],0,3),([9,10,1,1],1,3),([9,10,1],50,0)])
def test_is_only_bound(q,n,result):
    assert minimum_rejections(q,n)==result
