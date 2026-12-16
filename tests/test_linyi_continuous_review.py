"""No enterprise input. Regression controls for pre-cut reports and analytical lower bounds."""
from experiments.linyi_continuous.audit import prefix,snapshot,independent_costs
from experiments.linyi_continuous.review import pressure


def fixture():
    return dict(stream=[[0,0],[0,0],[6,0],[8,0],[10,0]]),dict(
        tickets=[[0,1,-1,2,3,0,4,0,9],[1,2,3,4,-1,0,-1,-1,8],
                 [7,8,-1,9,10,0,11,1,12],[10,11,-1,12,13,0,14,1,19],
                 [20,21,22,23,-1,0,-1,-1,24]],
        trips=[dict(call=4,end=9),dict(call=11,end=19)])


def test_right_open_cut_conserves():
    data,row=fixture()
    s=snapshot(data,row,10)
    assert [s[k] for k in ("arrived","outside","inside","ready","departed","handed","scanned")]==[4,1,1,1,1,1,3]
    assert s["outside"]+s["inside"]==s["outstanding"]==2
    assert snapshot(data,row,9)["departed"]==0


def test_no_future_leak():
    data,row=fixture()
    expected=prefix(row,10)
    row["tickets"][4][1]=99
    row["trips"][1]["end"]=21
    assert prefix(row,10)==expected
    row["tickets"][2][0]=9
    assert prefix(row,10)!=expected


def test_lower_bound_counts_maximum_initial_supply_without_turn_at_cut():
    f=dict(mm=[1250,1200,1000],door_mm=[1050,900],cost_fen=500,source="CONTRACT",quantity=2,turn_s=172800)
    item=dict(send=True,units=[dict(mm=[450,450,100])],blocks=[[4,["M"]]])
    d=dict(templates=[item],stream=[[0,0]]*9,fleet=[f],horizon=172800,pools={"M":2})
    proof=pressure(d)
    assert (proof["departuresLower"],proof["floorSupplyUpper_mm2"],proof["minimumPriceFen"])==(3,2000000,1125)
    d["horizon"]+=1
    assert pressure(d)["floorSupplyUpper_mm2"]==4000000


def test_no_cost_forgiven_or_slot_double_count():
    line=dict(intake_people_s=1,prep_people_s=0,exit_s=None)
    cargo=dict(line,exit_s=111,wait_s=1,units=[dict(carrier="TOTE",pieces=4)])
    t=dict(truck=dict(source="SLOT",slot_cost_fen=100,cost_fen=999),wait_s=1,plan={"load_s":10})
    c=independent_costs([line,cargo],[t])
    assert c["external_handover"]==2000 and c["packing"]==2000 and c["transport"]==0
    assert c["external_slot"]==100 and c["vehicle_wait"]==2 and c["freight_wait"]==1
