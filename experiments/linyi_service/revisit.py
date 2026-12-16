"""One-for-one fault retests only. Same input, same panels and shared original time limit."""
from hashlib import sha256
import sys
from experiments.linyi_warehouse import ple
from .archive import (Run,WH,OPS,ROOT,OUT,HERE,DESIGN,STUDY,RECEIPT,
                      attest,parent,digest,read,dump,check,canonical)
from . import box_cycles,box_verify,fault,native,witness,inputs


TEST=ROOT/'tests/test_linyi_service_box_cycles.py'
DEPS=[*native.FILES,'fault.py','box_cycles.py','box_cycle.md','box_verify.py',
    'revisit.py','witness.py','physics.py','capacity_check.py','calendar_check.py','motion_check.py',
    'lease_check.py','timeline.py',OPS/'intake_audit.py',WH/'Fixture.java.txt',WH/'scenario.json',
    TEST,ROOT/'tests/test_linyi_service_hub.py']


def panel_history(name):
    return [r for r in (read(p) for p in sorted(OUT.glob('RUN_*_native*/manifest.json')))
            if r.get('input_run')==name and r.get('nativeAttempted')]


def preflight(fault_run,lock_hash,test):
    with Run('spec','revisit preflight '+' '.join((fault_run,lock_hash,test)),DEPS,
             dict(scope='C1 same-panel clause failure retest')) as t:
        receipt,p=witness.recover(t,lock_hash)
        dp,_,m=t.source(fault_run,'fault',['defect.json'])
        defect=read(dp/'defect.json')
        check(m['input_run']==receipt['run'] and defect['originalClause']=='FAIL','unrelated retest')
        _,rv,_=t.source(m['review'],'review',['study.json'])
        study=read(rv/'study.json')
        check({k:fault.counts(a) for k,a in study['arms'].items()}==defect['cases'],'failure reproducibility')
        for g,r in defect['panels'].items():
            check(r['missing']>0 and r['scientificAcceptance']=='FAIL' and r['receipt']==attest(r['parent']),
                  'nonfailed panel or stale evidence')
            check(native.old.identity(native.subset(p,g))[1]==r['scenarios'],'panel membership')
        history=panel_history(receipt['run'])
        check(len(history)==DESIGN['budget']['rawRuns']==len(defect['panels']) and
              sorted(h['run_id'] for h in history)==sorted(m['panels']),'unexpected prior run')
        log=t.pin('retest_synthetic',RECEIPT/'check'/test,origin='synthetic tests')
        check('9 passed' in log.read_text(encoding='utf8').splitlines()[-1],'missing synthetic pass')
        source=box_cycles.compile_source()
        check(source.split('class Terminal {')[0]==native.compile_source().split('class Terminal {')[0],
              'change to prior control')
        t.m.update(input_run=receipt['run'],fault=fault_run,lock=lock_hash)
        dump(t.out/'permission.json',dict(protocol='C1',lock=lock_hash,fault=fault_run,
             inputs=receipt,panels=defect['panels'],sources=t.m['source_hashes'],budget=DESIGN['budget'],
             beforeS=sum(h['elapsedSeconds'] for h in history),sha256=sha256(source.encode()).hexdigest(),
             limits='One corrected execution per failed panel. Preflight test and actual defect required. Same 900 s cap.'))
        t.note('old timings rejected, correction and synthetic acceptance frozen')


def fixed(t,spec,stamp):
    root,_,m=t.source(spec,'spec',['permission.json'])
    rc=read(root/'permission.json')
    check(digest(root/'manifest.json')==stamp and attest(spec)['sha256']==stamp
          and rc['protocol']=='C1' and rc['budget']==DESIGN['budget'] and rc['sources']==m['source_hashes']
          and all(digest(ROOT/f)==h for f,h in rc['sources'].items()),'C1 seal')
    source=box_cycles.compile_source()
    check(sha256(source.encode()).hexdigest()==rc['sha256'],'C1 build source')
    t.m.update(correction='C1',revision=spec,originalFault=rc['fault'])
    return rc,source


def retry(group,spec,stamp):
    with Run('native','revisit retry '+' '.join((group,spec,stamp)),DEPS,dict(panel=group,correction='C1')) as t:
        rc,source=fixed(t,spec,stamp)
        receipt,p=witness.recover(t,rc['lock'])
        check(receipt==rc['inputs'],'same source day')
        failed=rc['panels'][group]
        _,_,prior=t.source(failed['parent'],'native',['panel.json'])
        check(failed['receipt']==attest(failed['parent']) and failed['scientificAcceptance']=='FAIL' and
              failed['missing']>0 and prior['group']==group and not prior.get('correction'),'no unsupported replay')
        same=panel_history(receipt['run'])
        used=sum(x['elapsedSeconds'] for x in same)
        budget=rc['budget']
        check(all(x['run_id'] in [z['parent'] for z in rc['panels'].values()] or x['revision']==spec for x in same),
              'unknown execution')
        accepted=[x for x in same if x.get('correction') and x['status']=='SUCCESS']
        check(len(accepted)<budget['rawRuns'] and all(x['group']!=group for x in accepted)
              and budget['allNativeS']-used>=budget['timeoutS'],'no remaining failed panel or time')
        view=native.subset(p,group)
        sha,ids=native.old.identity(view)
        check(sha==prior['embedded_sha256'] and ids==prior['scenarios']==failed['scenarios'],'same experiment')
        t.m.update(group=group,input_run=receipt['run'],embedded_sha256=sha,scenarios=ids,
                   consumedBefore=used,lock=rc['lock'],supersedes=failed['parent'])
        t.note('generate fault replacement '+group)
        (t.out/'Hub.generated.txt').write_bytes(source.encode())
        model=native.generate(t.private/'model',source,view,group+' C1')
        t.m.update(model=model.relative_to(t.private).as_posix(),model_sha256=digest(model))
        t.note('AnyLogic PLE Audit, C1 retest '+group)
        t.m.update(nativeAttempted=True)
        folder=ple.launch(model,t.private/'profile',timeout=budget['timeoutS'])
        t.m.update(native=folder.relative_to(t.private).as_posix())
        dump(t.out/'engine.json',read(folder/'engine.json'))
        logs,ticks=(read(folder/(k+'.json')) for k in ('result','clock'))
        check(list(logs)==list(ticks)==ids and all(x['id']==k and x['release'] is False and len(x['orders'])==1399
             and ticks[k][-1]==x['last'] for k,x in logs.items()),'native result')
        if group=='A':
            original,clock=inputs.legacy_native(t)
            check(logs['RETURN']==original and ticks['RETURN']==clock,'RETURN mismatch')
            t.m.update(return_exact=True)
        seen={}
        for sc in view['scenarios']:
            k=sc['id']
            if k=='RETURN':
                continue
            bills=p['variants'][sc['branch']]
            _,progress,_=box_verify.cycle_map(bills,logs[k],p['vehicle'])
            seen[k]=dict(progress)
        dump(t.out/'cycles.json',seen)
        dump(t.out/'panel.json',{k:dict(ticks=len(ticks[k]),last=x['last'],ops=len(x['ops']),
             leases=len(x['locks']),trips=len(x['trips']),orders=len(x['orders']),cuts=x['cuts']) for k,x in logs.items()})
        t.note('C1 engine and per-box handovers checked '+group)


def verify(a,b,spec,stamp):
    with Run('verify','revisit verify '+' '.join((a,b,spec,stamp)),DEPS,dict(native=[a,b],correction='C1')) as t:
        rc,source=fixed(t,spec,stamp)
        receipt,p=witness.recover(t,rc['lock'])
        charts=[];summary={};support={};trace={}
        for group,name in zip('AB',(a,b),strict=True):
            _,_,m=parent(name,'native')
            f=m['native']
            pub,private,_=t.source(name,'native',['Hub.generated.txt','engine.json','panel.json','cycles.json',m['model'],
                 *[f+'/'+s for s in ('engine.json','result.json','clock.json','complete.txt')]])
            expect=native.old.identity(native.subset(p,group))
            check(m['supersedes']==rc['panels'][group]['parent'] and m['revision']==spec and m['group']==group
                  and m['input_run']==receipt['run'] and m['lock']==rc['lock'] and m['nativeAttempted'] and
                  (pub/'Hub.generated.txt').read_text(encoding='utf8')==source and ple._embedded(private/m['model'])==expect
                  and digest(private/m['model'])==m['model_sha256'],'C1 identity')
            ple._verify(private/f,*expect)
            e=read(private/f/'engine.json')
            check(e==read(pub/'engine.json'),'engine identity')
            logs,ticks=(read(private/f/(k+'.json')) for k in ('result','clock'))
            check(list(logs)==list(ticks)==expect[1],'panel order')
            chart=dict(attest(name),group=group,unionTicks=e['ticks'],lastS=e['last_s'],
                 engine=e['engine'],version=m['environment']['version'],scenarios=e['scenarios'])
            if group=='A':
                raw,clock=inputs.legacy_native(t)
                check(m['return_exact'] and raw==logs['RETURN'] and clock==ticks['RETURN'] and
                      canonical([raw,clock])==canonical([logs['RETURN'],ticks['RETURN']]),'legacy mismatch')
                chart.update(reproduced=True,legacyEvents=len(clock))
            charts.append(chart)
            for sc in p['scenarios']:
                k=sc['id']
                if k=='RETURN' or sc['panel']!=group:
                    continue
                t.note('independent event, packing, cycle, queue and clock audit '+k)
                result,staff,projection,trace[k]=box_verify.inspect(p,sc,logs[k],ticks[k])
                summary[k]=result
                support[k]=dict(staff=staff,projection=projection)
        check(list(summary)==[s['id'] for s in p['scenarios'][1:]],'panel coverage')
        used=sum(x['elapsedSeconds'] for x in panel_history(receipt['run']))
        elapsed=sum(x['seconds'] for x in charts)
        check(elapsed+rc['beforeS']<=used+.001 and used<=rc['budget']['allNativeS'],'shared budget')
        t.m.update(input_run=receipt['run'],panels=[a,b],protocol_sha256=rc['lock'])
        dump(t.private/'ownership.json',support,True)
        dump(t.private/'cycles.json',trace,True)
        dump(t.out/'checks.json',summary)
        dump(t.out/'receipt.json',dict(inputs=receipt,panels=charts,seconds=elapsed,originalPlusRetestS=used,
            controlExact=True,correction='C1',fault=rc['fault'],cases=len(summary),
            totalOps=sum(x['leases']['opsN'] for x in summary.values()),
            totalLocks=sum(x['leases']['lockN'] for x in summary.values()),
            totalCycles=sum(x['cycles']['cycles'] for x in summary.values()),
            release=False,optimization=False,scope='Replacement after loose-box clause failure. Original controls retained.'))
        t.note('C1 verified against unchanged controls and per-box service requirements')


if __name__=='__main__':
    {'preflight':preflight,'retry':retry,'verify':verify}[sys.argv[1]](*sys.argv[2:])
