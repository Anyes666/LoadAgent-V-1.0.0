"""Prepare an alias-only offline review package. Per-order content stays in CONTROL."""
import sys
from .archive import Run, check, read, dump, parent, attest_run, DESIGN, canonical, ROOT
from .diagnostics import derive, remeasure


def inputs(t,review):
    a,k,info=parent(review,'audit')
    ids=[q[0] for q in DESIGN['arms']]
    att=attest_run(review)
    t.source(review,'audit',['receipt.json','scope.json','summaries.json','resources.json','matched.json','checks.json',
                               *[key+'.json' for key in ids]])
    evidence=read(a/'receipt.json')
    inp,ctrl,im=t.source(info['input_run'],'inputs',['payload.json','fees.json','frame_ledger.json','bounds.json',
                                                     'reconciliation.json','geometry.json','inputs.json'])
    check(attest_run(im['run_id'])==evidence['inputs'] and evidence['controlExact'] and
          evidence['gates']['dispatch']=='BLOCKED' and evidence['gates']['optimization']=='NOT_RUN','scope')
    logs={}
    for record in evidence['panels']:
        n=record['run']
        check(attest_run(n)==record,'post-run identity')
        _,_,m=parent(n,'native')
        rel=m['native']+'/result.json'
        _,p,_=t.source(n,'native',[rel,'engine.json'])
        logs.update(read(p/rel))
    check(list(logs)==ids,'post-run arms')
    return att,evidence,a,k,inp,ctrl,logs


def app_payload(t,review):
    att,evidence,p,ctl,inp,ctrl,logs=inputs(t,review)
    t.m.update(audit_run=review,input_run=evidence['inputs']['run'],panels=[p['run'] for p in evidence['panels']])
    data=read(ctrl/'payload.json')
    a=read(p/'summaries.json')
    matches=read(p/'matched.json')
    v=read(p/'checks.json')
    resources=read(p/'resources.json')
    prices=read(ctrl/'fees.json')
    frames=read(ctrl/'frame_ledger.json')
    _,original,_=t.legacy('input',['fixture_profiles.json'])
    static=remeasure(data,frames,read(original/'fixture_profiles.json'))
    dump(t.out/'remeasure.json',static)
    scope=read(p/'scope.json')
    diag={}
    arms={}
    for sc in data['scenarios']:
        key=sc['id']
        led=read(ctl/(key+'.json'))
        x,z=derive(sc,data,led,frames,prices)
        diag[key]=x
        dump(t.private/(key+'-bounds.json'),z,True)
        check(x['clocks']['n']==a[key]['changedByClock'],'time identity')
        if key!='BASE':
            check(x['noReceiver']['waves']==v[key]['intake']['handoff']['slots'],'response windows')
        if x['mass']:
            check(x['mass']['ALL']['centralG']==a[key]['measures']['tareG'] and
                  x['mass']['ALL']['heavyCentral']==a[key]['aboveNet'],'weight sensitivity')
        raw=data['tickets'] if key=='BASE' else data['variants'][sc['branch']]
        units={u['id']:{k:u[k] for k in ('id','carrier','mm','pieces','netG','tareG','grossG','first','last',
                                           'declaredMm3','articleMm')} for b in raw for u in b['units']}
        raw_ops=logs[key]
        check(all(all(q[name]==old[name] for name in old) for book in ('orders','trips')
                  for q,old in zip(led[book],raw_ops[book],strict=True)),'source times differ')
        check(all(x['bounds'][outer][m]['maxAtZero']==a[key]['commercial']['oneSidedBounds'][m][inner]['tenableWithPooling']
                  for outer,inner in [('network','all'),('point','stop'),('family','family'),('mix','mix')]
                  for m in ('freightFen','netFreightFen')),'economic cross-check')
        # Remove non-display columns. Intervals are carried from native data, not simulated in the browser.
        fields=('id','kind','reason','risk','lane','stop','reentry','generic','scan','scanStart','inAt','inOut','holdArea',
                'decision','hold','zone','zoneAt','zoneOut','handed','reserved','ready','trip','exit','segments','pieces',
                'weightG','tareG','declaredMm3','freightFen','unitCount','leadA','leadS','onTimeS','onTimeA','reportedTicketFen')
        orders=[{field:q.get(field) for field in fields} for q in led['orders']]
        arms[key]=dict(sc=sc,summary=a[key],audit=v[key],pair=matches.get(key),diagnostics=x,units=units,
                       trips=led['trips'],orders=orders,ops=raw_ops['ops'],zones=led['zones'],
                       byRole=resources[key]['fullOperations']['byRole'],labor=resources[key]['fullOperations']['labor'],
                       scope=scope[key],locks=raw_ops['locks'],
                       stage=[row for row in raw_ops['locks'] if row[1].startswith('STAGE.')])
    t.note('static bounds tallied, no additional time simulation')
    dump(t.out/'diagnostics.json',diag)
    audit=read(inp/'reconciliation.json')
    history={k:audit['vehicles'][k] for k in ('n','priced','gross','freight')}
    history['matched']={k:audit['matched_destinations'][k] for k in ('n','priced','gross','freight')}
    check(audit['f11']['net']['exact']==len(data['tickets']),'net reconciliation')
    payload=dict(version=DESIGN['version'],day=DESIGN['day'],audit=att['sha256'],history=history,
                 receipt=evidence,arms=arms,production=False,release=False,optimization=False,
                 laborFenH=DESIGN['money']['laborIllustrationFenH'])
    dump(t.private/'app-data.json',payload,True)
    check(canonical(read(t.private/'app-data.json'))==canonical(payload),'readback')
    dump(t.out/'index.json',dict(audit=att,counts={k:{n:len(x[n]) for n in ('orders','trips','ops','stage','locks')}
                                                for k,x in arms.items()},historicalBridge=history))


if __name__=='__main__':
    review,=sys.argv[1:]
    with Run('readback','readback '+review,['readback.py','diagnostics.py','ledger.py','packing.py',
                     ROOT/'tests/test_linyi_operations_diagnostics.py'],dict(audit=review,simulation=False)) as t:
        app_payload(t,review)
