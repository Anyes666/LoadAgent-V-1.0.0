"""Versioned local snapshots. Never store individual rows under the workbench."""
from pathlib import Path
import time
import re
from experiments.linyi_warehouse import batch
from experiments.linyi_operations import archive as older
from experiments.linyi_warehouse.batch import ROOT,check,read,dump,canonical,digest,walk,now

HERE=Path(__file__).resolve().parent
OPS=older.HERE
WH=older.OLD
DESIGN=read(HERE/'design.json')
REV=DESIGN['version']
OUT=ROOT/'artifacts/linyi_service'
CONTROL=ROOT.parent/'企业数据/LoadAgent_临沂承运与结算_DEV'
UI=ROOT/'src/linyiService'
DOC=ROOT/'docs/research/临沂承运与结算_LY-SVC-1.0'
RECEIPT=ROOT/'acceptance/临沂承运与结算_20261215_121000'
STUDY=RECEIPT/'RUN_20261215_041015_service'
PLAN=ROOT/'.Codex/plans/临沂承运与结算_20261215.md'


def prior(label):
    rid,expected=DESIGN['parents'][label]
    p,v,m=older.parent(rid,label)
    check(digest(p/'manifest.json')==expected,'legacy identity '+label)
    return p,v,m


def parent(name,mode=None,*,success=True):
    check(re.fullmatch(r'RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?',name),'run name')
    public,priv=OUT/name,CONTROL/name
    m=read(public/'manifest.json')
    check(m['run_id']==name and m['algorithm_version']==REV and m['production'] is False and
          not m['dispatch_authorized'] and not m['optimization'] and (mode is None or mode==m['mode'])
          and (ROOT.parent/m['private_output']).resolve()==priv.resolve(),'run identity')
    check((m['status']=='SUCCESS')==(m['exit_code']==0) and (not success or m['status']=='SUCCESS'),'unsuccessful run')
    return public,priv,m


def attest(name,*,success=True):
    public,priv,m=parent(name,success=success)
    for folder,hashes in ((public,m['outputs']),(priv,m['private_hashes'])):
        for k,h in hashes.items():
            f=(folder/k).resolve()
            check(f.is_relative_to(folder.resolve()) and digest(f)==h,'sealed file mismatch')
    check(all(m['outputs']['source/'+f]==h for f,h in m['source_hashes'].items())
          and m['config_hash']==m['outputs']['config.json'],'source snapshot')
    return dict(run=name,stage=m['stage'],mode=m['mode'],status=m['status'],files=len(m['outputs']),
        privateCount=len(m['private_hashes']),seconds=m['elapsedSeconds'],sha256=digest(public/'manifest.json'))


class Run(batch.Trial):
    def __init__(self,mode,command,deps=(),params=None):
        cfg=dict(DESIGN,execution=params or {})
        files={PLAN,HERE/'archive.py',HERE/'design.json',HERE/'contract.md',HERE/'__init__.py',
               OPS/'archive.py',OPS/'contract.md',OPS/'design.json',WH/'batch.py',WH/'records.py',
               WH/'extract.py',WH/'figures.py',OPS/'__init__.py',WH/'__init__.py'}
        files.update(p if isinstance(p,Path) else HERE/p for p in deps)
        super().__init__(mode,command,cfg,files)
        self.t0=time.perf_counter()
        root=self.start.strftime('RUN_%Y%m%d_%H%M%S_')+mode
        count=0
        rid=root
        while (OUT/rid).exists() or (CONTROL/rid).exists():
            count+=1
            rid=root+'_'+str(count)
        self.out,self.private=OUT/rid,CONTROL/rid
        self.m.update(run_id=rid,algorithm_version=REV,command='python -B -X utf8 -m experiments.linyi_service.'+command,
                      business_rules=DESIGN['business'],random_seed=[DESIGN['seed']],fleet=DESIGN['warehouse']['vehicle'],
                      private_output=self.private.relative_to(ROOT.parent).as_posix(),
                      selection='No price or future order used in fixed procedures',design=digest(HERE/'design.json'),
                      protocol=digest(HERE/'contract.md'))
        self.events=[]

    def __enter__(self):
        super().__enter__()
        self.note('started')
        return self

    def note(self,label):
        self.m['stage']=label
        self.events.append([now().isoformat(),label])
        print(label,flush=True)

    def _track(self,record,files):
        pub,v,m=record
        prefix=m['run_id']
        self.pin(prefix,pub/'manifest.json',origin='parent')
        for rel in files:
            if rel in m['outputs']:
                self.pin(prefix+'/'+rel,pub/rel,m['outputs'][rel],'aggregate')
            else:
                self.pin(prefix+'/'+rel,v/rel,m['private_hashes'][rel],'controlled')
        return record

    def previous(self,label,files=()):
        return self._track(prior(label),files)

    def source(self,name,mode,files=()):
        info=parent(name,mode)
        check(all(self.m[k]==info[2][k] for k in ('design','protocol')),'wrong version')
        return self._track(info,files)

    def __exit__(self,t,v,tb):
        self.m.update(elapsedSeconds=round(time.perf_counter()-self.t0,6))
        if self.out.is_dir():
            dump(self.out/'progress.json',dict(events=self.events,failedAt=self.m['stage'] if v else None))
        return super().__exit__(t,v,tb)
