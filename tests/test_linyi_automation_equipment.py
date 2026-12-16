"""Regression witnesses for the geometry found during LY-AUTO-2.0 commissioning."""
from copy import deepcopy

import pytest

from experiments.linyi_automation.building import assets
from experiments.linyi_automation.fixture import HERE, read
from experiments.linyi_automation.layout_review import (check_traffic, film_courses, inspect,
    mounted, penetration, bounds, review)
from experiments.linyi_automation.validate import jack_readings, tracks_for


@pytest.fixture(scope="module")
def cfg():
    return read(HERE/"scene.json")


def test_both_solid_lists_with_real_shoe_contacts(cfg):
    for result in review(cfg).values():
        assert result["jacks_seated"]==108
        assert result["min_slide_overlap_mm"]==400
        assert result["portal_clearance_with_web_roof_mm"]==177
        assert result["truck_strokes"]==len(cfg["trips"])
        assert result["penetration_count"]==0


def test_closed_volumes_allow_face_contact_but_no_overlap():
    a=bounds((0,0,0,10,10,5))
    assert not penetration(a,bounds((0,0,5,3,3,4)))
    assert penetration(a,bounds((0,0,10,3,3,4),stroke=(0,0,-6)))==(3,3,1)


def test_unsupported_piston_rejected_even_if_no_collision(cfg):
    model=assets(cfg)
    # Remove one of the four moving shoes above the jack.
    rows=model["templates"]["pad"]
    rows.remove(next(r for r in rows if r[2]==-140))
    assert not inspect(cfg,model)["collisions"]
    with pytest.raises(ValueError,match="piston misses shoe"):
        mounted(cfg,model)


@pytest.mark.parametrize("detail",[True,False])
def test_previous_interferences_are_caught(cfg,detail):
    model=assets(cfg,detail)
    model["templates"]["pop"].append([0,0,-146,890,118,31,0,"box"])
    model["plant"].append([16200,19120,0,1210,280,520,0,"structure"])
    model["plant"].append([58500,0,3380,3980,474,522,0,"bay"])
    issues=inspect(cfg,model)["collisions"]
    assert issues["pop/"+("roller" if detail else "rollerDeck")]>=26
    assert issues["shutter/bay"]==1 and issues["stock/structure"]==1


def test_oversize_trailer_hem_rejected(cfg):
    model=assets(cfg)
    model["templates"]["trailerRoll"][1][2:6]=[94,2350,65,51]
    with pytest.raises(ValueError,match="roof"):
        check_traffic(cfg,model)


def test_omitted_or_disconnected_native_probe_rejected():
    record={"legs":[["C1",10,16,1500,0,174,1500,0,410,"AGV_PICK","S006.1"]]}
    tracks=tracks_for(record)
    rows=[]
    for t,z in [(10,174),(13,292),(16,410)]:
        rows.append([t,"C1",[1500,0,z],[["C1ram0",[1350,0,140],z-170],["C1ram1",[1650,0,140],z-170]]])
    assert jack_readings(record,tracks,rows,True)["links"]==6
    with pytest.raises(ValueError,match="incomplete"):
        jack_readings(record,tracks,rows[:2],True)
    rows[1][3][0][2]-=1
    with pytest.raises(ValueError,match="unsupported actuator"):
        jack_readings(record,tracks,rows,True)


def test_film_keeps_fork_space_and_finishes_at_top(cfg):
    leg=lambda start,a,b,name:["FILM",start,start+1,a[0],0,a[1],b[0],0,b[1],name,"S001.1"]
    a,b,c=(0,696),(3000,1333),(6000,696)
    rec=dict(ops=[["S001.1","FILM"]],legs=[leg(1,a,b,"FILM_UP"),leg(2,b,c,"FILM_DOWN"),
          leg(3,c,c,"CUT_FILM"),leg(4,c,c,"RING_STOP")])
    slopes=film_courses(cfg,rec)
    assert slopes["min_fork_slot_gap_mm"]==4
    assert slopes["minimum_nominal_overlap_mm"]==pytest.approx(234-637/3)
    old=deepcopy(rec)
    old['legs'][0][5]=602
    with pytest.raises(ValueError,match="fork slot"):
        film_courses(cfg,old)
    rec['legs'][0][8]+=1
    with pytest.raises(ValueError,match="above load"):
        film_courses(cfg,rec)
