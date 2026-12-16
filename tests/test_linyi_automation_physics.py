"""Independent regression examples for support continuity and swept interference."""
from copy import deepcopy
from pathlib import Path
import json
from random import Random

import pytest

from experiments.linyi_automation.physics_review import (
    FixedGrid, Leg, MechanicalError, Solid, Track, balance_hypothesis, check_dock, check_native_mesh,
    conflict, minimum_geometry, paired, phase, resource_custody, solid_collision,
    stationary, support_areas, tool_interference,
)
from experiments.linyi_automation.machines import machines
from experiments.linyi_automation.building import building, templates


ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def scene():
    return json.loads((ROOT/"experiments/linyi_automation/scene.json").read_text("utf8"))


def travel(key, left, right, p, q, label="MOVE", ref=""):
    return Leg(key,left,right,tuple(p),tuple(q),label,ref)


def test_motion_continuous_with_speed_match_at_acceleration_knots():
    for u,expected in ((0,0),(.15,.15**2/.255),(.5,.5),(.85,1-.15**2/.255),(1,1)):
        assert phase(u)==pytest.approx(expected)
    for knot in (.15,.85):
        delta=1e-5
        assert (phase(knot+delta)-phase(knot))/delta==pytest.approx((phase(knot)-phase(knot-delta))/delta,abs=5e-4)


def test_short_collision_between_animation_frames_has_an_interior_witness():
    p=travel("tine",0,1,(0,0,0),(8000,0,0))
    q=stationary("post",0,1,(1816,0,0))
    t=solid_collision(p,q,(4,4,10),(4,4,10))
    assert t is not None and abs(p.position(t)[0]-1816)<4
    assert all(abs(p.position(i/10)[0]-1816)>4 for i in range(11))


def test_contact_with_deck_face_and_disjoint_time_windows_are_clear():
    load=travel("load",0,8,(0,0,100),(1400,0,100))
    deck=travel("deck",0,8,(0,0,60),(1400,0,60))
    assert solid_collision(load,deck,(1000,1200,150),(670,970,40)) is None
    wrong_z=travel("deck",0,8,(0,0,60.05),(1400,0,60.05))
    assert solid_collision(load,wrong_z,(1000,1200,150),(670,970,40)) is not None
    point=stationary("p",8,12,(1400,0,100))
    assert solid_collision(load,point,(1000,1200,150),(1,1,1)) is None
    diagonal=travel("d",0,1,(0,0,0),(1000,1000,0))
    obstacle=stationary("o",0,1,(50,950,0))
    assert solid_collision(diagonal,obstacle,(40,40,20),(40,40,20)) is None


def test_quadratic_solver_returns_all_sampled_penetrations():
    rng=Random(20261214)
    hit=0
    for j in range(120):
        pp=[rng.uniform(-200,200) for _ in range(4)]
        qq=[rng.uniform(-200,200) for _ in range(4)]
        p=travel("a",0,7,(pp[0],pp[1],0),(pp[2],pp[3],0))
        q=travel("b",-1,6.2,(qq[0],qq[1],0),(qq[2],qq[3],0))
        witness=solid_collision(p,q,(30,24,20),(30,24,20))
        if witness is not None:
            dx,dy,_=[a-b for a,b in zip(p.position(witness),q.position(witness))]
            assert abs(dx)<30 and abs(dy)<24
        for tick in range(101):
            t=.062*tick
            dx,dy,_=[a-b for a,b in zip(p.position(t),q.position(t))]
            if abs(dx)<30-1e-5 and abs(dy)<24-1e-5:
                hit+=1
                assert witness is not None
                break
    assert hit>4


def test_observed_empty_fork_chassis_before_and_after_fix():
    # Documentation uses the public synthetic first pallet. Coordinates and times
    # are from consecutive development-ledger revisions, independent of this test.
    def chassis(t):
        fetch=travel("F1",t,t+6,(58500,4150,0),(58500,10550,0),"FORK_FETCH")
        return Solid.make("F1", [fetch],(1040,1730,2200),"base",(0,1515,0))
    def waiting(left,right):
        return Solid.make("S001.1",[stationary("S001.1",left,right,(58500,9000,0))],(1000,1200,990),"pallet")
    with pytest.raises(MechanicalError,match="FORK_FETCH"):
        conflict(waiting(2359,2391),chassis(2373))
    assert conflict(waiting(2367,2393),chassis(2328))==0


def test_phase_equality_requires_real_carrier_and_matching_clock():
    load=Track("load",[travel("load",2,10,(5,0,460),(340,0,460))])
    carrier=Track("crane",[travel("crane",2,10,(5,0,685),(340,0,685))])
    assert paired(load,carrier,2,10,(0,0,-225))>=5
    fake=Track("frozen",[stationary("frozen",2,10,(5,0,685))])
    with pytest.raises(MechanicalError,match="承托脱离"):
        paired(load,fake,2,10,(0,0,-225))
    # Equal endpoints; the independent drives no longer have the same waveform.
    pieces=Track("late",[travel("late",2,7,(5,0,685),(172.5,0,685)),travel("late",7,10,(172.5,0,685),(340,0,685))])
    with pytest.raises(MechanicalError,match="承托脱离"):
        paired(load,pieces,2,10,(0,0,-225))


def test_unlogged_teleport_after_idle_is_rejected():
    with pytest.raises(MechanicalError,match="接续跳跃"):
        Track("fork",[stationary("fork",0,1,(0,0,0)),stationary("fork",8,12,(120,0,0))])


def test_front_forks_pass_wooden_pockets_but_cannot_penetrate_blocks_or_deck():
    board=Solid.make("board",[stationary("board",0,2,(0,0,0))],(1000,1200,700),"pallet")
    for x,z,fail in ((230,55,False),(230,67,False),(0,67,True),(230,67.15,True),(230,-2,True)):
        r=travel("tine",0,2,(x,1550,z),(x,0,z))
        fork=Solid.make("tine",[r],(115,1106,48),"tool")
        if fail:
            with pytest.raises(MechanicalError,match="叉具与实体材料相交"):
                tool_interference(fork,board,{"envelope":[1000,1200,700]})
        else:
            assert tool_interference(fork,board,{"envelope":[1000,1200,700]})>0


def test_plant_obstacle_between_endpoints():
    grid=FixedGrid([[90,65,100,30,30,30,0,"post"],[0,65,100,90,90,9,0,"paint"]],8)
    shape=Solid.make("load",[travel("load",0,8,(0,65,100),(400,65,100))],(88,120,100),"pallet")
    with pytest.raises(MechanicalError,match="post"):
        grid.check(shape)


def test_clearances_depend_on_actual_fork_and_board_dimensions(scene):
    g=scene["geom"]
    assert minimum_geometry(g)["positive_bearing_engagement_mm"]==199
    for name,bad in (("insertClearance",47),("jawOut",700),("cartDeck",736)):
        with pytest.raises(MechanicalError):
            minimum_geometry(dict(g,**{name:bad}))
    parts=machines(scene,detail=True)
    assert balance_hypothesis(scene,parts)["minimum_support_margins"]["side_forks"]["margin_mm"]>0
    changed=deepcopy(parts)
    changed["carriage"]=[p for p in changed["carriage"] if not (p[0]==230 and p[2]==67)]
    with pytest.raises(MechanicalError,match="叉臂"):
        balance_hypothesis(scene,changed)


def test_dock_rejects_missing_lock_and_shared_work_conflict():
    with pytest.raises(MechanicalError,match="未建桥已装车"):
        check_dock({"dock":[100,200]}, {}, {"id":"truck","bay":0},
                   [["truck","LOAD",10,20,"",-1,0,"unit"]], 100, False)
    with pytest.raises(MechanicalError,match="同时占用"):
        resource_custody({"cut":80,"ops":[],"holds":[["F1","A",12,41],["F1","B",40,65]]})
    with pytest.raises(MechanicalError,match="没有由"):
        resource_custody({"cut":80,"ops":[["A","SECURE",13,35,"P1",0,0,""]],
                          "holds":[["P1","A",12,33]]})


def test_disappearing_support_rail_cannot_pass_geometry(scene):
    plant=building(scene,False)
    parts=templates(scene,False)
    actual=support_areas(scene,plant,parts)
    assert actual["staging_positions"]==56 and actual["G_mm2"]==4*199*115
    x,y,_=scene["geom"]["slot"][0],scene["geom"]["slotY"][0],0
    broken=[r for r in plant if not (r[-1]=="stage" and r[0]==x and r[1]==y-495 and r[2]+r[5]==220)]
    with pytest.raises(MechanicalError,match="没有面支承"):
        support_areas(scene,broken,parts)


def test_native_mesh_reader_detects_detached_visual_and_missing_frames(scene):
    rows=[["S001.1",14,16,10,0,410,20,0,410,"CARRY","C1"],
          ["C1",14,16,10,0,410,20,0,410,"CARRY","S001.1"]]
    ledger={"id":"NORMAL","legs":rows}
    observations=[]
    for f in (0,.25,.5,.75,.9999):
        p=[10+10*phase(f),0,410]
        observations.append([14+2*f,"S001.1","C1","CARRY",p,p.copy(),[0,0,0],0,0,0])
    assert check_native_mesh(scene,ledger,observations)["samples"]==5
    with pytest.raises(MechanicalError,match="观察数"):
        check_native_mesh(scene,ledger,observations[1:])
    detached=deepcopy(observations)
    detached[2][5][0]+=2
    with pytest.raises(MechanicalError,match="图元"):
        check_native_mesh(scene,ledger,detached)
