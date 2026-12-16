"""Small truth tables for operating rights, accounting and matched counterfactuals."""
import copy
import pytest
from experiments.linyi_own import inputs, witness, terms, bridge, native

VEHICLE=dict(cost_fen=800000,turn_s=172800,response_s=1800,mm=[17500,2450,3000])
GUEST=dict(tickets=1,pieces=4,net=1210000,gross=1300000,fee=755000,margin=402000,grams=70000,mm3=900000000)
RULES=dict(dock=415,gate=45)


def test_anchors_cannot_get_new_sales_or_free_occupancy():
    original=copy.deepcopy(GUEST)
    quote=inputs.prequote(original,VEHICLE,RULES)
    baseline=witness.statement(VEHICLE,original,[],[],100800,0,1800)
    assert original==GUEST
    assert quote["residual"]==53000
    assert quote["A"]==baseline["A"]==410000
    assert quote["B"]==baseline["B"]==357000
    assert quote["netB"]==baseline["ownB"]==357000-126-75-1660-692
    assert baseline["free"]-baseline["exit"]==172800
    assert baseline["baseScanProxy"]==0
    assert baseline["baseLimitProxy"]==172800


def test_non_reconcilable_implicit_deduction_stops():
    with pytest.raises(ValueError):
        inputs.prequote(dict(GUEST,margin=600000),VEHICLE,RULES)


@pytest.mark.parametrize("delta,passed",[(-1,False),(0,True),(1,True)])
def test_amount_floor_in_fen(delta,passed):
    # Original deduction is constant, change the two correlated columns together.
    start=witness.statement(VEHICLE,GUEST,[],[],100800,0,0)
    change=300000-start["ownB"]+delta
    b=dict(GUEST,net=GUEST["net"]+change,margin=GUEST["margin"]+change)
    value=witness.statement(VEHICLE,b,[],[],100800,0,0)
    assert value["passes"] is passed and value["ownB"]==300000+delta and value["B"]>300000


@pytest.mark.parametrize("over,ok",[(0,True),(1,False)])
def test_exit_boundary_is_separate_from_gross(over,ok):
    order=dict(paidS=10,packing=100,preWait=0,ready=200000,
               limit=200000+1800+45+415+100-over,net=7000,gross=9000)
    v=witness.statement(VEHICLE,GUEST,[0],[order],200000,100,200000)
    assert v["passes"] and v["onTime"] is ok
    assert v["free"]>v["exit"]+400000 and v["terminalS"]==515+60+40*4


def test_crew_and_wage_charged_on_one_basis():
    base=witness.statement(VEHICLE,GUEST,[],[],100800,0,30)
    resources={"roles":{k:{"seconds":415 if k in ("INSPECTOR","CARRIER") else 0}
                        for k in inputs.flow.PEOPLE}}
    from experiments.linyi_own.ledger import account
    coins=account({"horizon":86400},{},[],dict(purchase=0,net=0,topup=0,requiredPrior=0),[base],resources)
    assert coins["shifts"]==4 and coins["directLabor"]==830
    assert coins["profit"]==base["ownB"]+830-4*29*28800
    assert coins["directOnly"]==base["ownB"]


def test_work_clock_is_rounded_per_ticket_and_segment():
    assert witness.fee(0)==0
    assert witness.fee(1)+witness.fee(17)==2
    assert witness.fee(18)==1 and witness.fee(19)==2
    assert witness.fee(45,6000)==75
    with pytest.raises(ValueError):
        witness.fee(-1)


def test_first_eligible_is_prefix_stable_and_preserves_repeats():
    p=[dict(stop="P",eligible=True,fit={"basic":False}),
       dict(stop="P",eligible=True,fit={"basic":True}),
       dict(stop="P",eligible=True,fit={"basic":True})]
    a=dict(route="book",offers=[dict(stop="P")],activeDays=[0,2],section="basic")
    events=[[1,0],[2,1],[3,2],[5,4],[86400,1],[172810,2]]
    assert inputs.select(events,p,a)==[1,5]
    for i in range(len(events)+1):
        assert inputs.select(events[:i],p,a)==[j for j in (1,5) if j<i]
    assert inputs.select(events,p,dict(a,route="open"))==[0,1,2,5]
    assert inputs.select(events,p,dict(a,route="none"))==[]


@pytest.mark.parametrize("d,w",[(1,[0]),(7,[0]),(14,[0,7]),(30,[0,7,14,21,28])])
def test_renewal_days(d,w):
    assert inputs.active_days("week",d)==w
    assert inputs.active_days("once",d)==[0]


def test_cost_bridge_forbids_unequal_income_or_dates():
    f=dict(profit=10,revenue=400,local={"net":400},directOnly=3,ifZeroPrior=-100,
           costs=dict.fromkeys(bridge.GROUPS,0))
    s=dict(n=1,own=1,external=0,baseBatchHash="batch",finance=f,trips=1,passes=1,
           late=0,baseLate=0,supply=dict(classShort=0,stockPass=True))
    assert not bridge.signed(s,s)["conditional"]
    with pytest.raises(ValueError):
        bridge.signed(s,dict(s,baseBatchHash="another"))
    with pytest.raises(ValueError):
        bridge.signed(s,dict(s,finance=dict(f,revenue=401)))
    with pytest.raises(ValueError):
        bridge.signed(s,dict(s,finance=dict(f,profit=11)))


def test_moving_ticket_never_refunds_other_cargo():
    bus=dict(ids=[0,1],purchase=14000,extra=13500,topup=0)
    rows=[dict(price=6000,work=100),dict(price=8000,work=200)]
    z=bridge.removed_bus(rows,{0},bus)
    assert not z["empty"] and z["savedTopup"]==-5300 and z["newPaid"]==13300
    assert bridge.removed_bus(rows,{0,1},bus)["newPaid"]==0


def test_fill_slack_includes_all_gaps_and_permits_equality():
    a=dict(owner="BASE",xyz=[1200,0,0],mm=[16150,2000,2500])
    x=dict(geometry=dict(units=[a,dict(mm=[1000,300,300])]),mass=10000,
           baseRawV=16150*2000*2500,tailMm=1050)
    v=terms.room(x,dict(VEHICLE,payload_g=10000))
    assert v["minFillBps"]==10000 and v["headroomMm"]==0
    assert v["stress"]["100"]["fitsNecessary"] and not v["stress"]["98"]["fitsNecessary"]


def test_own_source_descends_from_fair_warehouse_without_packing_class():
    s=native.source()
    assert "class Bay {" not in s and "void admit()" in s and "void intake" in s
    assert "assigned.get(i)" in s and 'free[token]' in s
