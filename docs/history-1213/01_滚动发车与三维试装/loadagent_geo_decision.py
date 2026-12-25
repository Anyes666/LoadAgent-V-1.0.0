#!/usr/bin/env python3
"""LoadAgent | synthetic single departure decision. Python 3.10+ stdlib only.

python3 loadagent_geo_decision.py                 # fixed validation set
python3 loadagent_geo_decision.py --development   # pilot seed (cheap screen strengthened since pilot)
python3 loadagent_geo_decision.py --trace         # one JSON event per case, then summary

All dimensions, rates, estimates and costs below are synthetic. No project data are read.
All proofs refer only to this equal-footprint, two-layer, single-destination model.
"""
from random import Random
from functools import lru_cache
from collections import Counter
import json, sys

SEED = 20261213 if '--development' in sys.argv else 20261215
N, BUDGETS = 5000, (4,8,16,32,128)
SLOTS, HEIGHT, PAYLOAD = 12, 24, 8000  # marked 6x2 floor cells, 2.4m height, kg
FREIGHT, DELAY, LATE = 500, 2, 80  # cost units fixed per truck, per minute of A wait, penalty

def generate():
    jobs, times = Random(SEED), Random(SEED+1)
    for i in range(N):
        a, b = jobs.randint(7,12), jobs.randint(4,10)
        # Each pallet: height in dm, gross kg, allowed weight on top in kg.
        p = tuple((jobs.randint(9,16), jobs.randrange(300,601,50),
                   jobs.choice((0,350,450,600))) for j in range(a+b))
        yield i, a, p, 20 if times.random()<.8 else 60

def graph(p):
    # Every 1.0 x 1.2 m pallet fills one floor cell, or can rest on one identical pallet.
    return tuple(sum(1<<j for j,(h2,w2,c2) in enumerate(p)
                     if i!=j and h+h2<=HEIGHT and (c>=w2 or c2>=w))
                 for i,(h,w,c) in enumerate(p))

def cheap(p, g):
    # Necessary bounds only: non-isolated vertices, load-bearing bottoms, and
    # max number of height-compatible pairs ignoring strength (two pointers).
    need = len(p)-SLOTS
    hs=sorted(h for h,w,c in p)
    lo,hi=0,len(hs)-1
    while lo<hi:
        if hs[lo]+hs[hi]<=HEIGHT: lo+=1
        hi-=1
    return min(sum(bool(x) for x in g)//2,sum(c>0 for h,w,c in p),lo)>=need

def check_pairs(p,pairs):
    used=set()
    for i,j in pairs:
        assert i!=j and i not in used and j not in used
        h,w,c=p[i]; u,v,d=p[j]
        assert h+u<=HEIGHT and (c>=v or d>=w)
        used.update([i,j])
    assert len(p)-len(pairs)<=SLOTS and sum(w for h,w,c in p)<=PAYLOAD

def dock_oracle(p):
    # Complete search directly on pallet tuples, no quick/budgeted code. It checks
    # one- or two-pallet columns, consuming a slot on each recursion.
    @lru_cache(None)
    def rec(ids,slots):
        if len(ids)<=slots: return ()
        if len(ids)>2*slots: return None
        i=ids[0]; h,w,c=p[i]
        for k,j in enumerate(ids[1:],1):
            u,v,d=p[j]
            if h+u>HEIGHT or (v>c and w>d): continue
            tail=rec(ids[1:k]+ids[k+1:],slots-1)
            if tail is not None: return ((i,j),)+tail
        return rec(ids[1:],slots-1)
    if sum(w for h,w,c in p)>PAYLOAD: return None
    ids=tuple(sorted(range(len(p)),key=lambda i:p[i][0],reverse=True))
    sol=rec(ids,SLOTS)
    if sol is not None: check_pairs(p,sol)
    rec.cache_clear()
    return sol

def pack(p,g,budget):
    visits=0
    class Exhausted(Exception): pass
    @lru_cache(None)
    def rec(mask,k):
        nonlocal visits
        if visits==budget: raise Exhausted
        visits+=1
        if k<=0: return ()
        active=[i for i,d in enumerate(g) if (mask>>i)&1 and d&mask]
        if len(active)<2*k: return None
        i=min(active,key=lambda v:(g[v]&mask).bit_count())
        rem=mask^(1<<i); cand=g[i]&rem
        while cand:
            b=cand&-cand; cand-=b
            tail=rec(rem^b,k-1)
            if tail is not None: return ((i,b.bit_length()-1),)+tail
        return rec(rem,k)
    try: sol=rec((1<<len(g))-1,len(g)-SLOTS)
    except Exhausted: return 'unknown',visits
    if sol is None: return 'no',visits
    check_pairs(p,sol)
    return 'yes',visits

def decide(p):
    # No arrival outcome or oracle input. A and B are indivisible tickets.
    vw=sum(h for h,w,c in p)<=HEIGHT*SLOTS and sum(w for h,w,c in p)<=PAYLOAD
    g=graph(p) if vw else ()
    direct=vw and cheap(p,g)
    tests={b:pack(p,g,b) if direct else ('no',0) for b in BUDGETS}
    return vw,direct,tests

def bill(wait,fit,t):
    # At t=0, wait until +30 at most. A truck is always available; departures are
    # instantaneous. B is dispatched when available. A waits beyond +25 incurs a fee.
    # All policies have the same exact physical check at loading, never overload.
    delay=min(t,30) if wait else 0
    trips=2-int(wait and fit and t<=30)
    return trips,delay,int(delay>25),trips*FREIGHT+delay*DELAY+LATE*int(delay>25)

def run():
    counts=Counter(); vd={b:Counter() for b in BUDGETS}
    scores={b:{n:[] for n in ('now','volume','cheap','fallback','split','full')} for b in BUDGETS}
    examples={}; effort=Counter()
    for i,a,p,t in generate():
        assert max(a,len(p)-a)<=SLOTS and SLOTS*600<=PAYLOAD
        vw,direct,tests=decide(p)
        dock=dock_oracle(p)
        ok=dock is not None
        assert direct or not ok
        counts['vw_pass']+=vw; counts['cheap_pass']+=direct; counts['fit']+=ok
        counts['pass_and_unfit']+=vw and not ok; counts['B_late']+=t>30
        for b,(outcome,nodes) in tests.items():
            assert outcome=='unknown' or (outcome=='yes')==ok
            if direct:
                vd[b][outcome+'_'+('fit' if ok else 'unfit')]+=1
                effort[b]+=nodes
                key=outcome+'_'+('fit' if ok else 'unfit')+'_'+str(t)
                if b==8 and key not in examples:
                    examples[key]=dict(index=i,a=a,pallets=p,dock_pairs=dock)
            # Full is perfect geometry on visible tickets, not foresight of arrival.
            waits=(False,vw,direct,outcome!='no',outcome=='yes',ok)
            for name,wait in zip(scores[b],waits): scores[b][name].append(bill(wait,ok,t))
        if '--trace' in sys.argv:
            print(json.dumps(dict(index=i,a=a,p=p,arrival=t,vw=vw,cheap=direct,
                                  tests=tests,dock_pairs=dock),separators=(',',':')))
    print('seed, arrival seed, n:',SEED,SEED+1,N,dict(counts))
    for b in BUDGETS:
        print('budget',b,'search_only:',dict(vd[b]),'sum_nodes',effort[b])
        for name,rows in scores[b].items():
            delta=[r[3]-v[3] for r,v in zip(rows,scores[b]['cheap'])]
            print(name,'trips,delay,late,cost',*[sum(col) for col in zip(*rows)],
                  'better/equal/worse_vs_cheap',
                  sum(x<0 for x in delta),delta.count(0),sum(x>0 for x in delta))
        saved=sum(v[3]-r[3] for r,v in zip(scores[b]['fallback'],scores[b]['cheap']))
        print('break_even_cost_per_call_vs_cheap',saved/counts['cheap_pass'])
    print('examples_budget_8:',json.dumps(examples,separators=(',',':')))
if __name__=='__main__': run()
