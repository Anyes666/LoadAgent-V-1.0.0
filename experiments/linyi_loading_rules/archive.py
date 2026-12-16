"""No daily services or production database. Each attempt has its own auditable batch."""
from pathlib import Path
import re
from experiments.linyi_economics import archive as eco
from experiments.linyi_warehouse.batch import ROOT,dump,read,digest,canonical,check,walk,now

HERE=Path(__file__).resolve().parent
DOC=ROOT/"docs/research/临沂装载包装与采购_LY-LOAD-1.0"
UI=ROOT/"src/linyiLoadingRules"
OUT=ROOT/"artifacts/linyi_loading_rules"
CONTROL=ROOT.parent/"企业数据/LoadAgent_临沂装载包装与采购_DEV"
PLAN=ROOT/".Codex/plans/临沂装载包装与采购_20261216.md"
ACCEPT=ROOT/"acceptance/临沂装载包装与采购_20261216_023259"
STUDY=ACCEPT/"RUN_20261215_183317_loading"
VERSION="LY-LOAD-1.0"
PROTOCOL=HERE/"contract.md"
PRIOR="RUN_20261216_021527_supplement"
OLD=eco.CONTROL/PRIOR/"x"
PARENT="d637932c5aec0b75565c2fdf8c31c63a1d6f757a9ea1555399a49801f8bde88a"
INDEX="5cbc419a8204ff5b0ddeb6230997c88c9773e650b078845d29f1b74fcb89abec"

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



class Run(eco.Run):
    def __init__(self,mode,cmd,deps=(),**settings):
        fs=[PLAN,PROTOCOL,HERE/"archive.py",HERE/"__init__.py"]
        fs.extend(x if isinstance(x,Path) else HERE/x for x in deps)
        super().__init__(mode,cmd,fs,**settings)
        tag=stem=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        n=0
        while (OUT/tag).exists() or (CONTROL/tag).exists():
            n+=1
            tag=stem+"_"+str(n)
        self.out,self.private=OUT/tag,CONTROL/tag
        self.cfg.update(version=VERSION,prior=PRIOR,scope="LY-ECO DEV only / deterministic fixed operating checks",
                        seeds=[20261215],split="No new samples or holdout")
        self.m.update(run_id=tag,private_output=self.private.relative_to(ROOT.parent).as_posix(),
            command="python -B -X utf8 -m experiments.linyi_loading_rules."+cmd,algorithm_version=VERSION,
            business_rules="WHOLE_TICKET/SCAN48_EXIT/NET_AND_REGISTERED/FIXED_LAYOUT/NO_DISPATCH",
            protocol=digest(PROTOCOL),fleet=self.cfg["fleet"])
        self.old_index=None

    def old(self,k):
        if self.old_index is None:
            self.pin("eco/seal",eco.OUT/PRIOR/"manifest.json",PARENT,"LY-ECO final")
            self.old_index=read(self.pin("eco/index",OLD/"files.json",INDEX,"physically checked main and supplement"))
        name="eco/"+k
        if name in self.inputs:
            return self.inputs[name]
        source=(OLD/k).resolve()
        check(source.is_relative_to(OLD.resolve()),"input path")
        return self.pin(name,source,self.old_index[k],"LY-ECO-1.0 DEV")

    def main(self,k):
        return self.old("主包/"+k)

    def get(self,tag,key,mode=None):
        if tag not in self.sources:
            p,v,m=self.sources[tag]=parent(tag,mode)
            self.pin(tag,p/"manifest.json",origin="LY-LOAD-1.0 batch")
        return super().get(tag,key,mode)

    def seal(self,tag,h):
        check(digest(OUT/tag/"manifest.json")==h,"batch identity")
