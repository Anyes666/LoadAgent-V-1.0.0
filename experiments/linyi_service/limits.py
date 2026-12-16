"""Retrospective stock and time diagnostics with unchanged scenarios."""
from collections import Counter
import sys
from .archive import Run, read, dump, attest, check
from .capacity_bound import bound


def main(name):
    with Run('limits','limits '+name,['limits.py','capacity_bound.py']) as t:
        dp,_,m=t.source(name,'diagnose',['recount.json','cargo.json','freight.json','purchase.json'])
        rp,v,_=t.source(m['review'],'review',['study.json','matched.json','summary.json'])
        check(attest(m['review'])==read(dp/'recount.json')['verifiedReview'],'review')
        _,iv,_=t.source(m['input_run'],'inputs',['inputs.json','summary.json'])
        t.m.update(diagnosed=name,review=m['review'],verified=m['verified'],inputs_run=m['input_run'])
        study=read(v/'study.json')
        p=read(iv/'inputs.json')
        t.note('disjoint stock pools and per-family necessary bounds')
        out={}
        for k,a in study['arms'].items():
            limits=bound(a,p['params'],p['warehouse'])
            for x in ['A','S']:
                check(limits[x]['observedLate']==a['summary']['shipped']-a['summary']['onTime'+x],'timing')
            out[k]=limits
        dump(t.out/'limits.json',out)
        t.note('no scheduling performed')


if __name__=='__main__':
    main(*sys.argv[1:])
