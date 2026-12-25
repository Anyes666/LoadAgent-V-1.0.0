#!/usr/bin/env python3
"""Post-pilot stronger necessary conditions. Place beside loadagent_geo_decision.py.
Run: python3 loadagent_geo_upper.py
Fixed fresh synthetic test seeds 20261217/18, n=5000. See base script for all assumptions.
"""
import loadagent_geo_decision as lab
from collections import Counter

def bound(p,g):
    # Discard vertices with no compatible partner, then choose independent subsets S.
    # A pair uses an outside pallet; if it involves S, that outside pallet must be
    # a distinct neighbor. Thus #pairs <= min(|outside|, (|outside| + |N(S)|)//2).
    need=len(p)-lab.SLOTS
    live=[i for i,x in enumerate(g) if x]
    if len(live)//2<need: return 'isolated'
    # Above-half-height pallets cannot be paired together. Neither can two pallets
    # that both weigh >x and are rated to support <=x, for any chosen threshold x.
    sets=[('height',[i for i in live if 2*p[i][0]>lab.HEIGHT])]
    sets += [('strength',[i for i in live if p[i][1]>x and p[i][2]<=x])
             for x in (0,350,450)]
    # Construct a maximal pairwise-incompatible set deterministically.
    block=0; chosen=[]
    for i in sorted(live,key=lambda j:g[j].bit_count()):
        if not (block>>i)&1:
            chosen.append(i); block|=g[i]
    sets.append(('greedy',chosen))
    for name,ids in sets:
        outside=len(live)-len(ids)
        nbr=0
        for i in ids: nbr |= g[i]
        assert all(not ((nbr>>i)&1) for i in ids)
        if min(outside,(outside+nbr.bit_count())//2)<need: return name
    return None

def compare(seed):
    lab.SEED=seed
    stats=Counter()
    results={name:[0,0,0,0] for name in ('cheap','cheap+8','bound','bound+8','full')}
    for i,a,p,t in lab.generate():
        vw,direct,tests=lab.decide(p)
        status,nodes=tests[8]
        reason=bound(p,lab.graph(p)) if direct else None
        safe=direct and reason is None
        fit=lab.dock_oracle(p) is not None
        assert (safe and status!='no') or not fit
        stats['cheap_pass']+=direct
        stats['bound_pass']+=safe
        stats['fit']+=fit
        if reason: stats['reject_'+reason]+=1
        if safe: stats[status]+=1
        if direct: stats['nodes_old']+=nodes
        if safe: stats['nodes_new']+=nodes
        for name,wait in zip(results,(direct,direct and status!='no',safe,safe and status!='no',fit)):
            results[name]=[x+y for x,y in zip(results[name],lab.bill(wait,fit,t))]
    print('seed, n:',seed,lab.N,dict(stats))
    for name,row in results.items(): print(name,'trips,delay,late,cost',*row)
if __name__=='__main__':
    compare(20261213)
    compare(20261217)
