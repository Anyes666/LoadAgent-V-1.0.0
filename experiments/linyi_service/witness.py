"""Read-only checks over sealed PLE results. No new simulations."""
import sys
from experiments.linyi_warehouse import ple
from . import native, inputs, physics, cargo, unit_check
from .archive import (Run, WH, OPS, ROOT, HERE, DESIGN, STUDY, parent, attest, check, digest, read, dump,canonical)


def recover(t,lock_hash):
    lock=read(t.pin('study',native.LOCK_FILE,lock_hash,'pre-registered'))
    t.pin('study_protocol',STUDY/'inputs/protocol.json',lock['protocol'],'pre-registered')
    name=lock['inputs'];receipt=attest(name)
    root,private,m=t.source(name,'inputs',['inputs.json','profiles.json','keys.json','roads.json','origin.json',
                           'summary.json','income.json','historical.json','clues.json'])
    check(receipt['sha256']==lock['inputManifest'] and digest(private/'inputs.json')==lock['payload']
          and lock['design']==t.m['design'] and lock['contract']==t.m['protocol'],'frozen files')
    for i,(k,h) in enumerate(sorted(lock['sources'].items())):
        t.pin('frozen_'+str(i),ROOT/k,h,'pre-run source')
    check(all(m['data_hash']['inc_'+k]==m['data_hash']['hist_'+k] for k in ('F09','F10','F11'))
          and m['data_hash']['sem_f11']==m['data_hash']['hist_F11'],'workbooks')
    p=read(private/'inputs.json')
    check(canonical(p)==m['inputIdentity'] and p['day']==DESIGN['day'] and p['warehouse']==DESIGN['warehouse']
          and p['scenarios']==inputs.panels() and p['params']['deadlineS']==172800,'payload identity')
    _,old,_=t.previous('inputs',['payload.json','fees.json','roads.json'])
    prev=read(old/'payload.json');cash=read(old/'fees.json')
    check(p['legacy']['variants']['return']==prev['variants']['return'] and p['params']==prev['params']
          and p['vehicle']==prev['vehicles'][DESIGN['warehouse']['vehicle']] and p['flow']==prev['design']['flow']
          and read(old/'roads.json')==read(private/'roads.json'),'upstream identity')
    keys=read(private/'keys.json');profile=read(private/'profiles.json')
    totals=read(root/'summary.json')['branches']
    for branch,bills in p['variants'].items():
        pieces=0
        for b,source in zip(bills,prev['variants']['return'],strict=True):
            k=b['id'];q=keys[k]
            generated,meta=cargo.version(source,q,q['ref'],q['side'],branch,p['vehicle'])
            check(generated==b and meta==profile[branch].get(k) and q['fees']==cash[k],'reconstruction')
            info=unit_check.check_bill(b,p['vehicle'],DESIGN['carrier'])
            if b['kind']=='NEW':
                check(all(u['articleMm'][0]==(2 if branch=='stretch' else 1)*u['articleMm'][1]
                          for u in b['units']),'piece assumption')
            pieces+=info['checkedPieces']
        check(pieces==totals[branch]['unresolved']['admit']['pieces']
              and cargo.tally(bills)==totals[branch]['full'],'independent grid totals')
    return receipt,p


def panel(t,receipt,name,group,p,lock_hash):
    _,_,m=parent(name,'native')
    proof=attest(name)
    f=m['native']
    pub,private,m=t.source(name,'native',['Hub.generated.txt','engine.json','panel.json',m['model'],
          *[f+'/'+key for key in ['engine.json','result.json','clock.json','complete.txt']]])
    expect=native.old.identity(native.subset(p,group))
    check(m['group']==group and m['input_run']==receipt['run'] and m['lock']==lock_hash and
          (pub/'Hub.generated.txt').read_text(encoding='utf8')==native.compile_source() and
          ple._embedded(private/m['model'])==expect and digest(private/m['model'])==m['model_sha256'],'compiled identity')
    ple._verify(private/f,*expect)
    engine=read(private/f/'engine.json')
    check(read(pub/'engine.json')==engine and m['nativeAttempted'],'engine receipt')
    logs,ticks=(read(private/f/(label+'.json')) for label in ('result','clock'))
    check(list(logs)==list(ticks)==expect[1],'presence')
    proof.update(group=group,unionTicks=engine['ticks'],lastS=engine['last_s'],
                 engine=engine['engine'],version=m['environment']['version'],scenarios=engine['scenarios'])
    if group=='A':
        raw,clock=inputs.legacy_native(t)
        check(m['return_exact'] and raw==logs['RETURN'] and clock==ticks['RETURN'] and
            canonical([raw,clock])==canonical([logs['RETURN'],ticks['RETURN']]),'legacy reproduction')
        proof.update(reproduced=True,legacyEvents=len(clock))
    return proof,logs,ticks


def main(a,b,lock_hash):
    files=[*native.FILES,'witness.py','physics.py','timeline.py','capacity_check.py',
           'lease_check.py','motion_check.py','calendar_check.py',OPS/'intake_audit.py']
    with Run('verify','witness '+' '.join([a,b,lock_hash]),files,dict(native=[a,b])) as t:
        t.note('match declarations, prices, recipe, grid and original quantities')
        receipt,p=recover(t,lock_hash)
        charts=[];summary={};support={}
        for group,name in zip('AB',(a,b),strict=True):
            t.note('verify engine and clock '+group)
            chart,logs,ticks=panel(t,receipt,name,group,p,lock_hash)
            charts.append(chart)
            for sc in p['scenarios']:
                k=sc['id']
                if k=='RETURN' or sc['panel']!=group:
                    continue
                t.note('independent custody checks '+k)
                result,staff,projection=physics.inspect(p,sc,logs[k],ticks[k])
                summary[k]=result
                support[k]=dict(staff=staff,projection=projection)
        check(list(summary)==[s['id'] for s in p['scenarios'][1:]],'case loss')
        elapsed=sum(x['seconds'] for x in charts)
        check(elapsed<=DESIGN['budget']['allNativeS'],'simulation time')
        t.m.update(input_run=receipt['run'],panels=[a,b],protocol_sha256=lock_hash)
        dump(t.private/'ownership.json',support,True)
        dump(t.out/'checks.json',summary)
        dump(t.out/'receipt.json',dict(inputs=receipt,panels=charts,seconds=elapsed,controlExact=True,
            cases=len(summary),totalOps=sum(x['leases']['opsN'] for x in summary.values()),
            totalLocks=sum(x['leases']['lockN'] for x in summary.values()),
            release=False,optimization=False,scope='Independent event checks on eight conditions plus exact prior control.'))
        t.note('closed physical ledgers')


if __name__=='__main__':
    main(*sys.argv[1:])
