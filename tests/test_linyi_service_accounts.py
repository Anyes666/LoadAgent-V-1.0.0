"""Structural invariants in addition to standalone settlement arithmetic tests."""
import pytest
from experiments.linyi_service.accounts import allocate,quote_test,count,uniform
from experiments.linyi_service import delays,ledger


def cell(side,f,fee=0,volume=3):
    return dict(id=side,side=side,declaredMm3=volume,weightG=1000,staffS=fee,netFreightFen=f,freightFen=f+1000)


def test_operator_is_not_revenue():
    a=allocate([cell('A',450000,12,7),cell('B',250000,5,3)],101)
    assert (a['A']['allocatedS'],a['B']['allocatedS'])==(70,31)
    d=quote_test(a,'netFreightFen','A',330000)
    e=quote_test(a,'netFreightFen','B',330000)
    assert d['feasible'] and (d['pMinFen'],d['pMaxFen'])==(180000,249963)
    assert e['feasible'] and (e['pMinFen'],e['pMaxFen'])==(380000,449917)
    assert e['combinedFen']==d['combinedFen']==700000-118-330000
    assert d['maxCFen']==399963 and e['maxCFen']==399917
    assert d['reportedVehiclePass'] is d['actualDirectPass'] is None


def test_solo_and_unfundable():
    a=allocate([cell('B',300000)],60)
    assert a['A'] is None
    c=quote_test(a,'netFreightFen','A',0)
    assert c['feasible'] and c['owner']=='B' and c['maxCFen']==0 and not c['shared']
    assert uniform([c])['feasible'] is None
    d=quote_test(a,'netFreightFen','B',1)
    assert not d['feasible'] and d['additionalFen']==1
    bad=allocate([cell('A',100,200),cell('B',50,51)],0)
    c=quote_test(bad,'netFreightFen','A',0)
    assert not c['feasible'] and c['maxCFen'] is None and c['additionalFen']==299902
    assert not uniform([c])['feasible']


def test_joint_is_whole_vehicle():
    a=allocate([cell('B',600000)],120)
    v=dict(id='1',orders=['x','y','z'],projection={'centered':True},timeS=True,timeA=False)
    q=quote_test(a,'netFreightFen','A',5000)
    r=count([v],{'1':q},1000,5000)
    assert r['jointBills']==3 and r['arriveJointBills']==0 and r['partialOperatingFen']==593880
    v['timeS']=False
    r=count([v],{'1':q},1000,5000)
    assert r['lateVehicle']==3 and r['jointBills']==0 and r['financeTrips']==1
    v['projection']['centered']=False
    r=count([v],{'1':q},1000,5000)
    assert r['projectedOut']==3 and not r['lateVehicle']


@pytest.mark.parametrize('rows',[[],[cell('A',1)]*2,[cell('?',100)],[cell('B',-1)],[cell('B',0,volume=0)]])
def test_bad_basis(rows):
    with pytest.raises(ValueError):
        allocate(rows,1)


def test_external_head_only():
    b=[dict(id=k,weightG=500,declaredMm3=10**9) for k in 'abc']
    raw=dict(orders=[dict(id='a',scan=1,inAt=1,inOut=9),
                     dict(id='b',scan=2,inAt=9,inOut=12),dict(id='c',scan=3,inAt=12,inOut=16)])
    out=delays.outside(raw,b,dict(ratio=[1,1],limits={'IN':[1,1,3]}))
    assert out['waitingS']==16 and out['nonemptyS']==10 and out['headBlockedS']=={'VOLUME':10}


def test_statistics():
    assert ledger.stats([])['median'] is None
    assert ledger.stats(range(1,21))['p95']==19
    assert ledger.stats([1,2,4,8])['median']==3
