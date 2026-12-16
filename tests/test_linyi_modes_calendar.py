from experiments.linyi_modes.mirror import mirror
from experiments.linyi_modes.inputs import quotas,calendars
from experiments.linyi_modes.grounds import classify
from experiments.linyi_modes.layout import block,place

def case(rows,service="day",cap=None,offers=None):
    data=dict(caps=[cap or [1000,10**10,5,20,0]],layers=dict(DEV=rows),delay=40,dock=10,end=max(a[1] for a in rows)+1,
              calendars={service:offers if offers is not None else [[50,0],[150,0]]})
    return mirror(data,dict(arm="DEV",calendar=service))

def row(release,deadline,g=400,work=6,rgroup=-2):
    return [release,deadline,0,g,10**8,work,rgroup,800,2*10**8,100,work]

def test_equality_and_no_bypass():
    data,clock=case([row(50,90,800),row(50,190,600),row(50,190,150),row(51,189,100)])
    assert data["events"]==[[1,0,60,66,90],[1,1,160,166,190],[1,1,166,172,190],[6,-1,-1,-1,-1]]
    assert data["blocks"]==[1,-1] and data["used"]==2
    assert clock==[50,51,60,66,90,91,150,160,166,172,190,191]

def test_work_and_caps():
    e,_=case([row(2,240,1001),row(4,200,400,20),row(5,220,400,1),row(8,6),row(2,170,100,21)])
    assert [a[0] for a in e["events"]]==[5,1,1,7,5]
    assert e["blocks"]==[2,-1] and e["served"]==2

def test_observed_preload_and_no_match():
    e,_=case([row(1,240),row(2,240,rgroup=-1),row(3,240,rgroup=0)],"observed",[1000,10**10,5,20,99])
    assert [a[0] for a in e["events"]]==[3,4,5]

def test_no_tender_has_no_income_opportunity():
    out,_=case([row(50,90)],"none",offers=[])
    assert out==dict(events=[[2,-1,-1,-1,-1]],used=0,served=0,unserved=1,blocks=[],last=91)

def test_simultaneous_buses_and_exact_seconds():
    out,_=case([row(2,200,600),row(1,200,500),row(5,200,400)],offers=[[50,0],[50,0]])
    assert [a[1] for a in out["events"]]==[1,0,1] and out["blocks"]==[0,-1]

def test_quotas_are_integers_and_calendar_is_fixed():
    n=quotas([(100,40,1,15)]*3,[500,80,3,20,0])
    assert n==3
    table=calendars([dict(anchor=None,quota=n)],64800)
    assert table["day"]==[[14400,0]]
    assert table["paired"]==[[14400,0]]*3+[[57600,0]]*3
    assert len(table["reserve"])==8

def test_historical_length_is_text():
    a=dict(length_mm="13000",kg=1000,m3=12,fee_fen=100,margin_fen=0,stop="p",运费=100)
    truck=dict(mm=[13000,2450,3000],door_mm=[2400,2900],payload_g=2000000,limit_mm3=20000000000)
    assert classify(a,{13000:truck})==[]
    a["kg"]=2001
    assert classify(a,{13000:truck})==["mass"]
    a["length_mm"]="unknown"
    assert classify(a,{13000:truck})==["missing_length"]
    pre=block(truck,dict(grams=1000000,mm3=12000000000))
    assert place(truck,pre,[])["ok"]
