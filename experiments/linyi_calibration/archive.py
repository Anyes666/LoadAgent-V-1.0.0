"""Isolated write-once batches. Only aggregates and code enter the workbench."""
import re
from pathlib import Path
from experiments.linyi_warehouse import batch
from experiments.linyi_service import archive as old
from experiments.linyi_continuous import archive as base
from experiments.linyi_warehouse.batch import ROOT, dump, digest, read, check, canonical, now, walk

HERE = Path(__file__).resolve().parent
OUT = ROOT / "artifacts/linyi_calibration"
CONTROL = ROOT.parent / "企业数据/LoadAgent_临沂经营场景校准_DEV"
UI = ROOT / "src/linyiCalibration"
DOC = ROOT / "docs/research/临沂经营场景校准_LY-CAL-1.0"
RECEIPT = ROOT / "acceptance/临沂经营场景校准_20261215_161730"
STUDY = RECEIPT / "RUN_20261215_082414_calibration"
PLAN = ROOT / ".Codex/plans/临沂经营场景校准_20261215.md"
DESIGN = read(HERE/"design.json")
BASE = ["__init__.py","design.json","archive.py","contract.md"]


def parent(name, mode=None, verify=False):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?",name), "batch id")
    p,v = OUT/name, CONTROL/name
    m = read(p/"manifest.json")
    check(m["status"]=="SUCCESS" and m["exit_code"] == 0 and m["run_id"]==name
          and m["algorithm_version"] == DESIGN["version"] and not m["optimization"]
          and not m["production"] and not m["dispatch_authorized"] and (mode is None or m["mode"]==mode)
          and (ROOT.parent/m["private_output"]).resolve()==v.resolve(), "invalid batch")
    check(m["design"] == digest(HERE/"design.json") and m["protocol"] == digest(HERE/"contract.md"),
          "different protocol")
    if verify:
        for folder, hashes in [(p,m["outputs"]), (v,m["private_hashes"])]:
            for k,h in hashes.items():
                f = (folder/k).resolve()
                check(f.is_relative_to(folder.resolve()) and digest(f)==h, "evidence drift")
        check(m["config_hash"] == m["outputs"]["config.json"] and
              all(m["outputs"]["source/"+f] == h for f,h in m["source_hashes"].items()), "bad snapshot")
    return p,v,m


class Run(batch.Trial):
    def __init__(self, mode, cmd, deps=(), **args):
        files = {PLAN, ROOT/"reference/social_fleet_vehicle_catalog_v1.json"}
        for d in (old.HERE,old.OPS,old.WH,base.HERE):
            for pattern in ("*.py","*.json","*.java.txt"):
                files.update(d.glob(pattern))
        files.update(p if isinstance(p,Path) else HERE/p for p in [*BASE,*deps])
        super().__init__(mode,cmd,dict(DESIGN,execution=args),files)
        stem = self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        rid = stem
        n = 0
        while (OUT/rid).exists() or (CONTROL/rid).exists():
            n += 1
            rid = stem+"_"+str(n)
        self.out,self.private = OUT/rid,CONTROL/rid
        self.m.update(run_id=rid,algorithm_version=DESIGN["version"],business_rules=DESIGN["business"],
                      private_output=self.private.relative_to(ROOT.parent).as_posix(),
                      command="python -B -X utf8 -m experiments.linyi_calibration."+cmd,
                      design=digest(HERE/"design.json"),protocol=digest(HERE/"contract.md"))
        self.events=[]

    def note(self,text):
        self.m["stage"]=text
        self.events.append([now().isoformat(),text])
        print(text, flush=True)

    def source(self,name,mode,files):
        p,v,m=parent(name,mode)
        self.pin(name,p/"manifest.json",origin="sealed batch")
        for key in files:
            public = key in m["outputs"]
            self.pin(name+"/"+key,(p if public else v)/key,m["outputs" if public else "private_hashes"][key])
        return p,v,m

    def anchor(self,name,files=()):
        p,v,m=base.parent(name)
        self.pin(name,p/"manifest.json",DESIGN["history"][name],"LY-CONT-1.0 fixed hash")
        for key in files:
            pub=key in m["outputs"]
            self.pin(name+"/"+key,(p if pub else v)/key,m["outputs" if pub else "private_hashes"][key])
        return p,v,m

    def __exit__(self,t,v,tb):
        self.m.update(elapsedSeconds=round((now()-self.start).total_seconds(),4))
        if self.out.exists():
            dump(self.out/"progress.json",dict(events=self.events))
        return super().__exit__(t,v,tb)
