"""Only synthetic cargo. Check that mutually exclusive labels cannot suppress shape signals."""
import pytest
from experiments.linyi_calibration import screening, triage, guard, relaxation, corridor

TRUCK=dict(mm=[17500,2450,3000],door_mm=[2400,2900],limit_mm3=128625000000,
           payload_g=40000000,cost_fen=730000,model="catalog")

def cargo(hint="UNKNOWN",generic=True):
    return dict(id="a",lane="L",stop="A",pieces=2,declaredMm3=2_000_000_000,weightG=1_600_000,
                netFreightFen=90000,freightFen=95000,intakeN=1,hard=False,checkUnsent=True,
                flags=[],generic=generic,kind="NEW",reason=None,send=False,
                clues=dict(redFlags=[],oldSignals=[],hint="AMBIGUOUS",oldHint=hint))

def examine(q,name):
    risk=triage._classify_one(q,name)
    return screening.resolve(q,risk,screening.signals(q,name),TRUCK)

@pytest.mark.parametrize("hint",["LONG","COIL","PANEL","ODD","BAG","DRUM"])
def test_generic_family_does_not_release_special_cargo(hint):
    a=examine(cargo(hint),"货")
    assert a["kind"]=="SHAPE" and a["risk"]=="GENERIC" and a["requiresDeclaration"]
    assert a["shapeReview"] and not a["units"] and not a["solo"] and not a["bulk"]
    assert a["channel"]=="EXPERT"

@pytest.mark.parametrize("item",["外箱·卷材","包装-货架","包装桌椅"])
def test_shape_scan_checks_secondary_hints(item):
    obj=examine(cargo(generic=False),item)
    assert obj["shapeReview"] and obj["kind"]=="SHAPE" and obj["requiresDeclaration"]

@pytest.mark.parametrize("item",["玻璃瓶","冷藏鲜果","易碎"])
def test_veto_beats_form_and_declaration(item):
    a=examine(cargo("PANEL"),item)
    assert a["hard"] and a["kind"]=="RISK" and a["channel"]=="ISO"

def test_strict_and_counterfactual_identity_views_remain_distinct():
    q=cargo()
    b=corridor.proposal(examine(q,"货"),True,TRUCK)
    assert b["bulk"] and b["requiresDeclaration"]
    basic=screening.eligibility(b,False)
    gate=screening.eligibility(b,True)
    assert basic["bulk"] and not gate["bulk"]
    assert basic["identityAssumption"]=="SIMULATED_SUPPLEMENT"
    assert not basic["physicalAuthority"] and not gate["physicalAuthority"]
    assert gate["raw"]==basic["raw"] and basic["units"]==gate["units"]

def test_no_negative_amount_can_be_used_to_rule_out_a_profitable_subset():
    with pytest.raises(ValueError,match="negative"):
        guard.necessary([dict(lane="L",netFreightFen=n,bulk=True) for n in (1030001,-2)],TRUCK)

def test_relaxation_preserves_every_unit_and_money():
    q=examine(cargo(),"货")
    modes=relaxation.evaluate([q],[TRUCK])
    assert [v["netFreightFen"]["bestMarginUpperFen"] for v in modes.values()]==[-640000]*4
    assert all(v["freightFen"]["bestMarginUpperFen"]==-635000 for v in modes.values())
