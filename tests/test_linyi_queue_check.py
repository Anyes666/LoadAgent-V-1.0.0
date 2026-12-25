"""Queue sensitivity and negative controls, no external data."""
from copy import deepcopy

import pytest

from experiments.linyi_backlog.queue_review import audit_slots, calculator, cannot_short, trial, waiting


def inputs():
    def row(i,n):
        return dict(i=i,scan=0,grams=n*5000,mm=[3000,1200,300],outer=3000*1200*300*n,pieces=n,mass=[5000]*n,
                    columns=[dict(id=f"{i}.{j}",first=j,end=j+1,mm=[3000,1200,300],liftMm=85,grossG=5000)
                             for j in range(n)],blocks=[],per_register=1)
    rows=[row(i,n) for i,n in enumerate([5,5,5,1])]
    fleet=[dict(quantity=2,mm=[l,2450,3000],payload_g=cap,door_mm=[2400,2900],limit_mm3=l*2450*3000,
                response_s=1800,turn_s=172800,cost_fen=p) for l,cap,p in
           [(13000,30000000,730000),(17500,40000000,823048)]]
    s=dict(fleet=fleet,gate=45,dock=415,unit=30,deadline=172800,lift=2000000,lift_mm=85,
           price=dict(freight_wait_fen_per_ticket_hour=200,vehicle_wait_fen_per_truck_hour=6000,
                      loading_workers=1,vehicle_check_person_s=90,labor_fen_per_person_hour=3600))
    return rows,s


def test_physical_head_only_and_returns():
    rows,s=inputs()
    assert cannot_short(rows[0]) and not cannot_short(rows[-1])
    rec=trial(rows,s)
    assert rec["passes"]==[dict(trip=3,protected=2)]
    assert [t["ids"] for t in rec["trips"]]==[[0],[1],[3],[2]]
    check,masks=calculator(rows,s)
    score,ledger=check(rec)
    exposure,_=waiting(rows,rec["trips"],ledger,masks)
    assert score["lifts"]==16 and exposure["ticket_seconds"]["blocked_front"]>0
    bad=deepcopy(rec)
    bad["passes"]=[]
    with pytest.raises(ValueError):check(bad)
    bad=deepcopy(rec)
    bad["trips"][0]["call"]+=14400
    with pytest.raises(ValueError):check(bad)


def test_no_jump_before_later_cargo_is_ready():
    rows,s=inputs()
    rows[-1]["scan"]=230400
    rec=trial(rows,s)
    assert rec["passes"]==[]
    check,_=calculator(rows,s)
    assert check(rec)[0]["held"]==0


def test_return_exactly_48_hours_still_conflicts():
    rows,_=inputs()
    trips=[dict(call=0,free=300000,vehicle=[1,0]),dict(call=14400,free=300000,vehicle=[1,1]),
           dict(call=187200,free=380000,vehicle=[0,1]),dict(call=201600,free=390000,vehicle=[0,0])]
    bills=[dict(call=43200),dict(call=43200),dict(call=43200),dict(call=43200)]
    result,details=audit_slots(rows,trips,bills,14400,{0:{1},3:{0,1}})
    assert result["idle"]==result["conflicts"]==1 and details[0]["at"]==28800
