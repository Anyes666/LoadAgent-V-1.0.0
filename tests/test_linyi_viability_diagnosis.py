import pytest
from experiments.linyi_viability import diagnosis as d


def test_strict_improvement_at_one_fen():
    for amount,n in [(100,5),(1,1),(5,3),(1609,7)]:
        price=d.positive_limit(amount,n)
        assert amount-price*n>0>=amount-(price+1)*n
    assert d.positive_limit(0,5) is None
    assert d.positive_limit(5,0) is None


def test_zero_clock_and_two_hour_screen():
    sample=dict(day=1,call=144000,baseScanProxy=86400,baseTickets=38,A=370000,B=320000,
                ownB=315200,onTime=True,fee=823048,baseNet=1200000,exit=146260,arrival=145800)
    ans=d.trigger(sample,57600)
    assert ans["ifTwoHours"]==300000 and ans["maxPriorWaitS"]==7200
    assert not ans["passMidnight"] and ans["extraMidnight"]==121600
    assert d.trigger(dict(sample,ownB=315199),57600)["maxPriorWaitS"]==7182
    with pytest.raises((ValueError,AssertionError,RuntimeError)):
        d.trigger(sample,100800)


def test_period_keeps_last_cleanup():
    rows=[dict(day=0,late=False,trip=-1,**dict.fromkeys(d.POSTED,8))]
    visits=[dict(day=0,**dict.fromkeys(d.TRUCK,100))]
    p=d.period(rows,[dict(cut=7*86400,topup=50)],visits,7)
    q=d.period(rows,[dict(cut=1,topup=0)],visits,7)
    assert d.compare(p,q,dict(components={"salary":0},gain=50))[0]["signed"]==50


def test_single_departure_vs_no_declaration(monkeypatch):
    monkeypatch.setattr(d,"room",lambda *args:dict(minFillBps=100,headroomMm=500,usableTail=500,
        addOnSpan=0,payloadLeftG=5000,stress={q:dict(fitsNecessary=True) for q in ("95","98")}))
    v=dict(day=0,call=57600,baseScanProxy=0,baseTickets=38,A=370000,B=320000,ownB=315200,
           onTime=True,fee=823048,baseNet=1200000,exit=59860,arrival=59400,load=0,ids=[],cause="BASE_ONLY")
    assert d.pathways([v],[],{},57600,True)[0]["cause"]=="BASE_ONLY"
    with pytest.raises(ValueError):
        d.pathways([v],[],{},57600)
    assert d.pathways([dict(v,cause="NO_READY")],[],{},57600)[0]["cause"]=="NO_DECLARATION"
