"""Double-bay 9.6 m LOAD guard using the commissioned fork trajectories."""
from . import dockcycle
from .batch import HERE, AUTO, Trial, check, dump, read

def run(t):
    t.pin("motion_fixture",AUTO/"scene.json",origin="teaching truck and fork")
    t.m["stage"]="N6 and N7 depth timing and clearance"
    d=dockcycle.probe(t.out/"cycles")
    a,b=d["requested"],d["revised"]
    check(d["case_count"]==29 and a["status"]=="FAIL" and b["status"]=="PASS" and b["passed"]==14,
          "geometric control missed or revised row invalid")
    p=t.cfg["params"]
    check(b["durations_s"]==p["palletLoadS"] and b["depth_mm"]==
          [9600-p["endClearanceMm"]-600-i*1250 for i in range(7)],"truck clock bias")
    dump(t.out/"summary.json",dict(originalPassed=a["passed"],revisedPassed=b["passed"],perVersion=b["case_count"],
          depthMm=b["depth_mm"],loadS=b["durations_s"],nominalEndMm=d["nominal_end_mm"],
          trace=d["trace_file"],detail="cycles/dockcycle.json",limits=d["limits"]))


if __name__=="__main__":
    files=[HERE/f for f in ("dock.py","dockcycle.py","DockCycle.java.txt","scenario.json","precision.py",
                             "PrecisionTrace.java.txt","chain.py","clearance.py","ChainProbe.java.txt")]
    with Trial("dock","dock",read(HERE/"scenario.json"),files) as t:
        run(t)
