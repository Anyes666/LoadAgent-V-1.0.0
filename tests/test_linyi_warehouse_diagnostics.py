import pytest
from experiments.linyi_warehouse.diagnostics import wait_states, pairing


def case():
    # [0,3) inventory only, [3,6) both, [6,9) space only; instantaneous release at 9.
    return ({"test":{"units":[{"carrier":"P"}]*2}},
            [{"id":"test","decision":0,"reserved":9},{"id":"other","reserved":None}],
            [[0,"P",1,1,"SUPPLY"],[6,"P",1,2,"SUPPLY"],[9,"P",-2,0,"test"]],
            [["b","STAGE.1",3,9],["test.1","STAGE.1",9,10],["test.2","STAGE.2",9,11]],2)


def test_state_partition_and_closed_boundary():
    ledger,roll=wait_states(*case())
    assert ledger=={"test":{"stockOnlyS":3,"bothS":3,"stageOnlyS":3}}
    assert roll=={"fullStageSeconds":1,"stageSeconds":9}


def test_cannot_invent_an_obstruction():
    t,b,flows,seats,c=case()
    with pytest.raises(ValueError,match="headroom"):
        wait_states(t,b,flows,seats,3)


def test_slot_reservation_cannot_begin_early():
    t,b,flows,seats,c=case()
    b[0]["decision"]=10
    with pytest.raises(ValueError,match="before decision"):
        wait_states(t,b,flows,seats,c)


def test_cannot_overbook_slots():
    t,b,flows,seats,c=case()
    with pytest.raises(ValueError,match="stage occupancy"):
        wait_states(t,b,flows,seats,1)


def test_inconsistent_stock_is_not_an_available_carrier():
    t,b,flows,seats,c=case()
    flows[0][3]=5
    with pytest.raises(ValueError,match="stock arithmetic"):
        wait_states(t,b,flows,seats,c)


def test_zero_wait_is_not_a_lost_order():
    t,b,flows,seats,c=case()
    b[0]["decision"]=9
    assert wait_states(t,b,flows,seats,c)[0]["test"]==dict(stockOnlyS=0,bothS=0,stageOnlyS=0)


def test_countervailing_timeliness_switches_do_not_cancel():
    d={k:{"orders":{str(i):dict(dwellS=v,overdueS=max(v-5,0) if v else None)
        for i,v in enumerate(items)}} for k,items in {
          "BASE":[4,7,None],"C202":[4,6,None],"C303":[7,4,None],
          "ONE":[6,4,None],"BOX":[4,None,None],"LEGACY":[2,None,None]}.items()}
    result=pairing(d,["0","1","2"])
    assert result["threeClocks"]["switched"]==2
    assert result["BASE_ONE"]["toLate"]==result["BASE_ONE"]["toTimely"]==1
    d["C303"]["orders"]["0"]["dwellS"]=None
    with pytest.raises(ValueError,match="coverage"):
        pairing(d,["0","1","2"])
