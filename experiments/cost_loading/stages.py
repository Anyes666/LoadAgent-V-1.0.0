import itertools
import os
import platform
import shutil
import statistics
import subprocess
import sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
from run import HERE,ROOT,NATIVE,SOURCES,GROUPS,read,save,digest,execute,git
from prepare import prepare

def verified(run,section,ds,group,**kwargs):
    dest=run/section
    if (dest/'timing.json').exists() and read(dest/'timing.json')['status']=='PASS':
        return
    execute(run,section,ds,group,**kwargs)

def development(run):
    if not all(all(read(run/'baseline'/ds/'parity.json').values()) for ds in SOURCES):raise ValueError('G0 missing')
    if not (run/'trial_engine').exists():prepare(run)
    for g in GROUPS[1:]:
        verified(run,'development/'+g,'3d',g)
    from checks import diagnostics
    diagnostics(run)

def freeze(run):
    import ortools
    from reporting import PROTOCOL
    assert read(run/'development/checks.json')['status']=='PASS'
    (run/'experiment-plan.md').write_text(PROTOCOL,encoding='utf-8')
    snap=run/'source'
    snap.mkdir(exist_ok=False)
    for p in HERE.glob('*.py'):shutil.copy2(p,snap/p.name)
    hashes={p.name:digest(p) for p in (run/'trial_engine').glob('*.py')}
    meta=read(run/'manifest.json')
    config=dict(factors=GROUPS,scenario='UNLIMITED_SOCIAL',tariff='LINYI-MARKET-20261119-v1',cutoff_seconds=23*86400,
                seed=0,ortools=ortools.__version__,b_trials=8,b_incoming_pool=6,b_outgoing_pool=6,lookahead=2,
                acceptance='all shipped in 48h, independent PASS, both exact business metrics improve, median time <=2x',
                gate='S1_BATCH_V2 + ECONOMIC_20H_V1',sample_role={'3d':'same-source synthetic development','21d':'same-source historical comparison, already observed'},concurrency=1,
                timing='raw_input preparation to validated independent checker exit; excludes post-run reporting',
                schedule=[GROUPS, list(reversed(GROUPS)),GROUPS[4:]+GROUPS[:4]],native_root=str(NATIVE),
                native_hashes={str(p.relative_to(NATIVE)):digest(p) for p in NATIVE.rglob('*.py')},
                candidate_sources=hashes,experiment_sources={p.name:digest(p) for p in snap.glob('*.py')})
    save(run/'frozen-config.json',config)
    meta.update(config_hash=digest(run/'frozen-config.json'),algorithm_version='four-dock-factorial-v1',frozen_at=datetime.now(timezone(timedelta(hours=8))).isoformat())
    save(run/'manifest.json',meta)
def factorial(run):
    config=read(run/'frozen-config.json')
    assert digest(run/'frozen-config.json')==read(run/'manifest.json')['config_hash']
    assert all(digest(HERE/n)==sha for n,sha in config['experiment_sources'].items())
    assert all(digest(NATIVE/n)==sha for n,sha in config['native_hashes'].items())
    for folder,key in [(run/'trial_engine','candidate_sources'),(run/'base_engine',None)]:
        expected=config[key] if key else read(run/'manifest.json')['baseline_hashes']
        assert all(digest(folder/n)==h for n,h in expected.items())
    for rep,groups in enumerate(config['schedule'],1):
        for group in groups:
            name=f'factorial/{rep}/{group}'
            try:verified(run,name,'21d',group)
            except (subprocess.SubprocessError,AssertionError) as exc:
                print(name,'FAILED',repr(exc),flush=True)
def report(run):
    from analysis_tables import report_all
    report_all(run)
