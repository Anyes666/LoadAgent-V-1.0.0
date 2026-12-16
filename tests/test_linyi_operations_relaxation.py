"""Synthetic examples for the post-run, non-optimizing floor-space certificate."""
from copy import deepcopy
import pytest
from experiments.linyi_operations.relaxation import capacity_bound,ceildiv

TRUCK={'L':{'mm':[5,4,6]}}
P={'kind':'AUTO','units':[{'id':'a','carrier':'PALLET','mm':[4,4,1]}]}
B={'kind':'FORM','units':[{'id':'b','carrier':'BAG','mm':[5,4,2]}]}


def test_floor_keeps_separate_weak_relaxations():
    r=capacity_bound([P,B,{'kind':'HOLD','units':[]}],TRUCK)
    assert r['allMm2']==36 and r['rowMm']==9
    assert r['vehicles']['L']==dict(floorMm2=20,oneLayer=2,palletPairsFree=2,
                                   unlimitedPairs=1,singleRowFree=2,doubleRowFree=1)
    assert r['noUnitLimit'] and not r['dispatch']


def test_rotation_changes_fixed_row_only():
    q=deepcopy(B)
    q['units'][0]['mm']=[4,5,2]
    choices={'S':{'mm':[4,5,4]}}
    a,b=[capacity_bound([v],choices)['vehicles']['S'] for v in (B,q)]
    assert a['oneLayer']==b['oneLayer']==1 and a['singleRowFree']==2 and b['singleRowFree']==1


def test_odd_half_area_rounded_once():
    p=deepcopy(P)
    p['units'][0]['mm']=[1,1,1]
    assert capacity_bound([p,B],TRUCK)['vehicles']['L']['palletPairsFree']==2
    assert [ceildiv(n,100) for n in (0,1,99,100,101)]==[0,1,1,1,2]


@pytest.mark.parametrize('rows',[[P,P],[dict(P,kind='HOLD')],[dict(P,kind='FORM')],[dict(B,units=[])],
                    [dict(B,units=[dict(B['units'][0],mm=[4,0,1])])],[]])
def test_rejects_corruption(rows):
    with pytest.raises((ValueError,RuntimeError,AssertionError)):
        capacity_bound(rows,TRUCK)

def test_money_only_in_post_run_ledger():
    from experiments.linyi_operations.relaxation import summary_bound
    data={'variants':{'return':[dict(P,id='order')]},'vehicles':TRUCK,'design':{}}
    fees={'freightFen':300000,'netFreightFen':299999}
    ledger={'orders':[dict(fees,exit=1,id='order')]}
    summary={'shipped':1,'units':1,'measures':{'lengthMm':4},'commercial':{'targetFen':300000,'attached':fees}}
    assert summary_bound(data,ledger,summary)['incomeCeilings']=={'freightFen':1,'netFreightFen':0}
    ledger['orders'][0]['id']='different'
    with pytest.raises((ValueError,RuntimeError,AssertionError)):
        summary_bound(data,ledger,summary)
