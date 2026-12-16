"""Unit and boundary checks for fixed rights and matched cash."""
from collections import Counter
from itertools import product
import pytest
from experiments.linyi_modes.verify_contract import rights, TARGET, floor, extra, budgets

def call(i,p,cut):
    return dict(cut=cut,bus=i,pool=p,ids=[i],net=100)

def test_unserved_does_not_use_a_day_right():
    ps={0:dict(key="L04-P01/FOOD/N",quota=0)}
    seq=[call(i,0,t) for i,t in enumerate([1,1,3,4,86400])]
    r=rights(ps,seq,"STOP","CLASS_SIZE")
    assert (r["denied"],r["tickets"],r["net"],r["dates"],r["stops"])==(2,2,200,1,1)

@pytest.mark.parametrize("geo,group,n",[
    ("STOP","CLASS_SIZE",2),("STOP","CLASS",2),("STOP","SIZE",1),("STOP","OPEN",1),
    ("LINE","CLASS_SIZE",2),("LINE","CLASS",1),("LINE","SIZE",1),("LINE","OPEN",0),
    ("NET","CLASS_SIZE",1),("NET","CLASS",0),("NET","SIZE",0),("NET","OPEN",0)])
def test_scope(geo,group,n):
    ps={i:dict(key=k,quota=0) for i,k in enumerate(("L04-P01/FOOD/N","L04-P02/FOOD/L",
                                       "L04-P01/ENERGY/N","L03-P01/FOOD/N"))}
    assert rights(ps,[call(i,0,1) for i in range(3)],geo,group)["denied"]==n

def test_floor_integer_exhaustive_small_cases():
    for vec in product((0,1,3,7,11),repeat=3):
        for amount in range(-1,36):
            expected=next((k for k in range(12) if amount>sum(max(0,v-k) for v in vec)),None)
            a=floor(Counter(vec),amount)
            assert a["floor"]==expected
            if expected is not None:
                assert a["balance"]==amount-extra(Counter(vec),expected)
                if expected:
                    assert a["previous"]<=0

def test_no_positive_surplus():
    assert floor({TARGET:4},0)["floor"] is None
    assert floor({TARGET:4},1)["floor"]==TARGET
    assert floor({0:1},1)["floor"]==0
    assert floor({TARGET:4},4*TARGET)["floor"]==1
    assert floor({TARGET:4},4*TARGET+1)["floor"]==0
    with pytest.raises(ValueError):
        floor({-1:3},1)

def test_transfer_does_not_count_twice():
    a=dict(netProtected=1,beforeTransfer=11,fullRoster=12,salary=11)
    b=dict(inc=-5,extra=10,purchase=5,topup=5)
    ledger=budgets(dict(account=a,total=dict(net=60)),[b],0,1)["cases"]
    assert ledger["salary_0"]["floor"]==TARGET
    assert ledger["fullRoster_0"]["floor"] is None
    assert ledger["salary_1"]["floor"] is None
    assert ledger["salary_0"]["perDeniedFen"] is None
    with pytest.raises(ValueError):
        budgets(dict(account=a,total=dict(net=60)),[dict(b,topup=4)],0,1)
