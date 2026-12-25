"""Read-only adapter for the frozen 468 records. Public cargo and historical rhythm only."""
from dataclasses import asdict
import hashlib
from pathlib import Path
from zipfile import ZipFile

from experiments.dispatch_holdcheck import reference as original
from experiments.linyi_public_fifo.inputs import ROOT, read, digest, require, parse, load
from experiments.linyi_loading_check.checker import Budget
from .examples import CLOCK

HERE=Path(__file__).resolve().parent
DESIGN="9964efdf3b1bf56c0be3de6cc44c3beec9e4e040efa4c0726af731950db9191c"


def design():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==DESIGN and digest(HERE/"protocol.md")==cfg["protocol"],"protocol")
    require(digest(ROOT/cfg["prior"])==cfg["prior_sha256"],"prior seal")
    return cfg


def old_file(name,rel):
    cfg=design()
    root=original.BASE/name
    manifest=root/"manifest.json"
    info=read(ROOT/cfg["prior"])["batches"][name]
    require(info["status"]=="SUCCESS" and digest(manifest)==info["manifest"],"prior manifest")
    m=read(manifest)
    require(m["verified"] and m["status"]=="SUCCESS" and
            digest(root/rel)==m["outputs"][rel],"prior evidence "+rel)
    return read(root/rel)


def panel():
    cfg=design()
    public=ROOT/"experiments/linyi_public_fifo/design.json"
    transfer=ROOT/"experiments/linyi_transfer/design.json"
    require(digest(public)==cfg["public_hash"] and digest(transfer)==cfg["transfer_hash"],"input code")
    a,b=read(public),read(transfer)
    base=original.BASE/cfg["baseline"]
    roster=old_file(cfg["baseline"],"roster.json")
    selected=[x for x in roster if x["number"]==468 and x["status"]=="HELD_OUT"]
    require(len(selected)==1,"wrong public case")
    row=selected[0]
    former=original.recorded(base.name,"reference",original.sources)
    old=former["data_hash"]
    require(digest(ROOT/b["archive"])==b["archive_sha256"]==a["zip_sha256"],"public dataset")
    with ZipFile(ROOT/b["archive"]) as z:
        raw=z.read(row["name"])
    require(hashlib.sha256(raw).hexdigest()==row["sha256"]==old["reserved"][row["name"]],"case digest")
    case=parse(raw,row["name"],dict(b,types=3))
    require(case.count==9,"original quota")
    stamps={}
    _,clocks=load(a,stamps)
    require(all(v==old["old"]["archived_clocks"].get(k) for k,v in stamps.items()),"clock provenance")
    require(former["clock"]==a["clock"] and all(a["clock"][k]==v for k,v in CLOCK.items()),"time parameters")
    budget=Budget(cfg["nodes"],cfg["solver_budget"],cfg["seed"])
    require(asdict(budget)==former["solver"],"solver budget")
    trace={}
    identity=dict(seal=cfg["prior_sha256"],source=row["sha256"],external_hashes={k:v["sha256"] for k,v in stamps.items()},
                  previous=digest(base/"manifest.json"),traces={})
    for k,t in cfg["focus"].items():
        tag=k[-1]
        start,stop=a["clock"]["windows"][tag]
        data=(case,tuple(clocks[tag]),stop-start+1)
        obs,queries,meta=original.reference(base,k,data,CLOCK,budget,128)
        require(meta["trips"]==case.count and obs[t]["action"]=="SEND" and
                len(meta["left"])=={"A":3,"B":13}[tag],"reference mismatch")
        identity["traces"][k]=digest(base/"traces"/(k+"_R.jsonl.gz"))
        trace[k]=(data,obs,queries)
    return trace,identity,budget
