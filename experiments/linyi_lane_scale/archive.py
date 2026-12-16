"""Local receipts only. Controlled ledgers never enter the development tree."""
from contextlib import AbstractContextManager
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import traceback

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE=ROOT.parent/"企业数据"
OUT=ROOT/"artifacts/linyi_lane_scale"
CONTROL=BASE/"LoadAgent_临沂专线货源与采购边界_DEV"
DOC=ROOT/"docs/research/临沂专线货源与采购边界_LY-SCALE-1.0"
UI=ROOT/"src/linyiLaneScale"
ACCEPT=ROOT/"acceptance/临沂专线货源与采购边界_20261216_092300"
STUDY=ACCEPT/"RUN_20261216_012343_lane-scale"
PLAN=ROOT/".Codex/plans/临沂专线货源与采购边界_20261216.md"
VERSION="LY-SCALE-1.0"
UP="RUN_20261216_032418_package"
PRIOR=BASE/"LoadAgent_临沂装载包装与采购_DEV"/UP
OLD=PRIOR/"交付"
INDEX="90b0e185f632c176c6e7a40760108b55cb60bd1e4f4dd35a36864d5454d60974"
NETWORK=ROOT/"docs/contracts/LoadAgent_临沂V2_科研场景定版建议_20261213.json"
N_SHA="b21a27ce329bcfce3f60f8b543d1763f98838f6c9104690cb67b8a35790c1f3f"


def check(truth,why):
    if not truth:
        raise ValueError(why)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):
            h.update(b)
    return h.hexdigest()


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def dump(p,obj,compact=False):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x",encoding="utf8",newline="\n") as f:
        json.dump(obj,f,ensure_ascii=False,allow_nan=False,indent=None if compact else 2,
                  separators=(",",":") if compact else None)
        f.write("\n")


def copy(a,b):
    check(a.is_file() and not a.is_symlink(),"invalid source")
    b.parent.mkdir(parents=True,exist_ok=True)
    with a.open("rb") as s,b.open("xb") as t:
        shutil.copyfileobj(s,t,1048576)
    check(digest(a)==digest(b),"incomplete snapshot")


def walk(path):
    return {p.relative_to(path).as_posix():digest(p) for p in sorted(path.rglob("*")) if p.is_file()}


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def secured(root,k):
    p=(root/k).resolve()
    check(p.is_relative_to(root.resolve()) and p.is_file() and not (root/k).is_symlink(),"unsafe path")
    return p


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,encoding="utf8",errors="replace").strip()


def parent(tag,mode=None,verify=False):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(_\d+)?",tag),"invalid run")
    d,c=OUT/tag,CONTROL/tag
    m=read(d/"manifest.json")
    check(m["status"]=="SUCCESS" and m["exit_code"]==0 and m["run_id"]==tag and m["algorithm_version"]==VERSION
          and (not mode or m["mode"]==mode) and m["private_output"]==c.relative_to(ROOT.parent).as_posix()
          and m["protocol"]==digest(HERE/"contract.md") and not any(m[k] for k in
          ("production","dispatch_authorized","optimization","heldout")),"incomplete receipt")
    if verify:
        for folder,items in ((d,m["outputs"]),(c,m["private_hashes"])):
            for k,v in items.items():
                check(digest(secured(folder,k))==v,"receipt changed "+k)
        check(m["config_hash"]==m["outputs"]["config.json"] and
             all(m["outputs"]["source/"+k]==v for k,v in m["source_hashes"].items()),"snapshot")
    return d,c,m


class Run(AbstractContextManager):
    def __init__(self,mode,cmd,extra=(),**kwargs):
        self.begin=time.monotonic()
        self.start=now()
        name=tag=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        i=0
        while (OUT/tag).exists() or (CONTROL/tag).exists():
            i+=1
            tag=name+"_"+str(i)
        self.out,self.private=OUT/tag,CONTROL/tag
        self.paths={}
        self.source={}
        self.index=None
        self.sources=sorted({p for p in HERE.rglob("*") if p.is_file() and "__pycache__" not in p.parts}|
                            {PLAN,*extra})
        self.cfg=dict(version=VERSION,mode=mode,prior=UP,seed=20261215,rerandomized=False,timeout=600,
             repetitions=1,classification="DEV",scope="existing frozen flow, no optimization",**kwargs)
        self.m=dict(run_id=tag,start_time=self.start.isoformat(),mode=mode,stage="start",algorithm_version=VERSION,
            command="python -B -X utf8 -m experiments.linyi_lane_scale."+cmd,cwd=str(ROOT),
            git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain","--untracked-files=normal")),
            business_rules="WHOLE_TICKET/SCAN48_EXIT/3000_PER_TRUCK/REPLACEMENT_SAME_OBLIGATIONS",
            solver_parameters=None,random_seed=None,randomness="frozen DEV 20261215 only",
            fleet="five original CONTRACT models, shared service reference",
            environment=dict(os=platform.platform(),python=platform.python_version(),cpu_count=os.cpu_count()),
            protocol=digest(HERE/"contract.md"),private_output=self.private.relative_to(ROOT.parent).as_posix(),
            inputs={},source_hashes={},heldout=False,production=False,dispatch_authorized=False,optimization=False)

    def __enter__(self):
        self.out.mkdir(parents=True)
        self.private.mkdir(parents=True)
        self.note("Snapshot and contract")
        try:
            dump(self.out/"config.json",self.cfg)
            for p in self.sources:
                k=p.relative_to(ROOT).as_posix()
                copy(p,self.out/"source"/k)
                self.m["source_hashes"][k]=digest(p)
        except Exception:
            self.__exit__(*sys.exc_info())
            raise
        return self

    def note(self,s):
        self.m["stage"]=s
        print(s,flush=True)
        with (self.out/"events.log").open("a",encoding="utf8") as f:
            f.write(now().isoformat()+" "+s+"\n")

    def pin(self,name,p,sha=None,origin="previous frozen batch"):
        got=digest(p)
        check(sha is None or sha==got,"unexpected input "+name)
        item=dict(path=p.relative_to(ROOT.parent).as_posix(),sha256=got,source=origin)
        check(self.m["inputs"].get(name,item)==item,"ambiguous input")
        self.m["inputs"][name]=item
        self.paths[name]=p
        return p

    def old(self,name):
        if self.index is None:
            self.index=read(self.pin("previous/sha256",OLD/"sha256.json",INDEX,"LY-LOAD-1.0 accepted"))
        return self.pin("previous/"+name,secured(OLD,name),self.index[name],"LY-LOAD-1.0 DEV")

    def seal(self,tag,h,mode=None,sources=True):
        d,c,m=parent(tag,mode)
        self.pin(tag,d/"manifest.json",h)
        self.source[tag]=(d,c,m)
        if sources:
            for k,sha in m["source_hashes"].items():
                check(self.m["source_hashes"].get(k)==sha,"earlier source changed "+k)
        return m

    def get(self,tag,k,mode=None):
        if tag not in self.source:
            d,c,m=self.source[tag]=parent(tag,mode)
            self.pin(tag,d/"manifest.json")
        d,c,m=self.source[tag]
        check(not mode or m["mode"]==mode,"mode")
        root,h=(d,m["outputs"][k]) if k in m["outputs"] else (c,m["private_hashes"][k])
        return self.pin(tag+"/"+k,secured(root,k),h)

    def __exit__(self,typ,value,tb):
        if not typ:
            try:
                check(time.monotonic()-self.begin<=600,"time budget")
                check(all(digest(path)==self.m["inputs"][k]["sha256"] for k,path in self.paths.items()),"input drift")
                check(all(digest(ROOT/k)==v for k,v in self.m["source_hashes"].items()),"source drift")
            except Exception:
                self.__exit__(*sys.exc_info())
                raise
        if typ:
            with (self.private/"failure.log").open("x",encoding="utf8") as f:
                traceback.print_exception(typ,value,tb,file=f)
        results=walk(self.out)
        self.m.update(end_time=now().isoformat(),elapsedSeconds=round(time.monotonic()-self.begin,4),
            config_hash=results.get("config.json"),outputs=results,private_hashes=walk(self.private),
            data_hash={k:v["sha256"] for k,v in self.m["inputs"].items()},
            exit_code=1 if typ else 0,status="FAILED" if typ else "SUCCESS")
        dump(self.out/"manifest.json",self.m)
        print(self.out.name,self.m["status"],flush=True)
        return False
