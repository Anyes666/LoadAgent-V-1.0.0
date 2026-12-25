"""Offline screen invariants. The controlled replay also requires the archived teaching ledger."""
from itertools import product
import hashlib

import pytest

from experiments.linyi_cargo_fit import reference
from experiments.linyi_cargo_fit.coding import code, route
from experiments.linyi_cargo_fit.physics import assess, face_ok, pose, quantity, split, support, work
from experiments.linyi_cargo_fit.reference import press_error, services, wrapper, confirm_reference
from experiments.linyi_cargo_fit.inputs import ROOT, AUTO, OLD, CONTRACT, read, unique
from experiments.linyi_cargo_fit.study import measures

SPEC = read(OLD / "settings.json")["unit"]
TRUCK = {"teaching":dict(mm=[6800,2450,3000],door_mm=[2400,2900],payload_g=10_000_000,limit_mm3=49_980_000_000)}


def item(d=400,w=300,h=260,n=1,grams=10000,basis="generic_list",stop="L01-P01",extra=0):
    return dict(mm=[d,w,h],pieces=n,weight_g=n*grams+extra, declared_mm3=d*w*h*n-1,
                outer_mm3=d*w*h*n, mass_groups=[dict(grams=grams+int(extra>0))],
                basis=basis,review_rounding=False,stop=stop)


def result(**kwargs):
    return assess(item(**kwargs), SPEC, TRUCK, 7)[0]


@pytest.mark.parametrize("height,valid",[(352,False),(353,True),(1055,True),(1056,False)])
def test_native_film_span(height,valid):
    assert wrapper(height) is valid
    assert result(h=height-150)["film_ok"] is valid


@pytest.mark.parametrize("d,offset",[(400,0),(399,.5),(451,1),(461,1),(301,.5),(1200,0)])
def test_integer_reference_alignment(d,offset):
    assert press_error(d)==offset
    assert pose(d,300,0)[1]-d//2+1200//d*d/2==offset


def test_contact_and_mass_edges():
    assert face_ok(203,185,90)
    assert not any([face_ok(202,185,90),face_ok(203,184,90),face_ok(203,185,89)])
    assert result(grams=50_000)["mass_ok"]
    assert not result(grams=50_001)["mass_ok"]
    assert result(grams=723000)["built"] and not result(grams=723001)["built"]
    assert result(d=1200,w=1000,h=1400)["built"] and not result(h=1401)["built"]
    assert not result(w=1001)["built"] and not result(d=1201)["built"]


def test_multilot_mass_remainder_and_volume():
    c=item(n=19,grams=31000,extra=13)
    u,f=split(c,SPEC)
    assert not f and [(a["first"],a["last"]) for a in u]==[(1,9),(10,18),(19,19)]
    assert [a["net_g"] for a in u]==[279009,279004,31000]
    assert sum(a["declared_mm3"] for a in u)==c["declared_mm3"]
    assert sum(a["gross_g"]-27000 for a in u)==c["weight_g"]
    assert all(a["seat_mm2"]==1200000 and a["gross_height_mm"]==410 for a in u)


def test_heavy_same_ticket_whole_group():
    c=item(n=8,grams=400000)
    b,u=assess(c,SPEC,TRUCK,7)
    assert len(u)==8 and not b["slots_ok"] and b["truck_ok"]
    assert not b["strict_pack"] and not b["hypothetical_ready"]
    assert result(n=7,grams=400000)["slots_ok"]
    b2=result(n=10,grams=100000)
    assert b2["unit_count"]==2 and not b2["mass_ok"]


def test_underheight_or_tall_can_only_be_shadow_ready():
    for h in (202,906,1400):
        x=result(d=800,w=700,h=h)
        assert not x["nominal_pack"] and x["hypothetical_ready"]


def test_stability_depends_on_center_not_only_weight():
    bad=support([210,200,250],[250000],25000,2000)
    assert bad["cx_mm"]<0 and bad["cy_mm"]<0 and not bad["final_support"]
    stable=support([600,500,250],[44000]*4,25000,2000)
    assert stable["cx_mm"]==stable["cy_mm"]==0 and stable["min_margin_mm"]>0
    assert not support([600,125,210],[1000]*8,25000,2000)["deck_fit"]


def test_piece_identity_and_no_phantom_path():
    for n,d,w,h,g in product([1,2,7,13],[1200,351,601],[501,320],[202,660,1500],[999,720000,800000]):
        c=item(d,w,h,n,g,extra=n-1)
        t,u=assess(c,SPEC,TRUCK,7)
        assert t["unbuilt_pieces"]+sum(x["pieces"] for x in u)==n
        assert t["unbuilt_weight_g"]+sum(x["net_g"] for x in u)==c["weight_g"]
        assert t["unbuilt_mm3"]+sum(x["declared_mm3"] for x in u)==c["declared_mm3"]
        assert t["unit_count"]==(len(u) or None)
        assert all(x["gross_g"]<=750000 and x["gross_height_mm"]<=1550 for x in u)
        if not u:
            assert not t["strict_pack"] and not t["hypothetical_ready"]
            assert t["grouped_screen"] is None
    with pytest.raises(ValueError):
        work([],{})


def test_reasons_remain_separate_from_packaging_and_timing():
    c=item()
    perfect=result()
    assert route(code("手套",c),c,perfect)=="CONDITIONAL"
    assert route(code("食品",c),c,perfect)=="REVIEW"
    assert route(code("玻璃瓶",c),c,perfect)=="SCOPE"
    assert route(code("苹果",c),c,perfect)=="SCOPE"
    assert route(code("纸箱",c),c,perfect)=="PACKAGING"
    assert route(code("箱子",c),c,perfect)=="PACKAGING"
    c["basis"]="unresolved"
    assert code("摩托车",c)["hint"]=="ODD"
    assert code("托",c)["hint"]=="PALLET_HINT"
    assert code("电池",c)["flags"]==["CONTENTS"]
    assert route(code("百货",c),c,perfect)=="UNRESOLVED"
    assert route(code("袋子",c),c,perfect)=="FORM"


def test_old_point_selection_independent():
    assert result(stop="L08-P01")["legacy"]=="included"
    assert result(stop="L09-P01")["legacy"]=="outside_selected_stops"
    assert result(n=10)["legacy"]=="outside_handling_envelope" and result(n=10)["pack_multi"]
    assert result(basis="unresolved")["legacy"]=="outside_generic_or_review"


def test_replay_services_no_shared_time(monkeypatch):
    # Synthetic durations only. The independent step totals are not a native run.
    monkeypatch.setattr(reference, "CONTRACT", dict(CONTRACT, paper="tests/fixtures/linyi_public"))
    lots = [dict(id=f"test-{i}", pieces=8, full=i >= 34) for i in range(46)]
    scene = dict(read(AUTO/"scene.json"), lots=lots)
    shared = dict(CHECKIN=60, BACK=80, PREPARE=100, SECURE=120, EXIT=100)
    ops = [["truck", k, 0, v, "truck"] for k, v in shared.items()]
    for lot in lots:
        key = lot["id"]
        motion = dict(ADMIT=30, FEED=40, CELL=50, CART=60, TRANSFER=70, POSITION=80,
                      PRESENT=20, LOAD=43 if lot["full"] else 33)
        for step, duration in (services(8, lot["full"]) | motion).items():
            actor = "truck" if step in ("POSITION", "PRESENT", "LOAD") else key
            ops.append([actor, step, 0, duration, key])
    ledger = dict(release=False, ops=ops, cut=86400)
    ref = confirm_reference(scene, ledger)
    _assert_service_demand(ref)
    assert ref["motion"]["PREPALLET"]["min_s"] == 393
    ops[0][3] += 1
    with pytest.raises(ValueError, match="duration ledger changed"):
        confirm_reference(scene, ledger)


def test_team_replay_services():
    # Only the unused teaching label changed. Keep both frozen event tables pinned.
    scene = AUTO / "scene.json"
    paper = ROOT / CONTRACT["paper"]
    normal = paper / "source/NORMAL.json"
    assert reference.digest(scene) == "a4fe67ee77e5a1f2842a07c3ae72099ec4eb9dc1cda55b3b39563b0509593f49"
    for path in (normal, paper / "data/steps.csv"):
        assert reference.digest(path) == CONTRACT["sha256"][path.relative_to(ROOT).as_posix()]
    _assert_service_demand(confirm_reference(read(scene), read(normal)))


def test_replay_services_no_shared_time_controlled(monkeypatch):
    import os
    from pathlib import Path
    archive = os.environ.get("LY_RESEARCH_ARCHIVE")
    if archive is None:
        pytest.skip("Original teaching replay requires LY_RESEARCH_ARCHIVE. Team inputs have their own checks.")
    base = Path(archive).resolve(strict=True)
    paper = base / CONTRACT["paper"]
    normal, steps = paper / "source/NORMAL.json", paper / "data/steps.csv"
    scene = base / AUTO.relative_to(ROOT) / "scene.json"
    for path in (scene, normal, steps):
        assert reference.digest(path) == CONTRACT["sha256"][path.relative_to(base).as_posix()]
    monkeypatch.setattr(reference, "ROOT", base)
    _assert_service_demand(confirm_reference(read(scene), read(normal)))


def _assert_service_demand(ref):
    assert sum(ref["per_vehicle"].values())==460
    assert set(ref["motion"])=={"PACK","PREPALLET"}
    assert sum(services(8).values())==167+17*8
    assert sum(services(8,True).values())==34+8*2
    b,u=assess(item(n=10),SPEC,TRUCK,7)
    pack=work(u,ref)
    assert pack["fixed_total_s"]==167*2+170 and pack["ref_min_s"]==pack["fixed_total_s"]+2*383
    assert pack["elapsed_s"] is None and pack["waiting_s"] is None and not pack["execution_permission"]


@pytest.mark.parametrize("d,w,x,y,label,grip",[(400,370,0,0,True,True),(400,371,.5,0,True,False),
    (399,370,0,0,False,True),(399,371,.5,0,False,False),(451,370,0,.5,False,False),(451,371,.5,.5,False,False)])
def test_gripper_and_label_are_independent(d,w,x,y,label,grip):
    b=result(d=d,w=w)
    assert b["nominal_pack"] and (b["center_x_mm"],b["center_y_mm"])==(x,y)
    assert b["index_ok"]==grip and b["label_ok"]==label
    assert b["strict_pack"]==(grip and label)


def test_reject_swapped_source_rows():
    from experiments.linyi_cargo_fit.verify import audit_index
    rows=sorted([dict(sheet="synthetic",row=j,sha256="demo",
                      source_key=hashlib.sha256(f"demo|synthetic|{j}".encode()).hexdigest()[:20])
                 for j in (2,3)],key=lambda r:r["source_key"])
    refs={k:dict(r,ticket=k) for k,r in zip(("C0001","C0002"),rows)}
    audit_index(refs)
    swapped={k:dict(r,ticket=k) for k,r in zip(("C0001","C0002"),reversed(rows))}
    with pytest.raises(ValueError):
        audit_index(swapped)


def test_invalid_input_stops_instead_of_disappearing():
    with pytest.raises(ValueError):
        unique([{"id":"S1"},{"id":"S1"}])
    with pytest.raises(ValueError):
        split(item(d=0),SPEC)
    with pytest.raises(ValueError):
        quantity(1234,5,0,6)
    with pytest.raises(ValueError):
        services(0)
