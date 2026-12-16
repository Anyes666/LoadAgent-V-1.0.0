"""Self-contained cell tests. No enterprise data or prior artifact required."""
from copy import deepcopy
import pytest

from experiments.linyi_mech import supply
from experiments.linyi_mech.audit import reconcile
from experiments.linyi_mech.build import HERE, redact, variations, station_cases
from experiments.linyi_mech.flow import run
from experiments.linyi_v21.inputs import read


@pytest.fixture
def trial(monkeypatch):
    cfg = read(HERE / "settings.json")
    vehicles = {key: dict(mm=[8000,2450,2800],door_mm=[2400,2700],
                          limit_mm3=52000000000,payload_g=8000000)
                for key in cfg["trip_vehicles"]}
    monkeypatch.setattr(supply, "fixed_world",
                        lambda _: ({f"L{i:02}-P01" for i in range(1,9)},vehicles,{}))
    return supply.assemble(cfg), cfg, vehicles


def test_trial(trial):
    w,cfg,vehicles = trial
    assert supply.assemble(cfg) == w
    assert [w["info"][k] for k in ("ticket_count","unit_count","pieces")] == [40,46,369]
    for c in cfg["scenarios"]:
        log = run(w,cfg,c)
        assert log == run(w,cfg,c)
        z = reconcile(w,log,cfg,vehicles)
        assert z["handoffs"] == 40 and z["established_profit"] is None
        assert len([e for e in log["events"] if e["op"]=="refill"]) == 4
        assert len([e for e in log["events"] if e["op"]=="review"]) == 4
        assert [e["op"] for e in log["events"] if e["w"]=="S002.1"] == ["scan","move"]
        assert z["auto_arm_jobs"] + z["diverted"] == (34 if c["auto"] else 0)
        assert (z["diverted"] > 0) == (c["id"]=="R2")
        assert z["departure_48h_over"] == 0


@pytest.mark.parametrize("fault,reason", [
    ("double","overlap"), ("cross","road"), ("bay","dock released"),
    ("buffer","buffer occupancy"), ("order","split or stop"), ("time","premature"),
    ("sequence","load sequence"), ("mass","pallet mass"), ("extra","authority"),
    ("wait","wait"), ("operator","operator"), ("outage","offline"), ("drop","move time")])
def test_corruption(trial,fault,reason):
    w,cfg,vehicles = trial
    log = run(w,cfg,deepcopy(cfg["scenarios"][2]))
    event = lambda op: next(e for e in log["events"] if e["op"]==op)
    if fault=="double":
        log["intervals"].append(log["intervals"][0])
    if fault in ("bay","buffer","cross"):
        kind={"bay":"dock","buffer":"output","cross":"crossing"}[fault]
        log["intervals"].remove(next(a for a in log["intervals"] if a[0]==kind))
    if fault=="order":
        w["orders"][0]["trip"]="T02"
    if fault=="time":
        log["depart"]["T01"]-=1
    if fault=="sequence":
        event("load")["unit"]="INVALID"
    if fault=="mass":
        w["units"][1]["weight_g"]-=1000
    if fault=="drop":
        event("move")["drop"]-=2
    if fault=="extra":
        log["dispatch_authorized"]=True
    if fault=="wait":
        log["waits"].pop(0)
    if fault=="operator":
        event("load")["resources"]=[a for a in event("load")["resources"] if a[0]!="person"]
    if fault=="outage":
        log["scenario"]["outage"]=[0,10000]
    with pytest.raises(ValueError,match=reason):
        reconcile(w,log,cfg,vehicles)


def test_pallet_limits(trial):
    w,cfg,_ = trial
    unit=lambda g,h:supply.make_unit(w["orders"][0],1,1,g,[1000,1000,h],1,False,False,cfg)
    assert unit(723000,1400)["weight_g"]==750000
    for g,h in ((723001,1400),(723000,1401)):
        with pytest.raises(ValueError,match="unit limit"):
            unit(g,h)


def test_mixed_modes(trial):
    w,cfg,vehicles=trial
    cases=dict(variations(w,cfg,vehicles))
    assert len(cases)==6 and cfg["site"]["transporters"]==2
    for op in ("scan","build","wrap","move"):
        ev=cases[op]["log"]["events"]
        assert all(any(k=="person" for k,i in e["resources"]) for e in ev if e["op"]==op)
    assert all(i==0 for k,i,*_ in cases["one_cart"]["log"]["intervals"] if k=="cart")


def test_no_private_detail(trial):
    w,cfg,vehicles=trial
    w["info"]["partition"]={"included":40}
    log=run(w,cfg,cfg["scenarios"][0])
    log["summary"]=reconcile(w,log,cfg,vehicles)
    info, rows=redact(w,{"M4":log})
    assert info["start"]==0 and "trip_log" not in rows["M4"]["summary"]
    assert "events" not in rows["M4"] and "S004" not in str(rows)
    cfg["production_enabled"]=True
    with pytest.raises(ValueError, match="research only"):
        run(w,cfg,cfg["scenarios"][0])


def test_station_matrix(trial):
    w,cfg,vehicles=trial
    covered=set()
    for n,mask,r in station_cases(w,cfg,vehicles):
        covered.add((n,mask))
        assert r["summary"]["roster"]==n
        for i,op in enumerate(("scan","build","wrap","move")):
            relevant=[e for e in r["events"] if e["op"]==op]
            assert relevant and all(any(k=="person" for k,j in e["resources"]) ==
                                    (not mask & (1<<i)) for e in relevant)
    assert covered=={(n,k) for n in range(1,5) for k in range(16)}
