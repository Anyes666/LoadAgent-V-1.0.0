"""Distinguish the old reproduction from acceptance of LY-OPS-1.0 mechanisms."""
from .archive import check,DESIGN


def gate_per_arm(data,sc,result,summary,proof,orders):
    base=sc['id']=='BASE'
    new_mask={q['id'] for q in data['variants']['old'] if q['hard']}
    original={q['id'] for q in data['tickets']}
    byid={q['id']:q for q in orders}
    carried={i for trip in result['trips'] for i in trip['orders']}
    kept={q['id'] for q in orders if q['exit'] is None}
    handed={q['id'] for q in orders if q['handed'] is not None}
    legacy={q['id'] for q in data['tickets'] if q['flags']}
    replay_risk=carried & new_mask
    checked=proof['status']=='PASS'
    aligned=original==byid.keys() and len(original)==len(orders)
    current=not base
    checks={
        'input_identity':data['day']==DESIGN['day'] and sc['id']==result['id']==summary['id'] and aligned,
        'no_order_loss':aligned and not carried & kept and (carried|kept)==original and (base or kept==handed),
        'no_risk_release':not carried & legacy and (base or (not replay_risk and new_mask<=handed
                              and all(byid[i]['zone']=='ISO' for i in new_mask))),
        'conservation':checked and proof['units']==summary['units'] and
               sum(q['weightG'] for q in orders if q['exit'] is not None)==summary['measures']['netG']
               and sum(q['declaredMm3'] for q in orders if q['exit'] is not None)==summary['measures']['declaredMm3']
               and sum(q['pieces'] for q in orders if q['exit'] is not None)==summary['processedPieces'],
        'resource_exclusion':checked and len(result['locks'])==proof['locks'] and proof['capacity_peak']['STAGE']<=data['params']['stageCount'],
        'receipt_and_handoff_capacity':None if base else
             proof['intake']['status']==proof['admission']['status']=='PASS' and proof['intake']['handed']==len(handed)
             and all(all(v<=m for v,m in zip(i['peak'],i['cap'],strict=True)) for i in summary['areas'].values()),
        'whole_ticket':checked and len(carried)==sum(len(t['orders']) for t in result['trips'])
              and all(byid[i]['trip']==trip['id'] and byid[i]['stop']==trip['stop'] and byid[i]['exit']==trip['exit']
                      for trip in result['trips'] for i in trip['orders']),
        'clock_and_geometry':checked and summary['lastOperation']<=proof['last_s'] and proof['clock_ticks']>0
              and (base or proof['calendar']['status']=='PASS'),
        'margin_necessary_test_separate':sum(q['freightFen'] for q in orders if q['exit'] is not None)
              ==summary['commercial']['attached']['freightFen'] and summary['commercial']['actualMarginCoverage']==0
              and summary['commercial']['actualQuoteCoverage']==0 and summary['commercial']['actualPenaltyCoverage']==0
              and not {'fees','roads','money'}&data.keys(),
        'no_production_or_optimization':result['release'] is False and all(
              data[k] is False for k in ('production','optimization','realRelease')),
    }
    for name,value in checks.items():
        check(value is True or (base and name=='receipt_and_handoff_capacity' and value is None),
              'gate failed: '+sc['id']+' '+name)
    return dict(scope='LY-OPS-1.0' if current else 'LY-WH-1.0 BASE reproduction only',
                effectiveBranch=sc['branch'] if current else 'prior',
                gates={k:('NOT_APPLICABLE' if v is None else 'PASS') for k,v in checks.items()},
                assumedRiskExclusions=len(legacy if base else new_mask),currentRiskIfApplied=len(new_mask),
                departureConflictsUnderCurrentRule=len(replay_risk),currentRiskReview='FAIL' if replay_risk else 'PASS',
                overflowInLegacy=summary['untrackedOverflow'])


def report(protocol,reviews):
    check(set(reviews)=={x[0] for x in DESIGN['arms']},'missing review')
    expected=set(protocol['hard_gates'])
    all_new=[r for key,r in reviews.items() if key!='BASE']
    check(all(set(r['gates'])==expected for r in reviews.values()),'unimplemented gate')
    check(all(r['currentRiskReview']=='PASS' and all(value=='PASS' for value in r['gates'].values())
              for r in all_new),'new version rejected')
    result={}
    for k in sorted(expected):
        applicable=all(r['gates'][k]=='PASS' for r in reviews.values())
        consistent=k!='no_risk_release' or reviews['BASE']['currentRiskReview']=='PASS'
        result[k]='PASS' if applicable and consistent else 'LIMITED'
    return result
