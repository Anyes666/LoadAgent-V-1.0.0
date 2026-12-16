from fractions import Fraction as F
from collections import Counter
import pytest
from experiments.linyi_calibration.pairing import quantity,envelope

@pytest.mark.parametrize("inputs",[
    ([F(1),F(2),F(4)],[F(2),F(4)],1600,16,680),
    ([F(1),F(2)],[F(2),F(4)],3000,12,20),
    ([F(1),F(2),F(2)],[F(2),F(2),F(1)],1800,200,202),
    ([F(1,3),F(3,7),F(2)],[F(2),F(3,7)],210,10,11),
    ([],[F(1,63)],260,1,120),
    ([F(1)],[F(1,3)],80,14,80)])
def test_invoice_bound(inputs):
    a,b,rev,fa,fb=inputs
    witness=envelope(Counter(a),Counter(b),rev,fa,fb)
    for n in range(301):
        rate=F(n,2)
        pa,pb=[rev-k-sum((v*rate+F(1,2))//1 for v in seq) for k,seq in [(fa,a),(fb,b)]]
        if pb>0:
            assert pa-pb>=witness["lowerFen"]
            assert rate<=F(*witness["limitRateFen"])
            if witness["certified"]:
                assert pa>pb

def test_common_rounding_cancels():
    a=Counter([F(1,2)]*1000)
    x=envelope(a,a,1000,200,201)
    assert x["uncancelled"]==0 and x["certified"] and x["lowerFen"]==1

def test_exact_units():
    assert quantity([1_000_000_000,1,1],"billable")==F(5,16)
    assert quantity([1,1_000_000,1],"billable")==1
    assert quantity([1,1,1],"m3")==F(1,10**9)
    with pytest.raises(ValueError):
        envelope(Counter(),Counter(),10,5,5)
