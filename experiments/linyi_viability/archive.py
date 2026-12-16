"""Isolated receipts. The complete input is already in the controlled enterprise folder."""
from pathlib import Path
import re
from experiments.linyi_own import archive as own
from experiments.linyi_warehouse.batch import ROOT,dump,read,digest,canonical,check,walk,now

HERE=Path(__file__).resolve().parent
DOC=ROOT/"docs/research/临沂货源与盈亏边界_LY-VIA-1.0"
UI=ROOT/"src/linyiViability"
OUT=ROOT/"artifacts/linyi_viability"
CONTROL=ROOT.parent/"企业数据/LoadAgent_临沂货源与盈亏边界_DEV"
PLAN=ROOT/".Codex/plans/临沂货源与盈亏边界_20261216.md"
ACCEPT=ROOT/"acceptance/临沂货源与盈亏边界_20261216_000900"
STUDY=ACCEPT/"RUN_20261215_160914_viability"
VERSION="LY-VIA-1.0"
PROTOCOL=HERE/"contract.md"
PRIOR="RUN_20261215_234705_package"
REVIEW="RUN_20261215_234738_acceptance"
FROZEN=own.CONTROL/PRIOR/"交付"
INDEX="a018b6c2709c60397ef33efda29906a53cc658c3ac19eae72bfd77d6902987a8"
HASHES={PRIOR:"22c1cbd5ded5fa0c980546a4edc8a59c74dcaa5132b501f146ba7dd360a38e2a",
        REVIEW:"8ee472121dcd73f051faa0b0fa6ce7ef5677c20073cd8efa3eb6b8f27ddabe81"}


def parent(tag,mode=None,verify=False):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?",tag),"batch name")
    p,v=OUT/tag,CONTROL/tag
    m=read(p/"manifest.json")
    check(m["run_id"]==tag and m["status"]=="SUCCESS" and m["exit_code"]==0
          and m["algorithm_version"]==VERSION and (mode is None or m["mode"]==mode)
          and m["protocol"]==digest(PROTOCOL) and (ROOT.parent/m["private_output"]).resolve()==v.resolve()
          and all(m[k] is False for k in ("optimization","production","dispatch_authorized")),"batch state")
    if verify:
        check(m["outputs"]["config.json"]==m["config_hash"] and
              all(m["outputs"]["source/"+k]==h for k,h in m["source_hashes"].items()),"source receipt")
        for d,entries in ((p,m["outputs"]),(v,m["private_hashes"])):
            for k,h in entries.items():
                path=(d/k).resolve()
                check(path.is_relative_to(d.resolve()) and h==digest(path),"receipt drift")
    return p,v,m


class Run(own.Run):
    def __init__(self,mode,cmd,deps=(),**settings):
        fs=[PLAN,PROTOCOL,HERE/"archive.py",HERE/"__init__.py"]
        fs.extend(x if isinstance(x,Path) else HERE/x for x in deps)
        fs.extend(x for x in own.HERE.glob("*") if x.suffix in (".py",".json",".txt",".md"))
        super().__init__(mode,cmd,fs,**settings)
        stem=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        name=stem
        suffix=0
        while (OUT/name).exists() or (CONTROL/name).exists():
            suffix+=1
            name=stem+"_"+str(suffix)
        self.out,self.private=OUT/name,CONTROL/name
        self.cfg.update(version=VERSION,fleet="contract catalogue 4200 to 17500 / C4-E fixed service",
                        seeds=[20261215],prior=PRIOR,split="DEV only")
        self.m.update(run_id=name,private_output=self.private.relative_to(ROOT.parent).as_posix(),
            command="python -B -X utf8 -m experiments.linyi_viability."+cmd,algorithm_version=VERSION,
            business_rules="NO_SPLIT/SCAN48_EXIT/MARGIN_2_AND_DIRECT/SAME_COMPANY/NO_RELEASE",
            protocol=digest(PROTOCOL),fleet=self.cfg["fleet"])
        self.old_index=None

    def old(self,k):
        if self.old_index is None:
            for tag,h in HASHES.items():
                self.pin("own/"+tag,own.OUT/tag/"manifest.json",h,"LY-OWN-1.0 archive")
            self.old_index=read(self.pin("own/index",FROZEN/"sha256.json",INDEX,"LY-OWN physical verification"))
        key="own/"+k
        if key in self.inputs:
            return self.inputs[key]
        f=(FROZEN/k).resolve()
        check(f.is_relative_to(FROZEN.resolve()),"controlled input path")
        return self.pin(key,f,self.old_index[k],"LY-OWN-1.0 DEV")

    def get(self,tag,key,mode=None):
        if tag not in self.sources:
            p,v,m=self.sources[tag]=parent(tag,mode)
            self.pin(tag,p/"manifest.json",origin="LY-VIA batch")
        return super().get(tag,key,mode)

    def seal(self,tag,h):
        check(digest(OUT/tag/"manifest.json")==h,"upstream identity")
