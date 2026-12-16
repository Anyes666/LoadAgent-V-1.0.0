"""Run the half-mm AnyLogic teaching project first, then review the sealed native ledger."""
import argparse
import subprocess
import time
from .batch import HERE, AUTO, PLE, Trial, ROOT, dump, digest, read, check, canonical
from .precision import corrected_project, TRACE
from experiments.linyi_automation import validate as proof
from experiments.linyi_automation import ledger_review, physics_review, line_review, layout_review, rotary_review

HISTORY = ROOT / "artifacts/linyi_automation/RUN_20261214_025401_audit"
HISTORY_PIN = "9ba2530a707eaad5b8e44256de462e46b45c31c3dcd02438c4517a3355809928"
FILES = [HERE/"native.py",HERE/"precision.py",TRACE,ROOT/"tests/test_linyi_warehouse_precision.py"]


def launch(t, cap=False, timeout=240):
    t.m.update(stage="teaching project compilation", scenario="Audit")
    if cap:
        from . import clearance
        model = clearance.corrected_project(t.out)
        t.m["geometry_version"]=clearance.GEOMETRY
    else:
        model = corrected_project(t.out)
    t.m.update(model_sha256=digest(model), launcher_args=["-data","<isolated_profile>","-r",model.name,"Audit"])
    profile = t.private/"profile"
    profile.mkdir()
    with (t.private/"launcher.log").open("xb") as log:
        proc = subprocess.Popen([str(PLE/"AnyLogic.exe"),"-data",str(profile),"-r",str(model),"Audit"],
            cwd=t.out,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        t.m["launcher_pid"] = proc.pid
        print("isolated AnyLogic Audit",proc.pid,flush=True)
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            if list(t.out.glob("LY_*/*failure.txt")):
                raise RuntimeError("teaching kernel reported an error")
            if list(t.out.glob("LY_Audit_*/complete.txt")):
                break
            if proc.poll() is not None:
                raise RuntimeError("launcher exited before completing")
            time.sleep(0.5)
        else:
            raise TimeoutError("AnyLogic teaching experiment did not finish")
    t.m["launcher_exit_at_capture"] = proc.poll()
    file, = list(t.out.glob("LY_Audit_*/complete.txt"))
    d = file.parent
    t.m.update(native=d.name,stage="native output")
    check(digest(model)==t.m["model_sha256"],"project changed")
    scene = read(AUTO/"scene.json")
    check(read(d/"parameters.json")==scene, "embedded parameters")
    check((d/"engine.txt").read_text().splitlines()[:3]==
          ["com.anylogic.engine.Engine","Audit","linyi_automated_hub.Main"],"engine")
    check(file.read_text().splitlines()[0]=="cases="+str(len(scene["cases"])),"case count")
    t.m["config_hash"] = digest(AUTO/"scene.json")
    t.m["config_ref"] = "source/experiments/linyi_automation/scene.json"


def verify(t, run, cap=False):
    folder, _, prev = t.upstream(run)
    if cap:
        from . import clearance
        check(prev["geometry_version"]==clearance.GEOMETRY and
              digest(HERE/"clearance.py")==prev["source_hashes"]["experiments/linyi_warehouse/clearance.py"],"cap source")
        t.m["geometry_version"]=clearance.GEOMETRY
    else:
        check("geometry_version" not in prev, "select --cap for revised geometry")
    scene = read(AUTO/"scene.json")
    check(t.m["source_hashes"]["experiments/linyi_warehouse/precision.py"] ==
          prev["source_hashes"]["experiments/linyi_warehouse/precision.py"],"precision source")
    prior = read(t.pin("teaching_baseline",HISTORY/"manifest.json",HISTORY_PIN,"synthetic frozen PLE"))
    check(prior["status"]=="SUCCESS","baseline execution")
    t.m["stage"]="native geometry and clock"
    a = proof.check_run(folder, "Audit", scene)
    dump(t.out/"native.json",a)
    records, data, physical, same = {}, {}, {}, {}
    for cfg in scene["cases"]:
        k = cfg["id"]
        t.m["stage"] = "replay and movement "+k
        f = prior["native"]+"/"+k+".json"
        old = read(t.pin("baseline_"+k, HISTORY/f,prior["outputs"][f],"teaching control"))
        new = records[k] = read(folder/prev["native"]/(k+".json"))
        # Precision correction is limited to geometry. No operational accounting changes allowed.
        check(new.keys()==old.keys() and all(old[key]==new[key] for key in old if key!="legs"), "non-geometric drift")
        diff = [(x,y) for x,y in zip(old["legs"],new["legs"],strict=True) if x!=y]
        check(all(x[:3]==y[:3] and x[9:]==y[9:] for x,y in diff),"movement time or identity change")
        print("review",k,len(diff),"updated motion rows",flush=True)
        data[k] = ledger_review.review(scene,new)
        key = canonical({x:new[x] for x in ("legs","couplings","holds","drives","stock","cut")})
        evidence = dict(motion_sha256=key,amended_leg_count=len(diff),unchanged_non_geometry=True)
        if key in same:
            evidence["identical_to"] = same[key]
        else:
            same[key]=k
            evidence["wrapping"]=layout_review.film_courses(scene,new)
            evidence["handling"]=(clearance.physics_review if cap else physics_review.review)(scene,new)
            evidence["conveyors"]=(clearance.line_review if cap else line_review.review)(scene,new)
            evidence["components"]=(clearance.rotary_review if cap else rotary_review.review)(scene,new)
            if cap:
                evidence["mount"]=clearance.mount_review(scene,new)
            for quality in ("low_detail","high_detail"):
                check(evidence["components"][quality]["unresolved_rotary_pairs"]==0,"unresolved sweep")
            check(not physics_review.empty_fork_witnesses(scene,new),"empty fork touches pallet")
        physical[k]=evidence
        dump(t.out/("review_"+k+".json"),evidence)
    dump(t.out/"business.json",dict(results=data,checks=ledger_review.cases_match(records,data)))
    dump(t.out/"summary.json",dict(parent=run, native=a["clock"],cases=len(records),motions=len(same),
         updated_legs={k:v["amended_leg_count"] for k,v in physical.items()}, non_geometry_drift=0,
         scope="40-ticket, 46-unit teaching fixture; not the enterprise day"))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--verify")
    cli.add_argument("--cap",action="store_true")
    args=cli.parse_args()
    if args.cap:
        FILES.extend(HERE/f for f in ("clearance.py","chain.py","ChainProbe.java.txt"))
    with Trial("proof" if args.verify else "audit", "native"+(" --cap" if args.cap else "")+(" --verify "+args.verify if args.verify else ""),
               {"seeds":[12013],"fleet":"synthetic, fixed eight-trip manifest","scene":digest(AUTO/"scene.json"),
                "cap":args.cap,"audit":args.verify},FILES) as task:
        task.pin("teaching_input",AUTO/"scene.json",origin="fixed teaching 40 orders")
        if args.verify:
            verify(task,args.verify,args.cap)
        else:
            launch(task,args.cap)
