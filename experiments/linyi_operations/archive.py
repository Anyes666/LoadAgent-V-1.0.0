"""Write-once, separate research runs with explicit parents, including failures."""
import re
import time
from pathlib import Path
from experiments.linyi_warehouse import batch as v1
from experiments.linyi_warehouse.batch import ROOT, check, read, dump, digest, canonical, now, walk
from experiments.linyi_warehouse.records import attest

HERE = Path(__file__).resolve().parent
OLD = v1.HERE
BASE = ROOT/'artifacts/linyi_operations'
CONTROL = ROOT.parent/'企业数据/LoadAgent_临沂仓运校准_DEV'
CONTRACT = HERE/'design.json'
DESIGN = read(CONTRACT)
VERSION = DESIGN['version']
ACCEPT = ROOT/'acceptance/临沂仓运校准_20261215_102930'
BUNDLE = ACCEPT/'RUN_20261215_023609_operatingmodel'
DOC = ROOT/'docs/research/临沂仓运校准_LY-OPS-1.0'
UI = ROOT/'src/linyiOperations'


def parent(name, mode=None, *, success=True):
    check(re.fullmatch(r'RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?', name), 'run syntax')
    pub, private = BASE/name, CONTROL/name
    m = read(pub/'manifest.json')
    check(m['run_id']==name and m['algorithm_version']==VERSION and m['production'] is False and
          not m['dispatch_authorized'] and not m['optimization'] and (mode is None or mode==m['mode'])
          and (ROOT.parent/m['private_output']).resolve()==private.resolve(), 'run identity')
    check((m['status']=='SUCCESS')==(m['exit_code']==0) and (not success or m['status']=='SUCCESS'), 'failed parent')
    return pub,private,m


def attest_run(name, *, success=True):
    pub, private, m=parent(name,success=success)
    for loc, table in ((pub,m["outputs"]), (private,m["private_hashes"])):
        for f,h in table.items():
            actual=(loc/f).resolve()
            check(actual.is_relative_to(loc.resolve()) and digest(actual)==h,'archive mismatch')
    check(all(m['outputs']['source/'+f]==h for f,h in m['source_hashes'].items())
          and m['config_hash']==m['outputs']['config.json'], 'source identity')
    return dict(run=name,mode=m['mode'],status=m['status'],stage=m['stage'],files=len(m['outputs']),
                controlled=len(m['private_hashes']),sha256=digest(pub/'manifest.json'),seconds=m['elapsedSeconds'])


class Run(v1.Trial):
    """Use the existing sealed-run machinery, separating the new run and private roots."""
    def __init__(self, mode, command, files, settings=None):
        cfg = dict(DESIGN, execution=settings or {})
        deps={HERE/'__init__.py', HERE/'archive.py', CONTRACT, HERE/'contract.md',
              OLD/'__init__.py', OLD/'batch.py', OLD/'records.py', OLD/'extract.py', OLD/'figures.py'}
        deps.update(f if isinstance(f,Path) else HERE/f for f in files)
        super().__init__(mode, command, cfg, deps)
        self.t0=time.perf_counter()
        stem=self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        name=stem
        n=0
        while (BASE/name).exists() or (CONTROL/name).exists():
            n+=1
            name=stem+"_"+str(n)
        self.out,self.private=BASE/name,CONTROL/name
        self.m.update(run_id=name,algorithm_version=VERSION, business_rules=cfg['business'],
                      command="python -B -X utf8 -m experiments.linyi_operations."+command,
                      private_output=self.private.relative_to(ROOT.parent).as_posix(),
                      freeze_sha256=digest(CONTRACT), selection="Fixed calendar, FCFS, no strategy search")
        self.messages=[]

    def __enter__(self):
        super().__enter__()
        self.note("started")
        return self

    def note(self, label):
        self.m["stage"]=label
        self.messages.append([now().isoformat(),label])
        print(label,flush=True)

    def legacy(self,label,files):
        name, expected=DESIGN["cohort"][label]
        pub,private,m=v1.parent(name)
        check(digest(pub/"manifest.json")==expected, "legacy manifest")
        return self.upstream(name,files)

    def source(self, name, mode, files):
        pub, private, m=parent(name, mode)
        self.pin(name,pub/"manifest.json",origin="new run manifest")
        check(m["freeze_sha256"]==self.m["freeze_sha256"],"changed assumptions")
        for rel in files:
            if rel in m['outputs']:
                self.pin(name+"/"+rel,pub/rel,m['outputs'][rel],"new public")
            else:
                self.pin(name+"/"+rel,private/rel,m['private_hashes'][rel],"new controlled")
        return pub,private,m

    def __exit__(self,typ,error,tb):
        self.m["elapsedSeconds"]=round(time.perf_counter()-self.t0,6)
        if self.out.is_dir():
            dump(self.out/'progress.json',dict(events=self.messages,failedAtStage=self.m['stage'] if error else None))
        return super().__exit__(typ,error,tb)
