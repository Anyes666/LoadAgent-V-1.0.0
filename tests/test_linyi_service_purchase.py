import pytest
from fractions import Fraction
from experiments.linyi_service.purchase import solve,basis,audit

TRUCK=dict(mm=[17500,2450,3000],door_mm=[2400,2900],payload_g=40000000,limit_mm3=128625000000)
UNITS={'u':dict(mm=[1200,1000,600])}
TRIP=dict(id='t',orders=['o'],units=['u'],areaMm2=1200000,grossG=300000,depthMm=1200,
          outerMm3=720000000,declaredMm3=540000000,timeA=False,timeS=True,projection=dict(centered=True),
          account=dict(A=dict(netFreightFen=20000,freightFen=22000),B=None,staffS=130))


def test_unseen_seller_not_revenue():
    a,details=audit(dict(units=UNITS,trips=[TRIP]),TRUCK,dict(mid=730000))
    result=a['netFreightFen']['mid'];r=details['t']['cases']['netFreightFen']['mid']
    assert result['bases']['declared']['positiveAfterScreen']==1
    assert result['bases']['floor']['positiveAfterScreen']==0
    assert result['bases']['binding']['positive']==0
    assert r['maximumBidFen']==19869 and r['outsideRequirementFen']==1030000-19869
    assert r['availableSpace'] is r['sellerProfit'] is None
    for c in r['bases'].values():
        assert c['chargeFen']+c['remainingRevenueFen']==1030000
        assert c['buyerFen']+c['chargeFen']==19870


def test_rounding_and_broke():
    q=solve(TRIP,dict(a=Fraction(1,3)),'netFreightFen',1)
    assert q['bases']['a']['chargeFen']==100001
    w=dict(TRIP,account=dict(TRIP['account'],staffS=20000))
    r=solve(w,basis(w,UNITS,TRUCK),'netFreightFen',0)
    assert r['maximumBidFen'] is r['outsideRequirementFen'] is None
    assert not any(x['buyerPositive'] for x in r['bases'].values())


def test_envelope_bound():
    with pytest.raises(ValueError):
        basis(dict(TRIP,areaMm2=1),UNITS,TRUCK)
