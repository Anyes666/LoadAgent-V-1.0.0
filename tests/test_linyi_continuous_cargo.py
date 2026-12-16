"""构造票及装具。测试不访问受控样本，不运行仿真。"""
from copy import deepcopy

import pytest

from experiments.linyi_continuous import cargo
from experiments.linyi_operations.archive import DESIGN as OPS
from experiments.linyi_service import cargo as c1


TRUCK = dict(mm=[17500, 2450, 3000], door_mm=[2400, 2900],
             payload_g=40000000, limit_mm3=128625000000)


def _sample(n=3, g=30001, v=3*400**3+2, generic=False, risks=(), hint="COMPACT"):
    original = dict(id="TEST", pieces=n, weightG=g, declaredMm3=v, scans=[100],
                    lane="L", stop="S", generic=generic, flags=[], hard=False,
                    kind="HOLD", reason="UNRESOLVED", reentry=False, units=[],
                    intakeN=max((n+19)//20, (g+999999)//10**6, (v+1999999999)//(2*10**9)))
    tag = dict(group="GENERIC" if generic else "REMAINDER", oldKind="HOLD", side="A",
               oldRoute="UNRESOLVED", oldReason="UNRESOLVED", oldHint="UNKNOWN",
               oldSignals=["GENERIC_GOODS_TERM"] if generic else [], fees={"private": 10},
               generic=generic, hard=False, hint=hint, redFlags=list(risks), ref="NO_REFERENCE")
    branches = {name: [c1.version(original, tag, tag["ref"], "A", name, TRUCK)[0]]
                for name in ("check", "generic")}
    data = dict(version="LY-SVC-1.0", vehicle=TRUCK, variants=branches, flow=OPS["flow"],
                production=False, optimization=False, realRelease=False,
                params=dict(scanS=8, reviewS=212), warehouse=c1.DESIGN["warehouse"])
    return data, {"TEST": tag}


def test_loose_column_work_and_individual_loads():
    data, keys = _sample()
    before = deepcopy(data)
    b = cargo.build(data, keys)["TEST"]
    assert b["path"] == "ORDINARY" and b["article"]["mm"] == [405]*3
    assert b["article"]["maxColumnG"] == 75000 and b["article"]["maxTopLoadG"] is None
    assert "fees" not in b["clues"] and b["article"]["actualRelease"] is False
    assert b["intakeTimes"] == dict(UNLOAD=90, SCAN=8, REVIEW=212, PUT=60,
                                    EXAM=138, REPACK=240, REJOIN=60)
    assert b["intake_people_s"] == b["intake_s"] - 8 + 240
    assert [s["op"] for s in b["recipe"]] == ["GAUGE", "BUILD", "BIND", "DOLLY"]
    assert b["recipe"][2]["resources"] == ["BENCH", "CARTON"]
    assert b["prep_s"] == 42 + 72 + 66 + 60 and b["prep_people_s"] == 42
    pieces = list(cargo.iter_pieces(b))
    assert [p["weightG"] for p in pieces] == [10001, 10000, 10000]
    assert [p["declaredMm3"] for p in pieces] == [400**3+1, 400**3+1, 400**3]
    assert [p["directTopLoadG"] for p in pieces] == [20000, 10000, 0]
    unit, = b["units"]
    cycles = cargo.load_cycles(unit, 777)
    assert [c["bottomMm"] for c in cycles] == [20, 425, 830]
    assert [c["first"] for c in cycles] == [1, 2, 3]
    assert all(c["positionS"] == 8 and c["presentS"] == 26 and c["loadS"] == 67 for c in cycles)
    assert cargo.load_cycles(unit, 778)[0]["loadS"] == 70
    unit["mm"][0] = 1
    assert data == before


def test_generic_is_conditional_and_preserves_unsent_cohort():
    data, keys = _sample(n=5, g=50000, v=5*200**3, generic=True, hint="AMBIGUOUS")
    strict, wide = [cargo.build(data, keys, mode)["TEST"] for mode in ("check", "generic")]
    assert strict["path"] == "BLOCKED" and strict["checkUnsent"] and not strict["units"]
    assert strict["article"]["mm"] is None and strict["prep_s"] == 0
    assert all(p["directTopLoadG"] is None and p["unit"] is None for p in cargo.iter_pieces(strict))
    assert wide["checkUnsent"] and wide["checkReason"] == "GENERIC" and not wide["reason"]
    assert wide["path"] == "ORDINARY" and wide["article"]["carrier"] == "TOTE"
    assert len(wide["units"]) == 2 and sum(u["tareG"] for u in wide["units"]) == 20000
    assert wide["recipe"][2]["resources"] == ["BENCH", "LID"]
    assert wide["article"]["directTopProhibited"]
    assert all(p["directTopLoadG"] == 0 for p in cargo.iter_pieces(wide))


@pytest.mark.parametrize("risk", ["FOOD_COLD", "FRAGILE", "LIQUID", "POWER", "CHEMICAL"])
def test_risk_kept_in_isolation_even_on_generic(risk):
    data, keys = _sample(generic=True, risks=[risk])
    b = cargo.build(data, keys, "generic")["TEST"]
    assert b["path"] == "BLOCKED" and b["reason"] == "ISOLATE"
    assert b["intake_recipe"][-1]["resources"] == ["RETURNBAY", "ISOTECH", "ISOMOVER"]
    assert not b["recipe"] and not b["units"] and b["clues"]["redFlags"] == [risk]
    data["variants"]["generic"][0]["hard"] = False
    with pytest.raises(ValueError):
        cargo.build(data, keys, "generic")


def test_skid_partial_second_layer_and_rejection_without_fictitious_fixture():
    b = cargo.build(*_sample(n=5, g=200003, v=5*400**3))["TEST"]
    assert b["article"]["maxTopLoadG"] == 120000
    assert b["recipe"][2]["resources"] == ["BENCH", "HOIST"]
    assert [p["directTopLoadG"] for p in cargo.iter_pieces(b)] == [40000, 0, 0, 0, 0]
    external = cargo.build(*_sample(n=1, g=450001, v=900**3))["TEST"]
    assert external["path"] == "EXTERNAL" and external["reason"] == "HEAVY"
    assert not external["units"] and external["intake_recipe"][-1]["op"] == "HANDOFF"
    assert external["article"]["fixture"] is None


@pytest.mark.parametrize("kind", ["FORM", "AUTO"])
def test_legacy_work_and_people_seconds(kind):
    data, keys = _sample(n=1, g=10000, v=200**3)
    row = data["variants"]["check"][0]
    tag = keys["TEST"]
    tag.update(oldKind=kind, oldReason=None, oldHint="BAG" if kind == "FORM" else "PLAIN",
               group="OUTSIDE")
    unit = dict(id="TEST.1", first=1, last=1, pieces=1, netG=10000,
                articleMm=[200]*3, declaredMm3=200**3)
    if kind == "FORM":
        unit.update(carrier="BAG", mm=[1400,1200,440], liftMm=85, fixture="BAG_CAGE",
                    proof="HYPOTHETICAL_FIXTURE", gridOriginMm=[600,500],
                    gridPitchMm=[230,230], gridCols=1, tareG=65000, grossG=75000,
                    times=dict(FORM_SETUP=60, FORM_PICK=24, FORM_FIX=30, FORM_TRANSFER=75,
                               POSITION=8, FORM_PRESENT=31, FORM_LOAD=64))
    else:
        times = dict.fromkeys("ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER".split(), 5)
        unit.update(carrier="PALLET", mm=[1200,1000,350], liftMm=105, tareG=27000, grossG=37000,
                    proof="SINGLE_GAUGE_PLUS_STATIC", staticMarginMm=10, stagedMarginMm=10,
                    times=dict(times, RETURN=43, POSITION=8, PRESENT=38, LOAD=82))
    row.update(kind=kind, units=[unit], reason=None, reentry=False)
    b = cargo.build(data, keys)["TEST"]
    assert b["intake_recipe"][-1]["op"] == "FEEDIN"
    if kind == "FORM":
        assert b["path"] == "SPECIAL" and b["prep_people_s"] == 90 and b["prep_s"] == 189
        assert b["article"]["directTopProhibited"] and "REVIEW" in b["intakeTimes"]
        unit["gridOriginMm"] = [3000, 0]
    else:
        assert b["path"] == "ORDINARY" and b["prep_s"] == 55 and b["prep_people_s"] == 0
        assert b["return_recipe"][0]["seconds"] == 43 and "REVIEW" not in b["intakeTimes"]
        unit["staticMarginMm"] = 0
    with pytest.raises(ValueError):
        cargo.build(data, keys)


@pytest.mark.parametrize("fault", ["mass", "branch", "id", "real", "risk", "count"])
def test_inconsistent_sources_fail_closed(fault):
    data, keys = _sample()
    b = data["variants"]["generic"][0]
    if fault == "mass":
        b["units"][0]["grossG"] += 1
    elif fault == "branch":
        b["weightG"] += 1
    elif fault == "id":
        b["id"] = "OTHER"
    elif fault == "real":
        data["realRelease"] = True
    elif fault == "risk":
        keys["TEST"]["redFlags"] = ["FRAGILE"]
    else:
        keys.clear()
    with pytest.raises(ValueError):
        cargo.build(data, keys, "generic")
