"""Isolated receipts. The complete input is already in the controlled enterprise folder."""
from pathlib import Path
import re
from experiments.linyi_viability import archive as via
from experiments.linyi_warehouse.batch import ROOT,dump,read,digest,canonical,check,walk,now

HERE=Path(__file__).resolve().parent
DOC=ROOT/"docs/research/临沂货源与整车委托分界_LY-ECO-1.0"
UI=ROOT/"src/linyiEconomics"
OUT=ROOT/"artifacts/linyi_economics"
CONTROL=ROOT.parent/"企业数据/LoadAgent_临沂货源与整车委托分界_DEV"
PLAN=ROOT/".Codex/plans/临沂货源与整车委托分界_20261216.md"
ACCEPT=ROOT/"acceptance/临沂货源与整车委托分界_20261216_011215"
STUDY=ACCEPT/"RUN_20261215_171238_economics"
VERSION="LY-ECO-1.0"
PROTOCOL=HERE/"contract.md"
PRIOR="RUN_20261216_010445_package"
REVIEW="RUN_20261216_010504_acceptance"
FROZEN=via.CONTROL/PRIOR/"交付"
INDEX="1d2d1d66069d4b3ec5c99ff89c70f97fb172de844086d727a9a7e2daa19d23ed"
HASHES={PRIOR:"80fadce538e47e2d6a84eec4e056e1d8cb515da173be1e78bdb5157d37953919",
        REVIEW:"0b74a7327e03727d34831fe659e96636ed49c0f1baaff36ab0444ba89fc70ff9"}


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


class Run(via.Run):
    def __init__(self,mode,cmd,deps=(),**settings):
        fs=[PLAN,PROTOCOL,HERE/"archive.py",HERE/"__init__.py"]
        fs.extend(x if isinstance(x,Path) else HERE/x for x in deps)
        fs.extend(x for x in via.HERE.glob("*") if x.suffix in (".py",".json",".txt",".md"))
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
            command="python -B -X utf8 -m experiments.linyi_economics."+cmd,algorithm_version=VERSION,
            business_rules="NO_SPLIT/SCAN48_EXIT/MARGIN_2_AND_DIRECT/SAME_COMPANY/NO_RELEASE",
            protocol=digest(PROTOCOL),fleet=self.cfg["fleet"])
        self.old_index=None

    def old(self,k):
        if self.old_index is None:
            for tag,h in HASHES.items():
                self.pin("via/"+tag,via.OUT/tag/"manifest.json",h,"LY-VIA-1.0 archive")
            self.old_index=read(self.pin("via/index",FROZEN/"sha256.json",INDEX,"LY-VIA physical verification"))
        key="via/"+k
        if key in self.inputs:
            return self.inputs[key]
        f=(FROZEN/k).resolve()
        check(f.is_relative_to(FROZEN.resolve()),"controlled input path")
        return self.pin(key,f,self.old_index[k],"LY-VIA-1.0 DEV")

    def get(self,tag,key,mode=None):
        if tag not in self.sources:
            p,v,m=self.sources[tag]=parent(tag,mode)
            self.pin(tag,p/"manifest.json",origin="LY-ECO batch")
        return super().get(tag,key,mode)

    def seal(self,tag,h):
        check(digest(OUT/tag/"manifest.json")==h,"upstream identity")


    def previous(self,k):
        """Only the matching freeze used by the preceding analysis."""
        if not hasattr(self,"own_files"):
            self.own_files=read(self.pin("own/index",via.FROZEN/"sha256.json",via.INDEX,"LY-OWN-1.0"))
        alias="own/"+k
        if alias in self.inputs:
            return self.inputs[alias]
        f=(via.FROZEN/k).resolve()
        check(f.is_relative_to(via.FROZEN.resolve()),"prior data path")
        return self.pin(alias,f,self.own_files[k],"LY-OWN-1.0 DEV")
