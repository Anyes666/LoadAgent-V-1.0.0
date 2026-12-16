"""One pass over already reviewed native traces; no policy search or background services."""
from collections import Counter
import sys
from .archive import Run,parent,attest,digest,check,dump,read,WH,HERE,STUDY,REV,DESIGN,canonical
from . import ledger,accounts


def comparison(subject,control):
    before={r['id']:r for r in control['orders']}
    after={r['id']:r for r in subject['orders']}
    check(before.keys()==after.keys() and len(after)==1399,'matched records')
    def dep(x):
        return {k for k,r in x.items() if r['exit'] is not None}
    base,trial=dep(before),dep(after)
    same=sorted(trial&base)
    def compare(column):
        u=[after[k][column]-before[k][column] for k in same]
        return dict(delta=ledger.stats(u),shorter=sum(x<0 for x in u),unchanged=u.count(0),longer=sum(x>0 for x in u))
    def ontime(field):
        return dict(lost=sum(before[k][field] and not after[k][field] for k in same),
                    gained=sum(after[k][field] and not before[k][field] for k in same))
    result=dict(vs=control['id'],both=len(same),added=len(trial-base),removed=len(base-trial),
                neither=len(after)-len(trial|base),leadS=compare('leadS'),leadA=compare('leadA'),timeS=ontime('timeS'),
                timeA=ontime('timeA'),sameOrders=subject['orders']==control['orders'],sameTrips=subject['trips']==control['trips'],
                sameOperations=subject['ops']==control['ops'],sameStock=subject['stock']==control['stock'])
    if subject['id'] in ('SEPARATE','TWELVE','BUFFER'):
        check(base==trial and subject['units']==control['units'],'comparison contents changed')
    return result


def aggregate(t,name):
    proof=attest(name)
    vroot,vc,m=t.source(name,'verify',['receipt.json','ownership.json','checks.json'])
    t.m.update(input_run=m['input_run'],verified=name,panels=m['panels'])
    checks=read(vroot/'checks.json');receipt=read(vroot/'receipt.json');ownership=read(vc/'ownership.json')
    t.note('attest independent verification and day')
    ip,v,_=t.source(m['input_run'],'inputs',['inputs.json','keys.json','roads.json','summary.json','historical.json',
                         'income.json','clues.json','profiles.json'])
    check(receipt['inputs']['sha256']==attest(m['input_run'])['sha256'] and receipt['controlExact'],'verification parent')
    check(digest(t.pin('protocol',STUDY/'inputs/frozen.json'))==m['protocol_sha256'],'pre-simulation lock')
    p=read(v/'inputs.json');items=read(v/'keys.json');roads=read(v/'roads.json')
    charges=accounts.rate_cases(read(ip/'historical.json'))
    tail=read(WH/'scenario.json')['downstream']
    logs={}
    for panel,item in zip(m['panels'],receipt['panels'],strict=True):
        check(attest(panel)['sha256']==item['sha256'],'native parent')
        rel=parent(panel,'native')[2]['native']+'/result.json'
        _,ctrl,_=t.source(panel,'native',[rel])
        logs.update(read(ctrl/rel))
    original,private,_=t.previous('audit',['summaries.json','RETURN.json'])
    summary=read(original/'summaries.json')['RETURN']
    legacy=dict(n=summary['n'],shipped=summary['shipped'],trips=summary['trips'],
                onTimeS=summary['deadline']['S']['onTime'],onTimeA=summary['deadline']['A']['onTime'])
    check(summary['trips']==len(logs['RETURN']['trips']) and summary['n']==len(logs['RETURN']['orders']),'prior counts')
    old=read(private/'RETURN.json')['orders']
    old=[dict(r,timeA=r['onTimeA'],timeS=r['onTimeS']) for r in old]
    before=dict(id='RETURN',orders=old,trips=[],ops=[],stock=[])
    reports={};arms={};changes={}
    for sc in p['scenarios'][1:]:
        k=sc['id']
        t.note('ticket, service and settlement accounts '+k)
        arm,r,details=ledger.build(p,sc,logs[k],checks[k],ownership[k],items,roads,tail,charges)
        control=sc['control']
        changes[k]=comparison(arm,before if control=='RETURN' else arms[control])
        if control=='RETURN':
            for field in ('sameOrders','sameTrips','sameOperations','sameStock'):
                changes[k][field]=None
        dump(t.private/(k+'.json'),details,True)
        arms[k]=arm;reports[k]=r
    check(len(arms)==8 and all(r['base']['n']==1399 for r in reports.values()),'cases')
    boundary=dict(physicalCertification=None,actualProfitKnown=False,actualPenaltiesKnown=False,
        rates=charges,release=False,optimization=False,coveredRecords=1399,unresolved=817,
        primary=dict(arm='CHECK',mode='netFreightFen',owner='A',quote='mid',clock='scanStart',
                     allBills=1399,goalFen=DESIGN['pricing']['goalFen']))
    cell=reports['CHECK']['finance']['netFreightFen']['A']['mid']
    boundary.update(numerator=cell['jointBills'],qualifiedTrips=cell['jointTrips'],
                    completeCoverage=cell['jointBills']==1399,
                    fullBusinessBaseline='NOT_ESTABLISHED' if cell['jointBills']!=1399 else 'CONDITIONAL',
                    recommendation='NO_OPTIMIZATION')
    clipped={k:{a:x for a,x in i.items() if a!='fees'} for k,i in items.items()}
    data=dict(version=REV,quotes=charges,arms=arms,items=clipped,vehicle=p['vehicle'],receipt=receipt,legacy=legacy)
    dump(t.private/'study.json',data,True)
    dump(t.out/'summary.json',reports)
    dump(t.out/'matched.json',changes)
    dump(t.out/'result.json',dict(verification=proof,boundary=boundary,legacy=legacy))
    t.m.update(controlled_sha256=digest(t.private/'study.json'),verifiedIdentity=proof['sha256'])
    t.note('checked both operator roles, both revenue proxies, four price levels')


def main(name):
    deps=['review.py','ledger.py','accounts.py','frontier.py','strip.py','settlement.py','delays.py','cargo.py',
           WH/'scenario.json']
    with Run('review','review '+name,deps,dict(physical=name)) as t:
        aggregate(t,name)


if __name__=='__main__':
    main(*sys.argv[1:])
