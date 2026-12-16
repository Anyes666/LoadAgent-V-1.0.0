"""No enterprise data is used here."""
import pytest
from experiments.linyi_warehouse.bounds import analyze, channel, shortfall, partition


@pytest.mark.parametrize("due,answer",[
    ([],0),([-5,0,9],3),([10,10],0),([10,10,19],1),([10]*5+[40],3),([1,10,11,19,20,21],2)
])
def test_prefix(due,answer):
    assert shortfall(due,10,2)["minLateTrucks"]==answer


@pytest.mark.parametrize("wave,offers",[(0,2),(2,-1),(True,1),(2,1.5)])
def test_invalid_offer(wave,offers):
    with pytest.raises(ValueError):
        shortfall([10],wave,offers)


@pytest.mark.parametrize("deadline,phase",[(29,"atWave"),(30,"laterOffer"),(39,"laterOffer"),
                                             (40,"afterCall"),(44,"afterCall"),(45,"timely")])
def test_partition(deadline,phase):
    assert partition(deadline,20,30,10,45)==phase


def fixture():
    cfg=dict(responseS=3,approachS=11,checkS=2,backS=1,prepareS=2,secureS=3,exitS=2,
             waveS=10,deadlineS=60,offers=2,palletLoadS=[7,5])
    trip=dict(id="T",carrier="PALLET",units=["A.1","B.1"],orders=["A","B"],call=20,close=20,exit=0)
    units={key:dict(carrier="PALLET",times=dict(POSITION=1,PRESENT=4,LOAD=7)) for key in trip["units"]}
    t=trip["call"]
    ops=[]
    for step,sec in channel(cfg,trip,units):
        ops.append(["T",step,t,t,t+sec,[]])
        t+=sec
    trip["exit"]=t
    row=dict(trips=[trip],orders=[dict(id="A",scan=1),dict(id="B",scan=6)],ops=list(reversed(ops)))
    return cfg,row,units,dict(trips=1,late=1,timely=1)


def test_two_tickets_different_deadlines():
    a,b=analyze(*fixture())
    assert a["ordersByPhase"]=={"atWave":1,"timely":1}
    assert a["vehiclesWithLate"]==1
    assert b["T"]["lastWaveS"]==10
    assert b["T"]["minimumS"]==46


@pytest.mark.parametrize("field",["overlap","duration","wave","count","exit"])
def test_invalid_account(field):
    args=fixture()
    row=args[1]
    if field=="overlap":
        row["ops"][1][3]-=1
        row["ops"][1][4]-=1
    elif field=="duration":
        row["ops"][0][3]+=1
    elif field=="wave":
        row["trips"][0]["close"]=17
    elif field=="count":
        args[3]["late"]=2
    else:
        row["trips"][0]["exit"]+=1
    with pytest.raises(ValueError):
        analyze(*args)
