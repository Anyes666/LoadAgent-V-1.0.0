"""Functional contracts. Uses a distributable synthetic fixture, no enterprise input."""
from copy import deepcopy
from lxml import etree as xml
import pytest
from experiments.linyi_foundation.fixture import HERE,validate,read,digest
from experiments.linyi_foundation.accounting import margin,overdue,peak,waits_for_trip,load_features
from experiments.linyi_foundation.geometry import check_link,collide,stand,tracks_of
from experiments.linyi_foundation.make import make


@pytest.fixture
def scene():
    return read(HERE/"scene.json")


def test_scene_and_build(scene,tmp_path):
    validate(scene)
    assert len(scene["orders"])==40 and len(scene["lots"])==46
    assert sum(o["pieces"] for o in scene["orders"])==369
    assert sum(t["full"] for t in scene["lots"])==12
    assert sum(t["review"] for t in scene["lots"])==4
    assert sum(u["pieces"] for u in scene["lots"] if not u["full"])==273
    path=make(tmp_path)
    tree=xml.parse(str(path))
    assert len(tree.findall(".//SimulationExperiment"))==6
    assert len(tree.findall('.//Control[@Type="Window3D"]'))==2
    assert {e.findtext("Name") for e in tree.findall(".//Events/Event")}=={"pictureClock","cellAdvance"}
    assert "/*SCENE_INPUT*/" not in path.read_text("utf-8")
    more=tmp_path/"second"
    more.mkdir()
    assert digest(path)==digest(make(more))


@pytest.mark.parametrize("fault",[
    "foreign","optimization","split","day","fee","margin","production","bad_order","fruit","bottle",
    "unknown","quarantine","duplicate","mix","overweight","mass","gross","height","zero",
    "door","blocking","stack","weight_limit","duplicate_vehicle","bad_slot","duplicate_case","truck_before",
    "future_price","too_low","clean","piece","speed","overlap"])
def test_input_faults(scene,fault):
    a=scene["lots"][0]
    b=scene["lots"][1]
    tr=scene["trips"][0]
    terms=scene["rules"]
    if fault=="foreign":scene["source"]="ENTERPRISE"
    if fault in ["split","day","fee","margin"]:
        key,val={"split":("split",True),"day":("timeout",48),"fee":("penaltyFen",20000),"margin":("marginFen",1)}[fault]
        terms[key]=val
    if fault in ("production","optimization"):scene[fault]=True
    if fault=="bad_order":scene["orders"][0]["stop"]="L11-P01"
    if fault in ("fruit","bottle","unknown","quarantine"):a["handling"]=fault
    if fault=="duplicate":b["id"]=a["id"]
    if fault=="mix":a["trip"]=2
    if fault=="mass":a["net"]-=1
    if fault=="gross":a["gross"]-=1
    if fault=="overweight":terms["maxPalletG"]=60000
    if fault=="height":a["envelope"][2]-=150
    if fault=="zero":a["article"][0]=0
    if fault=="door":tr["door"][0]=1200
    if fault=="blocking":a["place"],scene["lots"][2]["place"]=scene["lots"][2]["place"],a["place"]
    if fault=="stack":a["place"][2]=1500
    if fault=="weight_limit":tr["payload"]=200000
    if fault=="duplicate_vehicle":tr["vehicle"]="V02"
    if fault=="bad_slot":a["slot"]=b["slot"]
    if fault=="duplicate_case":scene["cases"].append(deepcopy(scene["cases"][0]))
    if fault=="truck_before":tr["call"]=1
    if fault=="future_price":tr["reportedFen"]=1
    if fault=="too_low":tr["door"][1]=1050
    if fault=="clean":a["physicalVerified"]=True
    if fault=="piece":a["pieces"]+=1
    if fault=="speed":scene["speed"]["feed"]=0
    if fault=="overlap":a["place"]=b["place"]
    with pytest.raises(ValueError):validate(scene)


def test_business_clock():
    assert not overdue(13,172813,28800)
    assert overdue(13,172814,28800)
    assert not overdue(-144000,-1,28800)
    assert overdue(-144001,-1,28800)
    assert waits_for_trip(5,10,12,18)==dict(vehicle_for_goods_s=5,goods_for_vehicle_s=0,
        joint_queue_s=2,arrival_to_reverse_s=7,censored=False)
    assert waits_for_trip(10,5,12,18)["goods_for_vehicle_s"]==5
    assert waits_for_trip(12,12,12,18)["joint_queue_s"]==0
    assert waits_for_trip(5,-1,-1,18)["vehicle_for_goods_s"]==13
    assert waits_for_trip(-1,3,-1,18)["goods_for_vehicle_s"]==15
    assert waits_for_trip(-1,3,-1,18)["joint_queue_s"] is None
    with pytest.raises(ValueError):waits_for_trip(6,5,4,18)
    assert peak([["P","A",1,3],["P","B",3,4]])==1


def test_money_and_centroid(scene):
    a=margin(300200,263000,300000)
    assert a["difference_meets"] and not a["reported_meets"] and not a["authority"]
    assert margin(300000,300000,300000)["reported_meets"]
    assert margin(None,None,300000)["reported_meets"] is None
    for t in scene["trips"]:
        m=load_features(scene,t)
        assert m["unit_mm3"]>=m["pallet_body_mm3"]+m["goods_mm3"]
        assert m["tare_and_pack_g"]==27000*len(t["units"])
        x,y,z=m["centroid_from_rear_mm"]
        assert abs(x)<t["box"][1]/2 and 0<y<t["box"][0] and 0<z<t["box"][2]
        assert m["axle_pass"] is None and m["securement_pass"] is None


def test_motion_not_just_endpoints():
    a=["a",0,10,0,0,0,10000,0,0,"move","x"]
    b=["b",0,10,5000,5000,0,5000,-5000,0,"move","y"]
    s=[1000,1200,500]
    assert collide(a,b,s,s)
    assert not collide(a,stand("other",1,2,[5000,0,0]),s,s)
    assert not collide(a,stand("other",0,10,[5000,1200,0]),s,s)
    assert not collide(a,stand("other",0,10,[5000,0,500]),s,s)
    assert collide(a,stand("other",0,10,[5000,0,499]),s,s)
    assert not collide(a,stand("other",10,11,[10000,0,0]),s,s)
    with pytest.raises(ValueError,match="轨迹断裂"):tracks_of([a,a])
    gap=stand("a",10,11,[9999,0,0])
    with pytest.raises(ValueError,match="轨迹断裂"):tracks_of([a,gap])
    with pytest.raises(ValueError,match="承托坐标"):check_link(a,b,0)
