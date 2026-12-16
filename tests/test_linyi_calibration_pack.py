from copy import deepcopy
import pytest
from experiments.linyi_calibration import pack

TRUCK={"mm":[17500,2450,3000],"door_mm":[2400,2900],"limit_mm3":128625000000,"payload_g":40000000}

def source(n=1,g=25000,v=120000000):
    return dict(id="A",lane="L01",stop="L01-P01",pieces=n,weightG=g,declaredMm3=v,
                netFreightFen=30000,freightFen=35000,intakeN=1,checkUnsent=False,
                kind="NEW",reason=None,send=True)

def inspect(b,top=120000,family="COMPACT",hold=False):
    risk=dict(hold=hold,family=family,evidence=[],reason="TEST")
    x=pack.construct(b,risk,TRUCK,top)
    pack.verify(x)
    return x

@pytest.mark.parametrize("g,v,n,k",[
    (25000,120000000,1,"LOOSE"),(25001,120000000,1,"BUNDLE"),
    (50000,120000001,1,"BUNDLE"),(60000,300000000,1,"BUNDLE"),
    (60001,300000000,1,"SKID"),(900000,300000000,1,"SKID"),
    (900001,300000000,1,"FRAME"),(2100000,2964000000,1,"FRAME"),
    (2100001,2964000000,1,"LIMIT"),(2100000,2964000001,1,"LIMIT"),
    (100000,180000000,9,"BUNDLE")])
def test_envelope(g,v,n,k):
    result=inspect(source(n,g,v))
    assert result["kind"]==k
    if k!="LIMIT":
        assert result["packed"][0]>=v and result["packed"][1]>g

def test_stack_and_apportionment():
    b=source(11,250069,680000051)
    off=inspect(b,0)
    on=inspect(b)
    assert len(off["units"])==11 and len(on["units"])==4
    assert sum(z[1] for u in on["units"] for z in pack.pieces(on,u))==250069
    assert sum(z[2] for u in on["units"] for z in pack.pieces(on,u))==680000051

@pytest.mark.parametrize("kind",["SKID","LOOSE","FRAME","BUNDLE"])
def test_guard(kind):
    v={"SKID":source(4,356004,425358970),"LOOSE":source(3,60002,130450232),
       "FRAME":source(1,2000000,1723250000),"BUNDLE":source(5,225301,540000000)}[kind]
    row=inspect(v)
    assert row["kind"]==kind
    for field in ["netG","tareG","grossG","declaredMm3","last","first"]:
        bad=deepcopy(row)
        bad["units"][0][field]+=1
        with pytest.raises(ValueError):
            pack.verify(bad)

def test_no_shape_invention():
    for kind in pack.SPECIAL:
        assert not inspect(source(),family=kind)["units"]
    x=inspect(source(),family="ENERGY",hold=True)
    assert x["channel"]=="ISO" and not x["solo"]
    y=inspect(source(),family="GENERIC")
    assert y["requiresDeclaration"] and not y["realClearance"]

def test_density_and_weight_cut():
    x=inspect(source(2,1000000,3200000000))
    assert x["solo"] and x["bulk"]
    assert not inspect(source(2,1000000,3200000001))["bulk"]
    assert not inspect(source(2,999999,1000000000))["bulk"]

def test_top_contact_and_damage():
    row=inspect(source(3,60000,110000000))
    assert row["units"][0]["pieces"]==3
    row["recipe"]["maxTopG"]=39999
    with pytest.raises(ValueError,match="top load"):
        pack.verify(row)

def test_over_capacity_retained():
    row=inspect(source(50,100_000_000,50_000_000_000))
    assert row["units"] and not row["solo"] and row["channel"]=="EXPERT"
