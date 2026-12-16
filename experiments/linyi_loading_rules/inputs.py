"""Only the anonymized, previously used development slice. Pin both upstream manifests."""
from .archive import eco,read,check,digest,HERE,OUT

SPEC=read(HERE/"design.json")
REPRO="RUN_20261216_023421_repro"
REPRO_SHA="6cb14bb2fa3cba9775ca4821d3c9f46d44d791e0586602b71df712493a8156f3"
SEALS=["protocol.md","design.json","inputs.py"]
CORE={k:"data/"+k+".json" for k in ["anchors","CONT_vehicles","fees","groups","labels","lots","model","packing",
    "previous","profiles","rate","history/EXT","history/LOCAL","history/buses","history/local_buses"]}
CORE.update(priorPolicy="source/experiments/linyi_economics/design.json",
            layerPolicy="source/experiments/linyi_viability/design.json",
            oldBridge="receipts/bridge.json",oldRobust="receipts/robust.json",oldLots="receipts/lots.json")
VIA={"via":"receipts/30/summary.json","rights":"receipts/rights.json",
     "sensitivity":"receipts/sensitivity.json","matches":"data/30/matches/N2.json"}
ARMS=("N0","N1","N2","D0","D1","D2")
VIA.update({"own/"+i:"data/30/own/"+i+".json" for i in ARMS})


def paths(r):
    r.seal(REPRO,REPRO_SHA)
    r.get(REPRO,"reproduced.json","repro")
    out={name:r.main(path) for name,path in CORE.items()}
    idx=read(r.pin("via/approved",eco.FROZEN/"sha256.json",eco.INDEX,"accepted prior development release"))
    for name, rel in VIA.items():
        dest=(eco.FROZEN/rel).resolve()
        check(dest.is_relative_to(eco.FROZEN.resolve()),"data root")
        out[name]=r.pin("prior/"+rel,dest,idx[rel],"LY-VIA-1.0 H09 records")
    check(all(digest(out[k])==idx[CORE[k]] for k in ("model","profiles","anchors","CONT_vehicles","groups")),
          "arms have different data")
    return out


def checked(r,registration,sha):
    r.seal(registration,sha)
    state=read(r.get(registration,"lock.json","freeze"))
    check(state["files"]=={k:digest(HERE/k) for k in SEALS},"research scope drift")
    data=paths(r)
    check({k:digest(p) for k,p in data.items()}==state["inputs"],"data drift")
    return data
