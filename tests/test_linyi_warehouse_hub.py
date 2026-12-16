"""Bounded Java tests. No access to controlled enterprise files or PLE."""
import json
import os
from pathlib import Path
import subprocess
import pytest
from experiments.linyi_warehouse.batch import HERE, read
from experiments.linyi_warehouse import oracle


def record(i,route,scan=50,parts=1):
    kind={"CONDITIONAL":"AUTO","PRECISION":"AUTO","FORM":"FORM"}.get(route,"HOLD")
    label=f"X{i:04d}"
    steps=("ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN POSITION PRESENT LOAD"
           if kind=="AUTO" else "FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER POSITION FORM_PRESENT FORM_LOAD").split()
    units=[] if kind=="HOLD" else [dict(id=label+"."+str(j+1),carrier="PALLET" if kind=="AUTO" else "BAG",
        mm=[1200,1000,1000],netG=3000,grossG=30000,tareG=27000,declaredMm3=100000000,pieces=1,
        times={k:14 if k=="FORM_PICK" else 10 for k in steps}) for j in range(parts)]
    return dict(id=label,kind=kind,reason=route if kind=="HOLD" else None,route=route,lane="L01",stop="L01-P01",flags=[],
                scans=[scan,scan+2,scan+4],units=units,pieces=parts,weightG=3000*parts,declaredMm3=parts*100000000)


def scenario():
    p=read(HERE/"scenario.json")
    p["origin"]="SYNTHETIC_TEST"
    p["params"].update(holdMm3=100000000,
        truck=dict(mm=[9600,2450,3000],door_mm=[2400,2900],gapMm=50,endMm=150,maxUnits=7,
                   payload_g=18000000,limit_mm3=70560000000))
    p["tickets"]=[record(i,"CONDITIONAL" if i<6 else "PRECISION",i+1,2) for i in range(8)]
    p["tickets"]+=[record(i,"FORM",150,2) for i in range(8,12)]+[record(i,"REVIEW",400) for i in range(12,16)]
    return p


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    folder=tmp_path_factory.mktemp("java")
    src="public class Fixture {\n"+"\n".join((HERE/f).read_text(encoding="utf8") for f in
                                             ("Hub.java.txt","Fixture.java.txt"))+"\n}\n"
    (folder/"Fixture.java").write_text(src,encoding="utf8")
    jars=[Path.home()/".m2/repository/com/fasterxml/jackson/core"/
          f"jackson-{a}/2.15.4/jackson-{a}-2.15.4.jar" for a in ("annotations","core","databind")]
    cp=os.pathsep.join([".",*map(str,jars)])
    subprocess.run(["javac","-encoding","UTF-8","-cp",cp,"Fixture.java"],cwd=folder,check=True,timeout=45)

    def simulate(p, fail=False):
        (folder/"synthetic.json").write_text(json.dumps(p),encoding="utf8")
        r=subprocess.run(["java","-cp",cp,"Fixture","synthetic.json","result.json"],
                         cwd=folder,capture_output=True,timeout=45)
        if fail:
            assert r.returncode!=0
            return r.stderr
        assert r.returncode==0,r.stderr
        data=read(folder/"result.json")
        for s in p["scenarios"]:
            item=data[s["id"]]
            result=oracle.verify(p,s,item["result"],item["clock"])
            assert result["status"]=="PASS"
        return data
    return simulate


def test_six_clocks_and_finite_resources(java):
    p=scenario()
    data=java(p)
    for sid,nd in (("LEGACY",6),("BOX",8),("BASE",12)):
        x=data[sid]["result"]
        assert sum(v["exit"] is not None for v in x["orders"])==nd
        assert any(v["holdArea"]=="OVERFLOW" for v in x["orders"])
        assert any(v[1]=="SUPPLY" for v in x["ops"])
        assert all(v["back"]>=max(v["ready"],v["check"]) for v in x["trips"])
    assert data["BASE"]["result"]==java(p)["BASE"]["result"]


def test_wave_boundary_stock_and_truck_wait(java):
    p=scenario()
    p["params"].update(waveS=100,offers=1,stockS=1800,responseS=10,approachS=5)
    p["params"]["stock"]["PALLET"]=8
    p["tickets"][0]["scans"]=[92,92,92]
    p["tickets"][1]["scans"]=[92,92,92]
    r=java(p)["BASE"]["result"]
    assert any(v["ready"]>v["check"] for v in r["trips"])
    assert any(v["reserved"]>v["decision"] for v in r["orders"] if v["kind"]=="AUTO")
    assert any(row[0]>0 and row[-1]=="SUPPLY" for row in r["stock"])


def test_cannot_dispatch_unclassified_or_unsafe_bills(java):
    p=scenario()
    p["tickets"]=[record(0,"SCOPE"),record(1,"REVIEW"),record(2,"UNRESOLVED")]
    for d in java(p).values():
        assert not d["result"]["trips"] and d["result"]["cuts"][-1][3]==3


@pytest.mark.parametrize("bad",["net","split","stock","safety","oversize","clock","singlemag","unsafe","wronglane","emptyhold"])
def test_invalid_inputs_fail_closed(java,bad):
    p=scenario()
    b=p["tickets"][0]
    if bad=="net": b["units"][0]["netG"]+=1
    if bad=="split": p["params"]["truck"]["maxUnits"]=1
    if bad=="stock": p["params"]["stock"]["PALLET"]=1
    if bad=="safety": p["realRelease"]=True
    if bad=="oversize": b["units"][0]["mm"][0]=10000
    if bad=="clock": b["scans"][0]=-1
    if bad=="singlemag": p["params"]["pools"]["CELL"]=2
    if bad=="unsafe": b["flags"]=["FRAGILE"]
    if bad=="wronglane": p["params"]["stopLanes"]={"L01-P01":"L02"}
    if bad=="emptyhold": p["tickets"][-1]["weightG"]=0
    assert b"IllegalStateException" in java(p,fail=True)
