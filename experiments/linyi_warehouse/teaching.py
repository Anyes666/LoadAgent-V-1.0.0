"""Build the non-enterprise, high-detail synthetic shift and compare against the corrected Audit."""
import argparse
import subprocess
from .batch import ROOT, HERE, AUTO, Trial, read, dump, check, digest


def build(t, native):
    out,_,log=t.upstream(native,["building.json","LinyiAutomatedHub.alp"])
    t.m["environment"]["node"]=subprocess.check_output(["node","-v"],text=True).strip()
    t.m.update(stage="React independent geometry/ledger parity",native_parent=native)
    with (t.out/"build.log").open("xb") as f:
        subprocess.run(["node",str(HERE/"teaching.mjs"),native,str(t.out/"app")],cwd=ROOT,
                       stdout=f,stderr=f,timeout=180,check=True)
    meta=read(t.out/"app/teaching-checks.json")
    check(log["geometry_version"]==meta["geometry_version"]=="RECESSED_PRINT_CAP_V1" and
          digest(t.out/"app/设备交接三维联调.html")==meta["html"]["sha256"],"teaching app")
    dump(t.out/"原生运行选择.json",{"Audit":"../linyi_warehouse/"+native})


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("audit")
    args=a.parse_args()
    src=[f for f in (ROOT/"src/linyiAutomation").rglob("*") if f.is_file()]+[
        ROOT/p for p in ("src/centre3d/contactShadow.ts","src/vite-env.d.ts","package.json","package-lock.json",
        "tests/test_linyi_automation_engine.mjs","tests/test_linyi_warehouse_teaching.mjs")]+[
        AUTO/"mesh_checks.js",AUTO/"crosscheck.mjs",HERE/"teaching.py",*HERE.glob("teaching*.mjs")]+[
        HERE/f for f in ("chain.py","precision.py","clearance.py","PrecisionTrace.java.txt","ChainProbe.java.txt")]
    with Trial("teaching","teaching "+args.audit,dict(native=args.audit,fleet="8 teaching trucks",
               seeds=[12013],model="two detail levels"),src) as task:
        build(task,args.audit)
