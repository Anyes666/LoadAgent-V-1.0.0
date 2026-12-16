"""Separate write-once receipts. Public summaries and private operating ledgers never mix."""
from pathlib import Path
import re
from experiments.linyi_calibration import archive as prior
from experiments.linyi_warehouse import batch
from experiments.linyi_warehouse.batch import ROOT,read,digest,dump,canonical,now,check,walk

HERE=Path(__file__).resolve().parent
UI=ROOT/"src/linyiModes"
OUT=ROOT/"artifacts/linyi_modes"
CONTROL=ROOT.parent/"企业数据/LoadAgent_临沂运输经营模式_DEV"
DOC=ROOT/"docs/research/临沂运输经营模式_LY-MODE-1.0"
PLAN=ROOT/".Codex/plans/临沂运输经营模式_20261215.md"
ACCEPT=ROOT/"acceptance/临沂运输经营模式_20261215_183400"
STUDY=ACCEPT/"RUN_20261215_103417_modes"
START="RUN_20261215_182159_package"
FINAL="RUN_20261215_182814_acceptance"
FROZEN=prior.CONTROL/START/"交付"
INDEX="7b7c4d71e80e027abe4f2e51c38d049338b0521cac22b28f251ec800dc473d06"
ANCHORS={START:"f4012a995422b54d5bc2927dc1fb551defd8b88c50bc28e87bf4824640aaa73e",
         FINAL:"e520d952e9cb4cb3bb715d4a6f1f61e7e1f34550d4e5ff0698220938a04b8d3e"}
VERSION="LY-MODE-1.0"
PROTOCOL=HERE/"contract.md"

def parent(name,mode=None,verify=False):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?",name),"bad batch id")
    p,v=OUT/name,CONTROL/name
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


class Run(batch.Trial):
    def __init__(self,mode,cmd,deps=(),**settings):
        ident={"version":VERSION,"scope":"DEV_ONLY_FROZEN_NO_OPTIMIZATION","seeds":[20261215],
                "fleet":"M1 exclusive / M2 residual / M3 combined","settings":settings}
        files={PLAN,PROTOCOL,HERE/"archive.py",HERE/"__init__.py"}
        for directory in (prior.HERE,prior.base.HERE,prior.old.HERE,prior.old.OPS,prior.old.WH):
            for pat in ("*.py","*.java.txt","*.json"):
                files.update(directory.glob(pat))
        files.update(x if isinstance(x,Path) else HERE/x for x in deps)
        super().__init__(mode,cmd,ident,files)
        stem=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        tag=stem
        n=0
        while (OUT/tag).exists() or (CONTROL/tag).exists():
            n+=1
            tag=stem+"_"+str(n)
        self.out,self.private=OUT/tag,CONTROL/tag
        self.m.update(run_id=tag,private_output=self.private.relative_to(ROOT.parent).as_posix(),
            command="python -B -X utf8 -m experiments.linyi_modes."+cmd,
            protocol=digest(PROTOCOL),algorithm_version=VERSION,
            business_rules="NO_SPLIT / SCAN48_EXIT / FEE_AND_MARGIN / FIXED_CONTRACT / SIM_ONLY",
            randomness="same prior resampled demand, no new draw")
        self.notes=[]
        self.index=None
        self.sources={}

    def note(self,msg):
        self.notes.append([now().isoformat(),msg])
        self.m["stage"]=msg
        print(msg,flush=True)

    def frozen(self,key):
        if self.index is None:
            for batch_id,sha in ANCHORS.items():
                self.pin(batch_id,prior.OUT/batch_id/"manifest.json",sha,"LY-CAL-1.0")
            self.index=read(self.pin("prior_sha",FROZEN/"sha256.json",INDEX))
        alias="frozen/"+key
        if alias in self.inputs:
            return self.inputs[alias]
        f=(FROZEN/key).resolve()
        check(f.is_relative_to(FROZEN.resolve()),"invalid source")
        return self.pin(alias,f,self.index[key],"sealed LY-CAL-1.0")

    def get(self,name,key,mode=None):
        if name not in self.sources:
            p,v,m=self.sources[name]=parent(name,mode)
            self.pin(name,p/"manifest.json",origin="upstream batch")
        p,v,m=self.sources[name]
        check(not mode or mode==m["mode"],"wrong source mode")
        if name+"/"+key in self.inputs:
            return self.inputs[name+"/"+key]
        public=key in m["outputs"]
        folder,hashes=(p,m["outputs"]) if public else (v,m["private_hashes"])
        f=(folder/key).resolve()
        check(f.is_relative_to(folder.resolve()),"invalid record path")
        return self.pin(name+"/"+key,f,hashes[key],"sealed "+m["mode"])

    def __exit__(self,t,e,tr):
        self.m["elapsedSeconds"]=round((now()-self.start).total_seconds(),4)
        dump(self.out/"progress.json",self.notes)
        return super().__exit__(t,e,tr)
