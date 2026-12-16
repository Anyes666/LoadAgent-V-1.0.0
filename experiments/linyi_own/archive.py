"""Local receipts with immutable input pins. Never save identifying ledgers in Git."""
from pathlib import Path
import re
from experiments.linyi_modes import archive as prev
from experiments.linyi_warehouse.batch import ROOT, check, read, digest, dump, canonical, walk, now

HERE = Path(__file__).resolve().parent
UI = ROOT / "src/linyiOwn"
DOC = ROOT / "docs/research/临沂自主组车_LY-OWN-1.0"
PLAN = ROOT / ".Codex/plans/临沂自主组车_20261215.md"
ACCEPT = ROOT / "acceptance/临沂自主组车_20261215_224530"
STUDY = ACCEPT / "RUN_20261215_144535_own"
OUT = ROOT / "artifacts/linyi_own"
CONTROL = ROOT.parent / "企业数据/LoadAgent_临沂自主组车_DEV"
VERSION = "LY-OWN-1.0"
PROTOCOL = HERE / "contract.md"
START = "RUN_20261215_195621_package"
FINAL = "RUN_20261215_195730_acceptance"
FROZEN = prev.CONTROL / START / "交付"
INDEX = "998e5efe10b6430e78808d323509c7e8a04d881a47bb2b42f378972ec137beb0"
ANCHORS = {START:"b01a4a7358b8c7f41cecf1019e7c9e4b55914c0a4a202822c348a631c0876988",
           FINAL:"82b839cc4999d164efa9eb048703d321a6ff06a2c362ac1755b9812426d345db"}


def parent(name, mode=None, verify=False):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?", name), "batch id")
    p,v = OUT/name, CONTROL/name
    m=read(p/"manifest.json")
    check(m["run_id"]==name and m["status"]=="SUCCESS" and m["exit_code"]==0
          and m["algorithm_version"]==VERSION and (not mode or m["mode"]==mode)
          and all(m[k] is False for k in ("production","optimization","dispatch_authorized"))
          and m["protocol"]==digest(PROTOCOL) and (ROOT.parent/m["private_output"]).resolve()==v.resolve(),
          "invalid upstream")
    if verify:
        for folder,hs in ((p,m["outputs"]),(v,m["private_hashes"])):
            for key,h in hs.items():
                f=(folder/key).resolve()
                check(f.is_relative_to(folder.resolve()) and digest(f)==h,"receipt drift")
        check(m["config_hash"]==m["outputs"]["config.json"] and
              all(m["outputs"]["source/"+f]==h for f,h in m["source_hashes"].items()),"source drift")
    return p,v,m


class Run(prev.Run):
    def __init__(self,mode,cmd,deps=(),**settings):
        inputs=[PLAN,PROTOCOL,HERE/"__init__.py",HERE/"archive.py"]
        inputs.extend(x if isinstance(x,Path) else HERE/x for x in deps)
        inputs.extend(x for x in prev.HERE.iterdir() if x.suffix in (".py",".json",".txt"))
        super().__init__(mode,cmd,inputs,**settings)
        self.cfg.update(version=VERSION,fleet="CONTRACT_17500 own / C4E carrier",seeds=[20261215])
        tag=stem=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        n=0
        while (OUT/tag).exists() or (CONTROL/tag).exists():
            n+=1
            tag=stem+"_"+str(n)
        self.out,self.private=OUT/tag,CONTROL/tag
        self.m.update(run_id=tag,private_output=self.private.relative_to(ROOT.parent).as_posix(),
            command="python -B -X utf8 -m experiments.linyi_own."+cmd,
            protocol=digest(PROTOCOL),algorithm_version=VERSION,fleet=self.cfg["fleet"],
            business_rules="OWN / FULL_COST / NO_SPLIT / SCAN48_EXIT / TWO_MARGIN_TARGETS / NO_AUTHORITY")
        self.mode_index=None

    def sealed(self,key):
        if self.mode_index is None:
            for tag,sha in ANCHORS.items():
                self.pin(tag,prev.OUT/tag/"manifest.json",sha,"LY-MODE-1.0")
            self.mode_index=read(self.pin("mode_sha",FROZEN/"sha256.json",INDEX))
        alias="mode/"+key
        if alias in self.inputs:
            return self.inputs[alias]
        f=(FROZEN/key).resolve()
        check(f.is_relative_to(FROZEN.resolve()),"invalid source")
        return self.pin(alias,f,self.mode_index[key],"sealed LY-MODE-1.0")

    def get(self,name,key,mode=None):
        if name not in self.sources:
            p,v,m=self.sources[name]=parent(name,mode)
            self.pin(name,p/"manifest.json",origin="LY-OWN batch")
        return super().get(name,key,mode)

    def private_file(self,name,key,mode=None):
        """Private and public names can coincide, for example necessary/EXT.json."""
        if name not in self.sources:
            p,v,m=self.sources[name]=parent(name,mode)
            self.pin(name,p/"manifest.json",origin="LY-OWN batch")
        _,v,m=self.sources[name]
        alias=name+"/private/"+key
        path=(v/key).resolve()
        check(path.is_relative_to(v.resolve()) and (not mode or m["mode"]==mode),"private path")
        if alias in self.inputs:
            return self.inputs[alias]
        return self.pin(alias,path,m["private_hashes"][key],"sealed private "+m["mode"])
