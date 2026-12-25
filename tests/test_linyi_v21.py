from copy import deepcopy
from dataclasses import replace

import pytest

from experiments.linyi_v21.cargo import reconstruct
from experiments.linyi_v21.inputs import HERE, ROOT, network, read
from experiments.linyi_v21.resources import Offer, Warehouse, daily_offers, floor_plan, screen, seconds, specs
from experiments.linyi_v21.verify import verify_bookings, verify_layout, verify_piece

CFG = read(HERE / "development.json")
WH = CFG["warehouse"]
BOX = "RECTANGULAR_PACKAGED_GOODS"
RULES = {"ambiguous_exact_names": [], "generic_exact_names":["纸箱"],
         "templates":{name:dict(reference="fixture",ratio=ratio) for name,ratio in
                      [(BOX,[1,1,1]),("ELONGATED_EQUIVALENT",[7,1,1]),("FLAT_PANEL_EQUIVALENT",[5,4,1])]}}
T = seconds("2026-04-01T00:00:00")
V = specs({"test":dict(length_cm=400,width_cm=250,height_cm=250,max_kg=4000,max_m3=25)},[2400,2200])
O = Offer("a","test",("L01","L02"),T,T+86400)


def source(key="a", n=1):
    return dict(id=key,weight_raw="10",volume_raw="0.125",scan_proxy="2026-04-01T00:00:00",
                clock_source="test",name_for_rules="无法辨认",pieces=n,year=2026,lane_id="L01",
                candidate_stop_id="L01-P01")


def unit(key="a", n=1):
    return reconstruct(source(key,n), RULES, CFG["cargo"], "base")


def test_network_lock():
    # Keep the frozen business rules and dimensions. Only the topology is synthetic.
    name = "tests/fixtures/linyi_public/network.json"
    files = {name: "3a957494eab9de4784c43bfee54a07bbe0fd39f6423f2994080ea8177b28d55a"}
    scope = dict(read(HERE/"scope.json"), files=files)
    _assert_network(network(scope))
    with pytest.raises(ValueError, match="frozen scope hash mismatch"):
        network(dict(scope, files={name: "0" * 64}))
    with pytest.raises(ValueError, match="business"):
        network(dict(scope, business=dict(scope["business"], comparison=">=")))
    with pytest.raises(ValueError, match="research"):
        network(dict(scope, research=dict(scope["research"], cross_line_mix=True)))
    with pytest.raises(ValueError, match="network size"):
        network(dict(scope, network=[12, 24]))


def test_team_network_lock():
    scope = read(HERE / "scope.json")
    hashes = read(ROOT / "tests/fixtures/linyi_public/shared_scope.json")
    assert set(hashes) == set(scope["files"])
    _assert_network(network(dict(scope, files=hashes)))


def test_network_lock_controlled(monkeypatch):
    import os
    from pathlib import Path
    from experiments.linyi_v21 import inputs
    archive = os.environ.get("LY_RESEARCH_ARCHIVE")
    if archive is None:
        pytest.skip("Original V2.1 scope requires LY_RESEARCH_ARCHIVE. Team documents have their own checks.")
    monkeypatch.setattr(inputs, "ROOT", Path(archive).resolve(strict=True))
    _assert_network(network(read(HERE / "scope.json")))


def _assert_network(m):
    assert len(m)==25 and len(set(m.values()))==12 and m["L05-P05"]=="L05"


def test_conservation():
    c=unit(n=3)
    verify_piece(source(n=3),c)
    assert c["mass_groups"]==[dict(count=1,grams=3334),dict(count=2,grams=3333)]
    assert c["residual_mm3"]>=0 and not c["measured"]
    with pytest.raises(ValueError):
        verify_piece(source(n=3),dict(c,pieces=1))


def test_unknown_shape_sensitivity():
    a,b,c=[reconstruct(source(),RULES,CFG["cargo"],p) for p in ("base","long","flat")]
    assert a["mm"]!=b["mm"]!=c["mm"] and a["basis"]=="unresolved"
    assert b["declared_mm3"]==a["declared_mm3"]==c["declared_mm3"]
    assert reconstruct(dict(source(),name_for_rules="钢管"),RULES,CFG["cargo"],"base")["mm"]==b["mm"]


@pytest.mark.parametrize("field,bad",[("pieces",0),("weight_raw","0.0001"),("volume_raw","0"),("pieces",1.5)])
def test_invalid_fields(field,bad):
    with pytest.raises(ValueError):
        reconstruct(dict(source(),**{field:bad}),RULES,CFG["cargo"],"base")


@pytest.mark.parametrize("model,expected",[(dict(payload_g=1),"PAYLOAD"),(dict(limit_mm3=1),"VOLUME"),
                                          (dict(door_mm=(499,2000)),"DOOR"),(dict(mm=(499,1200,1300)),"ENVELOPE")])
def test_filters(model,expected):
    assert expected in screen([unit()],dict(V["test"],**model))


def test_full_order_layout():
    a,b=unit(),unit("b")
    layout=floor_plan([a,b],V["test"])
    verify_layout([a,b],layout,V["test"])
    with pytest.raises(ValueError):
        verify_layout([a,b],layout[:1],V["test"])
    layout[1][3]=layout[0][3]
    with pytest.raises(ValueError):
        verify_layout([a,b],layout,V["test"])


def test_unresolved_not_infeasible():
    cargo=[unit(),unit("b")]
    v={"test":dict(V["test"],mm=(500,1200,1200),door_mm=(900,1200))}
    assert not screen(cargo,v["test"])
    assert Warehouse(WH,v).reserve(T,cargo,O)["status"]=="LAYOUT_NOT_FOUND"


@pytest.mark.parametrize("delta,late",[(-1,0),(0,0),(1,1)])
def test_boundary(delta,late):
    now=T+172800-WH["prepare_s"]-WH["per_unit_s"]-WH["seal_s"]+delta
    res=Warehouse(WH,V).reserve(now,[unit()],replace(O,expires=T+200000))
    assert res["overdue_s"]=={"a":late}
    assert res["margin"]=="UNKNOWN" and not res["dispatch_authorized"]


def test_offers():
    offers=daily_offers(T,["L01"],CFG["fleet"])
    assert len(set(o.key for o in offers))==8
    o=offers[-1]
    assert o.request(T,"L01")==("OK",(T+300,T+2100))
    assert o.request(T,"L02")[0]=="LANE_INELIGIBLE"
    assert o.request(T-1,"L01")[0]=="OUTSIDE_WINDOW"
    assert o.request(T+86400,"L01")[0]=="OUTSIDE_WINDOW"
    assert o.request(T+86100,"L01")[0]=="EXPIRED"
    assert replace(o,rejected=True).request(T,"L01")[0]=="REJECTED"


def test_no_reuse_and_no_early_load():
    wh=Warehouse(WH,V)
    assert wh.reserve(T-1,[unit()],O)["status"]=="NOT_READY"
    assert wh.reserve(T,[unit(),dict(unit("b"),stop="other")],O)["status"]=="MIXED_DESTINATION"
    assert not wh.used and not wh.done
    assert wh.reserve(T,[unit(),unit("b")],O)["status"]=="SHADOW_RESERVED"
    assert wh.reserve(T,[unit("c")],O)["status"]=="OFFER_USED"
    assert wh.reserve(T,[unit("b")],replace(O,key="other"))["status"]=="ORDER_RESERVED"


@pytest.mark.parametrize("docks",[2,4,6,12])
def test_shared_docks(docks):
    cfg=dict(WH,docks=docks)
    wh=Warehouse(cfg,V)
    goods={str(i):dict(unit(str(i)),lane="L02" if i%2 else "L01",stop="L02-P01" if i%2 else "L01-P01")
           for i in range(12)}
    rows=[wh.reserve(T,[c],replace(O,key=k)) for k,c in goods.items()]
    assert verify_bookings(rows,goods,V,cfg)==12
    assert sum(r["start"]==T for r in rows)==min(docks,3)
    bad=deepcopy(rows)
    bad[1]["dock"]=bad[0]["dock"]
    with pytest.raises(ValueError,match="resource overlap"):
        verify_bookings(bad,goods,V,cfg)


def test_staging_yard_and_forklift():
    cfg=dict(WH,staging_units=1,yard=1,forklifts=1)
    wh=Warehouse(cfg,V)
    assert wh.reserve(T,[unit(n=2)],O)["status"]=="STAGING_LIMIT"
    a=wh.reserve(T,[unit()],O)
    b=wh.reserve(T,[unit("b")],replace(O,key="b"))
    c=wh.reserve(T,[unit("c")],replace(O,key="c"))
    assert b["staged"]==a["finish"] and c["entered"]==b["start"]
    assert b["start"]<a["depart"] and b["load"]>=a["finish"]
    assert Warehouse(dict(WH,lift_g=100),V).reserve(T,[unit()],O)["status"]=="LIFT_LIMIT"


def test_shift_and_qualification():
    assert Warehouse(WH,V,{}).reserve(T,[unit()],O)["status"]=="NO_ELIGIBLE_DOCK"
    assert Warehouse(dict(WH,shift_s=[0,100]),V).reserve(T,[unit()],O)["status"]=="SHIFT_TOO_SHORT"
    row=Warehouse(dict(WH,shift_s=[0,80000]),V,{"L01":[2]}).reserve(T+86399,[unit()],O)
    assert row["start"]==T+86400 and row["dock"]==2
    continuous=Warehouse(WH,V).reserve(T+86399,[unit()],O)
    assert continuous["start"]==T+86399 and continuous["depart"]>T+86400
