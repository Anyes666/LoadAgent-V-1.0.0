"""Independent monetary replication and exploratory diagnostics. This stage never schedules a truck."""
from collections import Counter,defaultdict
import sys
from .archive import Run, WH, OPS, DESIGN, check, read, dump, attest
from . import recount, historical_check, purchase, ledger


def cargo_gates(arm,items):
    def path(o):
        return arm['units'][o['unitIds'][0]]['carrier'] if o['unitIds'] else o['reason']
    sample=[o for o in arm['orders'] if items[o['id']]['oldReason']=='UNRESOLVED']
    check(len(sample)==817,'cargo coverage')
    cells=defaultdict(Counter)
    carriers=defaultdict(Counter)
    for o in sample:
        i=items[o['id']];tag=path(o)
        cells[i['group']][tag]+=1
        if o['kind']!='NEW':
            continue
        obs=carriers[tag]
        obs.update(bills=1,units=len(o['unitIds']),pieces=o['pieces'],massG=o['weightG'],
                   volumeMm3=o['declaredMm3'],tareG=o['tareG'],heavier=int(o['tareG']>o['weightG']),
                   timeA=int(o['timeA']),timeS=int(o['timeS']))
    all_forms=[o for o in arm['orders'] if o['kind']=='FORM']
    held=[o for o in sample if o['kind']=='HOLD']
    return dict(decision=Counter(path(o) for o in sample),matrix=dict(cells),carriers=dict(carriers),
               held=dict(bills=len(held),weightG=sum(o['weightG'] for o in held),pieces=sum(o['pieces'] for o in held),
                         volumeMm3=sum(o['declaredMm3'] for o in held)),
               oldAdmitted=Counter(o['kind'] for o in arm['orders'] if o['kind'] in ('AUTO','FORM')),
               oldForms=dict(n=len(all_forms),weightG=sum(o['weightG'] for o in all_forms),
                   tareG=sum(o['tareG'] for o in all_forms),heavier=sum(o['tareG']>o['weightG'] for o in all_forms)),
               heldPreviouslyShipped=Counter(o['reason'] for o in arm['orders']
                if not o['unitIds'] and items[o['id']]['oldKind']!='HOLD'))


def strength(arm,details):
    fleet=arm['trips']
    summary={}
    for mode in purchase.MODES:
        receipts=[sum(v['account'][x][mode] for x in ('A','B') if v['account'][x]) for v in fleet]
        sumtiers=defaultdict(Counter)
        for slot,record in enumerate(fleet):
            for owner in ('A','B'):
                by=details['quotes'][mode][owner]['zero'][record['id']]
                sumtiers[owner].update(noPaymentEnough=by['feasible'],zeroAndTimely=by['feasible'] and record['timeS'],
                        gapAtZeroFen=by['additionalFen'])
        summary[mode]=dict(perTrip=ledger.stats(receipts),unadjustedAtTarget=sum(a>=300000 for a in receipts),
                           ceilings=dict(sumtiers))
    return summary


def main(review):
    deps=['diagnostics.py','recount.py','purchase.py','historical_check.py','history.py','ledger.py',
          'accounts.py','frontier.py','settlement.py','strip.py','delays.py','cargo.py',WH/'money.py',WH/'road.py',
          OPS/'income.py']
    with Run('diagnose','diagnostics '+review,deps,dict(evaluation='post-hoc, no engine run')) as t:
        proof=attest(review)
        rp,rv,m=t.source(review,'review',['result.json','summary.json','study.json','matched.json',
                         *[s[0]+'.json' for s in DESIGN['scenarios'][1:]]])
        _,iv,_=t.source(m['input_run'],'inputs',['keys.json','inputs.json','historical.json'])
        t.m.update(review=review,verified=m['verified'],input_run=m['input_run'])
        book=read(rv/'study.json');items=read(iv/'keys.json')
        p=read(iv/'inputs.json');summaries=read(rp/'summary.json')
        t.note('independent historical batch and vehicle size check')
        margins,controlled=historical_check.dual_proxy(t.pin,p['legacy']['variants']['return'],p['vehicle'])
        dump(t.out/'historical.json',margins)
        dump(t.private/'batch_evidence.json',controlled,True)
        stats={};power={};diagnostics={};recomputed={}
        for name,arm in book['arms'].items():
            t.note('recount and test buyer exposure '+name)
            details=read(rv/(name+'.json'))
            recomputed[name]=recount.audit_case(arm,items,details,summaries[name],book['quotes'])
            stats[name]=cargo_gates(arm,items)
            power[name]=strength(arm,details)
            result,data=purchase.audit(arm,p['vehicle'],book['quotes'])
            diagnostics[name]=result
            dump(t.private/(name+'.json'),data,True)
        check(len(recomputed)==8 and len(stats)==8,'coverage')
        dump(t.out/'recount.json',dict(verifiedReview=proof,arms=recomputed))
        dump(t.out/'freight.json',power)
        dump(t.out/'cargo.json',stats)
        dump(t.out/'purchase.json',diagnostics)
        t.note('independent monetary replication complete')


if __name__=='__main__':
    main(*sys.argv[1:])
