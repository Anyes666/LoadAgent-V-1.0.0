"""Run only the predeclared six fixed-policy scenarios under the genuine PLE event clock."""
import argparse
import hashlib
import json
from . import ple
from .batch import HERE, ROOT, Trial, check, read, dump, digest


def raw_hash(payload):
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def run(t, prepared):
    folder, d, record=t.upstream(prepared,["payload.json","summary.json"])
    check(record["mode"]=="prepare" and record["source_hashes"]["experiments/linyi_warehouse/scenario.json"]==
          digest(HERE/"scenario.json"),"wrong input settings")
    data=read(d/"payload.json")
    cfg=t.cfg
    check(data["scenarios"]==cfg["scenarios"] and len(data["tickets"])==1399 and data["version"]==cfg["version"]
          and all(data[x] is False for x in ("optimization","realRelease","production")),"scope")
    check(all(data["params"][k]==v for k,v in cfg["params"].items()),"parameter drift")
    check(read(folder/"summary.json")["payload_sha256"]==digest(d/"payload.json"),"payload address")
    t.m.update(stage="generate editable, sealed PLE project",parent_run=prepared,scenario="Audit",
               effective_parameters=data["params"],arrival_clocks="101 202 303 are upstream estimates")
    model=ple.make(t.private/"model",(HERE/"Hub.java.txt").read_text(encoding="utf-8"),data)
    h,ids=ple._embedded(model)
    check(h==raw_hash(data),"model input bytes")
    t.m.update(model_sha256=digest(model),embedded_sha256=h,model=model.relative_to(t.private).as_posix(),
               stage="native DES",launcher_args=["-data","<isolated_profile>","-r",model.name,"Audit"])
    native=ple.launch(model,t.private/"profile",timeout=260)
    engine=read(native/"engine.json")
    t.m.update(native=native.relative_to(t.private).as_posix(),stage="receipt and cardinality")
    dump(t.out/"engine.json",engine)
    results=read(native/"result.json")
    check(list(results)==ids and len(ids)==6 and engine["input_sha256"]==h, "run membership")
    counts={}
    for sid,row in results.items():
        check(row["id"]==sid and not row["release"] and len(row["orders"])==len(data["tickets"]),"order losses")
        counts[sid]=dict(orders=len(row["orders"]),ops=len(row["ops"]),locks=len(row["locks"]),
                         trips=len(row["trips"]),cut=row["cuts"],last=row["last"])
    dump(t.out/"native.json",dict(input=prepared,counts=counts,
         evidence="PLE execution and result cardinality. Requires independent ledger validation."))
    print(engine["engine"],len(ids),"scenarios",engine["ticks"],"distinct ticks",flush=True)


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("prepared")
    args=a.parse_args()
    src=[HERE/f for f in ("Hub.java.txt","Ple.java.txt","ple.py","scenario.json","whole.py","contract.md",
                          "Fixture.java.txt")]+[ROOT/"tests"/f for f in ("test_linyi_warehouse_hub.py",
                          "test_linyi_warehouse_ple.py")]
    with Trial("whole","whole "+args.prepared,read(HERE/"scenario.json"),src) as task:
        run(task,args.prepared)
