"""Post-run diagnostics. The fixed C1 operating result and pricing table are never modified."""
from collections import Counter,defaultdict
import sys
from .archive import Run,read,dump,check,attest,WH,OPS,ROOT
from . import observed_scale,relaxation,certificate,fault,custody,ledger


def timing(a):
    operations=defaultdict(list)
    for _,name,queued,start,end,assets in a['ops']:
        operations[name].append((end-start,start-queued,tuple(x.split('.')[0] for x in assets)))
    return {k:dict(n=len(rows),min=min(r[0] for r in rows),max=max(r[0] for r in rows),
             total=sum(r[0] for r in rows),queues=sum(r[1] for r in rows),
             resources=sorted(set(' '.join(r[2]) or 'CLOCK' for r in rows))) for k,rows in sorted(operations.items())}


def change(before,after):
    prior={k['id']:k for k in before['orders']}
    sent=[r for r in after['orders'] if r['trip']]
    check(len(prior)==len(after['orders'])==1399 and before['units']==after['units'],'comparison cohort')
    for b in after['orders']:
        check(all(prior[b['id']][name]==b[name] for name in ('pieces','weightG','declaredMm3','kind','side',
            'unitIds','freightFen','netFreightFen','lane','stop','scan','hard','generic')),'upstream change')
    def delta(col):
        d=[b[col]-prior[b['id']][col] for b in sent]
        return dict(n=len(d),earlier=sum(t<0 for t in d),same=d.count(0),later=sum(t>0 for t in d),min=min(d),max=max(d))
    def shifts(flag):
        return dict(before=sum(prior[b['id']][flag] for b in sent),after=sum(b[flag] for b in sent),
            lost=sum(prior[b['id']][flag] and not b[flag] for b in sent),
            gained=sum(not prior[b['id']][flag] and b[flag] for b in sent))
    def fleet(side):
        return {t['id']:t['placements'] for t in side['trips']}
    def ok(side):
        return sum(len(t['orders']) for t in side['trips'] if t['timeS'] and t['projection']['centered'])
    return dict(identicalPlaces=fleet(before)==fleet(after),sameStock=before['stock']==after['stock'],
        removedAcceptance=fault.counts(before),replacement=fault.counts(after),
        scan=delta('scanStart'),ready=delta('ready'),exit=delta('exit'),scanTimely=shifts('timeS'),arrivalTimely=shifts('timeA'),
        eligibleBefore=ok(before),eligibleAfter=ok(after),dForkS=after['roles']['FORK']['serviceS']-before['roles']['FORK']['serviceS'],
        dDirectS=after['summary']['staffS']-before['summary']['staffS'])


def measures(arm,book):
    truck=book['vehicle']
    b=arm['summary']
    sent=[o for o in arm['orders'] if o['trip']]
    n=len(arm['trips'])
    units=arm['units']
    check(sum(t['areaMm2'] for t in arm['trips'])==b['areaMm2'],'area sum')
    directed={t['id'] for t in arm['trips'] if t['timeS'] and t['projection']['centered']}
    g=[o for o in sent if book['items'][o['id']]['oldReason']=='UNRESOLVED']
    check(len(g)==b['newN'] and len(sent)==b['shipped'],'eligible quantities')
    body=truck['mm'][0]*truck['mm'][1]
    available=(truck['mm'][0]-300)*(truck['door_mm'][0]-100)
    load=dict(areaUsedInBody=b['areaMm2']/(body*n),areaOfAdmission=b['areaMm2']/(available*n),
              envelope=b['outerMm3']/(truck['limit_mm3']*n),declared=b['declaredMm3']/(truck['limit_mm3']*n),
              netMass=(b['grossG']-b['tareG'])/(truck['payload_g']*n),payload=b['grossG']/(truck['payload_g']*n))
    check(all(0<f<=1 for f in load.values()),'load proportions')
    nt=Counter()
    for o in g:
        category=units[o['unitIds'][0]]['carrier']
        check(o['kind']=='NEW' and category in ('TOTE','SKID','LOOSE'),'817 scope')
        nt.update(bills=1,ownScan=int(o['timeS']),ownArrival=int(o['timeA']),
                qualifiedTimeAndProjection=int(o['trip'] in directed))
    family=Counter(units[o['unitIds'][0]]['carrier'] for o in sent if not o['timeS'])
    active=[t for t in arm['trips'] if t['timeS']]
    check(sum(family.values())==b['shipped']-b['onTimeS'],'lateness')
    return dict(ratios=load,pieces=sum(o['pieces'] for o in sent),qualifying817=dict(nt),lateFamily=family,
                partners=Counter('mixed' if v['mixed'] else ('A' if v['account']['A'] else 'B') for v in arm['trips']),
                nSelfTimelyOnMixedTimeTrips=b['onTimeS']-sum(len(t['orders']) for t in active),
                waits={name:ledger.stats(v[name] for v in arm['trips'])
                for name in ('gateQueueS','dockQueueS','loadingS','truckWaitS','cargoWaitS')},
                lastS=arm['last'])


def main(limits):
    deps=['evidence.py','relaxation.py','certificate.py','custody.py','lease_check.py','observed_scale.py','history.py',
          'historical_check.py','fault.py','recount.py','ledger.py','delays.py','accounts.py','frontier.py','strip.py',
          'settlement.py','cargo.py',WH/'money.py',WH/'road.py',OPS/'income.py']
    with Run('evidence','evidence '+limits,deps,dict(stage='post-hoc only',control='C1')) as t:
        _,_,m=t.source(limits,'limits',['limits.json'])
        dp,_,dm=t.source(m['diagnosed'],'diagnose',['recount.json','historical.json','purchase.json'])
        rp,v,rm=t.source(m['review'],'review',['study.json','summary.json','result.json','matched.json'])
        ip,iv,im=t.source(m['inputs_run'],'inputs',['keys.json','inputs.json','income.json','summary.json'])
        vp,_,vm=t.source(m['verified'],'verify',['receipt.json','checks.json'])
        check(rm['input_run']==m['inputs_run'] and dm['review']==m['review'] and vm['correction']=='C1'
            and rm['verified']==m['verified'] and read(dp/'recount.json')['verifiedReview']==attest(m['review']),
            'study identity')
        fp,_,fm=t.source(vm['originalFault'],'fault',['defect.json'])
        _,old,_=t.source(fm['review'],'review',['study.json','summary.json'])
        t.m.update(limits=limits,verified=m['verified'],diagnosed=m['diagnosed'],inputs_run=m['inputs_run'],
                     review=m['review'],fault=vm['originalFault'],panels=rm['panels'],withdrawn=fm['review'])
        book=read(v/'study.json');prior=read(old/'study.json')
        check(book['receipt']==read(vp/'receipt.json') and book['receipt']['correction']=='C1','correction provenance')
        a=book['arms']['CHECK'];p=read(iv/'inputs.json')
        data=read(iv/'keys.json');vehicle=book['vehicle']
        t.note('cutoff-qualified vehicle batch size and price evidence')
        scale=observed_scale.analyze(t.pin,p['legacy']['variants']['return'],a,vehicle)
        for source in ('F09','F10'):
            check(t.m['data_hash']['scale_'+source]==im['data_hash']['inc_'+source],'observed batch source')
        check(scale['history']['prior_priced']['three_pass']==read(dp/'historical.json')['groups']['prior']['all_three']['all_pass'],
              'independent margin flags')
        dump(t.out/'scales.json',scale)
        t.note('time censoring, cross-check handoff at each cut, operation queue and occupancy')
        changes={};metrics={};cuts={};ops={}
        defect=read(fp/'defect.json')['cases']
        for k,arm in book['arms'].items():
            shifts=changes[k]=change(prior['arms'][k],arm)
            check(shifts['removedAcceptance']==defect[k] and shifts['replacement']['status']=='PASS','repair coverage')
            metrics[k]=measures(arm,book)
            ops[k]=timing(arm)
            cuts[k]=custody.analyze(arm)
        dump(t.out/'effects.json',changes)
        dump(t.out/'metrics.json',metrics)
        dump(t.out/'snapshots.json',cuts)
        dump(t.out/'work.json',ops)
        t.note('revenue, floor space, partial coverage and whole-group tests')
        rows=relaxation.records(a,data)
        bounds,groups=relaxation.bound(rows,vehicle,book['quotes'])
        fields=relaxation.compatibility(a,bounds,data)
        cert=certificate.audit(a,rows,vehicle,book['quotes'])
        check(cert['verified']['sentBills']==a['summary']['shipped'] and
              cert['verified']['heldBills']==a['summary']['transferred'],'coverage in certificate')
        dump(t.out/'fields.json',fields)
        dump(t.out/'relaxed.json',bounds)
        dump(t.private/'groups.json',groups,True)
        dump(t.out/'certificate.json',cert)
        t.note('bounds only, no fitting, search or additional revenue')


if __name__=='__main__':
    main(*sys.argv[1:])
