"""Run isolated matched experiments against the daily competition engine."""
import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from workbench.competition.input import ARCHIVE, ECONOMIC_RULE, NATIVE, orders
from workbench.competition.service import prepare_engine

ART = ROOT / 'artifacts'
SOURCES = {'3d': ART/'four-lane-task-plan/RUN_20261119_203104_6006',
           '21d': ART/'four-lane-billing/RUN_20261119_1795092952861'}
GROUPS = ['control','A','B','C','AB','AC','BC','ABC']
def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))
def save(p,obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT,encoding='utf-8').strip()
def raw_input(dataset):
    src=SOURCES[dataset]/'raw'
    with sqlite3.connect((src/'isolated.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
        key=read(src/'execution.json')['dataset']
        plan=json.loads(db.execute('select payload from dataset where id=?',(key,)).fetchone()[0])
    rows,_=orders(None,plan)
    return json.dumps(rows,ensure_ascii=False,allow_nan=False).encode()
def init(run):
    run.mkdir(parents=True,exist_ok=False)
    for name in ('3d','21d'):
        p=run/'inputs'/(name+'.json')
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(raw_input(name))
        assert digest(p)==read(SOURCES[name]/'raw/world/config.json')['order_sha256']
    prepare_engine(run/'base_engine',read(ARCHIVE/'RUN_20261118_21D_FLEET/实验条件.json'),ECONOMIC_RULE)
    pins=read(SOURCES['21d']/'raw/execution.json')['code_hashes']
    for name,sha in pins.items(): assert digest(run/'base_engine'/name)==sha,name
    save(run/'manifest.json',dict(run_id=run.name,status='PARTIAL',mode='isolated simulation',created=datetime.now(timezone(timedelta(hours=8))).isoformat(),git_commit=git('rev-parse','HEAD'),git_dirty=bool(git('status','--porcelain')),environment=dict(platform=platform.platform(),python=sys.version,executable=sys.executable),data_hash={d:digest(run/'inputs'/(d+'.json')) for d in SOURCES},baseline_hashes=pins,random_seed=0,construction_seed=20261119,algorithm_version='S1_BATCH_V2+ECONOMIC_20H_V1/factorial-v1',command='python -B -X utf8 experiments/cost_loading/run.py all <fresh-batch-path>',working_directory=str(ROOT)))
def execute(run, output, dataset, group, *, inputs=None, force='', label=None):
    work=run/output
    work.mkdir(parents=True,exist_ok=False)
    src=inputs or run/'inputs'/(dataset+'.json')
    engine=run/('base_engine' if group=='control' else 'trial_engine')
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','LA_FACTORS':group,'LA_BRANCH':force}
    t=time.perf_counter()
    timings={}
    try:
        # Match the service preparation path for every timed run; verify bytes before consumption.
        payload=raw_input(dataset) if inputs is None else inputs.read_bytes()
        prepared=work/'orders.json'
        prepared.write_bytes(payload)
        assert digest(prepared)==digest(src)
        timings['input']=time.perf_counter()-t
        commands=[('solver','shared_sim.py',['--orders',str(prepared),'--native-root',str(NATIVE),'--scenario','UNLIMITED_SOCIAL','--strategy','S1','--call-mode','near_start','--out',str(work/'world')]),('checker','independent_check.py',['--world',str(work/'world'),'--orders',str(prepared),'--report',str(work/'check.json')])]
        for key,script,args in commands:
            start=time.perf_counter()
            with (work/(key+'.log')).open('w',encoding='utf-8') as log:
                subprocess.run([sys.executable,'-B','-X','utf8',str(engine/script),*args],cwd=engine,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1200)
            timings[key]=time.perf_counter()-start
        assert read(work/'check.json')['status']=='PASS'
        status='PASS'
    except Exception as exc:
        status='FAILED'
        save(work/'failure.json',dict(error=repr(exc)))
        raise
    finally:
        save(work/'timing.json',dict(status=status,seconds=time.perf_counter()-t,components=timings,dataset=dataset,group=group,force=force,label=label))
    print(output, status,round(time.perf_counter()-t,2),flush=True)
def g0(run):
    for ds in SOURCES:
        dest='baseline/'+ds
        execute(run,dest,ds,'control')
        ref=SOURCES[ds]/'raw/world'
        checks={}
        for n in ('orders.csv','trips.csv','costs.csv','decisions.jsonl','events.jsonl'):
            checks[n]=digest(run/dest/'world'/n)==digest(ref/n)
        save(run/dest/'parity.json',checks)
        assert all(checks.values()),checks
def main():
    p=argparse.ArgumentParser()
    p.add_argument('phase',choices=('init','baseline','development','freeze','main','report','all'))
    p.add_argument('run',type=Path)
    args=p.parse_args()
    run=args.run.resolve()
    phases=('init','baseline','development','freeze','main','report') if args.phase=='all' else (args.phase,)
    for phase in phases:
        if phase=='init':init(run)
        elif phase=='baseline':g0(run)
        else:
            import stages
            getattr(stages,phase if phase!='main' else 'factorial')(run)
if __name__=='__main__':main()
