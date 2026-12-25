"""Acyclic path optimization under public, whole-ticket one-skip constraints.

The queue consists of [head] plus [tail..n]. Each departure consumes the
head and may leave one earlier ticket among the prefix. Under the checked
non-overlap assumption an earlier dispatch of a fixed manifest dominates a
later dispatch. Total tickets are fixed. Minimize number of trips and then
the sum of exit times minus registration times. Ties prefer more certificates.
"""
from collections import namedtuple
from functools import lru_cache
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout

MODES=("exact","slot","one","due")
Edge=namedtuple("Edge","group nxt lag size")
Timed=namedtuple("Timed","group nxt lag size first last subtract")
Path=namedtuple("Path","cost loads missing nodes")


def slot_capacity(clock,case):
    load=clock["response"]+clock["gate"]+clock["work"]
    require(load>0 and clock["each"]>=0 and
            load+clock["each"]*sum(v[0] for v in case.ledger.values())<clock["step"],"overlapping docks")
    return load


def caps(clock,scans,sent):
    """Nested, per-ticket limits. No baseline times are written to disk."""
    n=len(scans)
    require(len(sent)==n and all(0<=b-a<=clock["due"] for a,b in zip(scans,sent)),"incomplete benchmark")
    peak=max((b-a for a,b in zip(scans,sent)),default=0)
    step=clock["step"]
    due=tuple(t+clock["due"] for t in scans)
    base=tuple(sent)
    slot=tuple(min((b//step+1)*step-1,a+peak) for a,b in zip(scans,sent))
    one=tuple(min(b+step,a+peak) for a,b in zip(scans,sent))
    require(all(b<=q<=y<=d for b,q,y,d in zip(base,slot,one,due)),"cap order")
    return dict(exact=base,slot=slot,one=one,due=due)


class Graph:
    """A fiscal vehicle quota is total over the batch, with no replenishment."""
    def __init__(self,case,clock,necessary):
        self.n=n=len(case.ledger)
        self.quota=case.count
        self.start=(1,2)
        self.finish=(n+1,n+2)
        self.arcs={}
        self.groups={}
        fixed=slot_capacity(clock,case)
        sizes={i:q[0] for i,q in case.ledger.items()}
        require(set(sizes)==set(range(1,n+1)) and min(sizes.values(),default=1)>0,"ticket sequence")
        pending=[self.start]
        while pending:
            key=pending.pop()
            if key in self.arcs or key==self.finish:
                continue
            h,r=key
            line=self.arcs[key]=[]
            seq=(h,*range(r,n+1))
            for m in range(1,len(seq)+1):
                # Omit the last position or exactly one non-head position.
                count=0
                for j in (range(m,0,-1) if m<len(seq) else (m,)):
                    g=seq[:j]+seq[j+1:m+1]
                    if not necessary(g):
                        continue
                    nxt=(n+1,n+2) if m==len(seq) else (seq[j],seq[m]+1)
                    index=self.groups.setdefault(g,len(self.groups))
                    lag=fixed+clock["each"]*sum(sizes[i] for i in g)
                    line.append(Edge(index,nxt,lag,m))
                    pending.append(nxt)
                    count+=1
                # A larger manifest would contain a member of this entire failed row.
                if not count:
                    break
            line.sort(key=lambda e:(-e.size,e.group))
        self.list=tuple(self.groups)

    def physical(self,lib):
        status=[]
        for g in self.list:
            s=lib.classify(g)
            # 1 verified, 0 untried, -1 disproved, -2 tried and unresolved.
            status.append(-2 if s==0 and g in lib.queries else s)
        return status


class Scenario:
    def __init__(self,graph,scans,days,clock,deadlines):
        require(len(scans)==len(deadlines)==graph.n and list(scans)==sorted(scans),"arrival sequence")
        self.graph=graph
        self.step=step=clock["step"]
        horizon=len(range(0,days*DAY+clock["due"],step))
        self.horizon=horizon
        self.lines={}
        ok=tuple(min(s+clock["due"],d) for s,d in zip(scans,deadlines))
        start=tuple((s+clock["ready"]+step-1)//step for s in scans)
        for state,choices in graph.arcs.items():
            out=self.lines[state]=[]
            for k,nxt,lag,size in choices:
                g=graph.list[k]
                earliest=start[g[-1]-1]
                latest=min(horizon-1,(min(ok[i-1] for i in g)-lag)//step)
                if earliest<=latest:
                    out.append(Timed(k,nxt,lag,size,earliest,latest,sum(scans[i-1] for i in g)))

    def solve(self,flags,mode="optimistic"):
        """Mode bypass ignores unresolved edges only for finding more leads."""
        require(mode in ("optimistic","certified","bypass"),"status mode")
        status=set({"optimistic":(1,0,-2),"certified":(1,),"bypass":(1,0)}[mode])
        best={}
        Graph=self.graph
        step=self.step
        finish=Graph.finish
        @lru_cache(None)
        def f(key,free):
            if key==finish:
                return (0,0,0,0)
            if free>=self.horizon:
                return None
            win=None
            for idx,nxt,lag,m,a,b,registered in self.lines[key]:
                mark=flags[idx]
                if free>b or mark not in status:
                    continue
                k=max(free,a)
                sub=f(nxt,k+1)
                if sub is None:
                    continue
                value=(1+sub[0],m*(k*step+lag)-registered+sub[1],
                       sub[2]+int(mark==-2),sub[3]+int(mark!=1))
                if win is None or value<win:
                    win=value
                    best[key,free]=(idx,nxt,k)
            return win
        result=f(Graph.start,0)
        nodes=f.cache_info().currsize
        f.cache_clear()
        if result is None or result[0]>Graph.quota:
            return None
        key,free=Graph.start,0
        loads=[]
        missing=[]
        while key!=finish:
            ix,key,k=best[key,free]
            free=k+1
            loads.append((k,Graph.list[ix]))
            if flags[ix]!=1:
                missing.append(Graph.list[ix])
        require(len(loads)==result[0] and len(missing)==result[3],"wrong path extraction")
        return Path(result[:2],tuple(loads),tuple(missing),nodes)


def inspect(case,scans,days,c,limits,code,proofs=None):
    """Rebuild a path without trusting its DP states. Omit coordinates only on optimistic paths."""
    n=len(scans)
    outstanding=list(range(1,n+1))
    exits=[None]*n
    previous,free=-1,0
    require(code is not None and len(code.loads)<=case.count,"missing path or quota")
    for k,g in code.loads:
        require(k>previous and k*c["step"]<days*DAY+c["due"] and g and
                tuple(sorted(set(g)))==g and g[0]==outstanding[0] and
                set(g)<=set(outstanding[:len(g)+1]),"calendar or queue")
        t=k*c["step"]
        require(all(scans[i-1]+c["ready"]<=t for i in g),"not ready")
        start=max(free,t+c["response"]+c["gate"])
        free=start+c["work"]+c["each"]*sum(case.ledger[i][0] for i in g)
        if proofs is not None:
            check_layout(case,g,proofs[g]["layout"])
        for i in g:
            require(free<=min(scans[i-1]+c["due"],limits[i-1]),"late")
            exits[i-1]=free
            outstanding.remove(i)
        previous=k
    require(not outstanding and (len(code.loads),sum(exits)-sum(scans))==code.cost,
            "incorrect all-ticket accounting")
    return tuple(exits)
