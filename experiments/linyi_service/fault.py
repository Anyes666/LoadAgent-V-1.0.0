"""Check the original clause '逐箱装入' independently of the accepted column ledger."""
from collections import Counter
import sys
from .archive import Run,read,dump,check,attest,DESIGN


def counts(arm):
    hand=Counter((who,act) for who,act,*_ in arm['ops'] if act in ('POSITION','PRESENT','LOAD'))
    report=Counter(trips=0,actualLoads=0,requiredLoads=0,missing=0,affectedTrips=0,
                   multiUnits=0,multiPieces=0,boxes=0,columns=0,affectedScreened=0)
    affected=set()
    for v in arm['trips']:
        n=[hand.pop((v['id'],op),0) for op in ('POSITION','PRESENT','LOAD')]
        check(len(set(n))==1,'incomplete step chain')
        loose=[arm['units'][x] for x in v['units'] if arm['units'][x]['carrier']=='LOOSE']
        many=[x for x in loose if x['pieces']>1]
        pieces=sum(z['pieces'] for z in loose)
        need=len(v['units'])+pieces-len(loose)
        check(n[0] in (len(v['units']),need),'unsupported partial operation')
        affected.update(u['id'].split('.')[0] for u in many)
        report.update(trips=1,actualLoads=n[0],requiredLoads=need,missing=need-n[0],
           affectedTrips=int(n[0]<need),multiUnits=len(many),multiPieces=sum(z['pieces'] for z in many),
           boxes=pieces,columns=len(loose),affectedScreened=int(n[0]<need and v['timeS'] and v['projection']['centered']))
    check(not hand,'unassigned inbound operations')
    return dict(report,ordersWithMultiple=len(affected),status='FAIL' if report['missing'] else 'PASS')


def main(review):
    with Run('fault','fault '+review,['fault.py'],dict(topic='separate handling of each unpalletized box')) as t:
        _,v,m=t.source(review,'review',['study.json','result.json'])
        book=read(v/'study.json')
        cases={k:counts(arm) for k,arm in book['arms'].items()}
        superseded={}
        for k,panel in zip('AB',m['panels'],strict=True):
            _,_,execution=t.source(panel,'native',['panel.json','Hub.generated.txt'])
            ids=[sc for sc in execution['scenarios'] if sc!='RETURN']
            missing=sum(cases[x]['missing'] for x in ids)
            check(execution['group']==k and missing>0,'only panels with actual clause failure can be retried')
            superseded[k]=dict(parent=panel,reason='COLUMN_INSTEAD_OF_BOX',missing=missing,receipt=attest(panel),
                               scenarios=execution['scenarios'],scientificAcceptance='FAIL')
        check(len(superseded)==DESIGN['budget']['rawRuns'],'unexpected panel count')
        t.m.update(input_run=m['input_run'],review=review,verified=m['verified'],panels=m['panels'])
        dump(t.out/'defect.json',dict(originalTechnicalChecks='PASS',originalClause='FAIL',
             decision='WITHDRAW_FROM_TIME_AND_OPERATION_CLAIMS',cases=cases,panels=superseded))
        t.note('validated the discrepancy, old results retained and withdrawn from business interpretation')


if __name__=='__main__':
    main(*sys.argv[1:])
