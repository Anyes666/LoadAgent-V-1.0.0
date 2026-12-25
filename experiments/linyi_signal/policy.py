"""A causal, one-interval projection and a service-capped load rescue.

Only Dispatch('R') has a normal candidate cache. Hypothetical jobs use a
separate id domain, an isolated checker call and never acquire a release.
Additional queries return a full certificate or abort the optional move.
"""
from dataclasses import asdict
from math import prod
from time import perf_counter_ns

from experiments.linyi_public_fifo.inputs import DAY,Case,require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_joint_check.policy import Ticket,ids
from experiments.linyi_loading_check.checker import Budget,check
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.simulation import validate_input
from experiments.linyi_transfer.policy import Dispatch

ARMS=("R","V","D","L","J")
VIRTUAL=10**9


class Stop(Exception):
    pass


def case_of(truck,kinds,jobs):
    return Case(truck,1,kinds,{j.number:j.demand for j in jobs},
                {j.number:(j.boxes,j.mass100,j.volume) for j in jobs})


def can_fit_mass_volume(jobs,truck):
    return (sum(j.mass100 for j in jobs)<=truck.payload100 and
            sum(j.volume for j in jobs)<=prod(truck[:3]))


def leave(jobs,t,dock,c):
    return max(dock,t+c["response"]+c["gate"])+c["work"]+c["each"]*sum(j.boxes for j in jobs)


def extra_lists(ready,current):
    """An original one-truck conflict survives every superset of its remainder."""
    anchor=set(current)
    for m in (len(anchor),len(anchor)-1):
        for j in range(m,0,-1):
            pick=ready[:j]+ready[j+1:m+1]
            if not set(ids(pick))<=anchor:
                yield pick


def tail_options(st,base,truck,c):
    t,T=st.time,c["step"]
    anchor=set(base["sent"])
    first=st.queue[0]
    end=base["exit"]
    other=tuple(j for j in st.queue if j.number not in anchor)
    lower=max(st.longest,end-first.scan,
              max(leave([i],t+T,end,c)-i.scan for i in other),
              min(leave([i],t+2*T,end,c)-i.scan for i in other))
    ready=st.queue[:base["ready"]]
    for candidate in extra_lists(ready,anchor):
        members=set(ids(candidate))
        tail=tuple(x for x in st.queue if x.number not in members)
        if not can_fit_mass_volume(candidate,truck) or not can_fit_mass_volume(tail,truck):
            continue
        exit1=leave(candidate,t,st.dock,c)
        exit2=leave(tail,t+T,exit1,c)
        deadline=min(end+T,tail[0].scan+min(c["due"],lower))
        peak=max(st.longest,exit1-first.scan,exit2-tail[0].scan)
        if exit1-first.scan>c["due"] or exit2>deadline or peak>lower:
            continue
        total=len(candidate)*exit1+len(tail)*exit2
        yield (total,peak,ids(candidate)),candidate,tail,deadline


class Controller:
    def __init__(self,arm,vehicle,kinds,clock,emit,budget=Budget(),cap=128):
        require(arm in ARMS and 0<=cap<=128 and 0<clock["ready"]<=clock["step"],"invalid signal settings")
        self.arm,self.truck,self.kinds,self.c=arm,vehicle,kinds,dict(clock)
        self.anchor=Dispatch("R",vehicle,kinds,self.c,emit,budget,cap)
        self.budget,self.cap=budget,cap
        self.pledge=None

    def query(self,scope,jobs):
        if len(self.queries)>=self.limit:
            raise Stop("CAP")
        begin=perf_counter_ns()
        result=check(jobs,self.kinds,self.truck,self.budget)
        elapsed=perf_counter_ns()-begin
        result.contract()
        self.queries.append(dict(scope=scope,tickets=list(ids(jobs)),ns=elapsed,result=asdict(result)))
        if result.verdict=="UNRESOLVED":
            raise Stop("UNKNOWN")
        return result

    def predict(self,st,b,note):
        t,T=st.time,self.c["step"]
        first=st.queue[:b["ready"]]
        pending=st.queue[b["ready"]:]
        recent=tuple(q for q in first if t-T<q.scan<=t-self.c["ready"])
        note.update(copy=list(ids(recent)))
        if not recent:
            return "NO_RECENT",None
        projected=tuple(j._replace(number=VIRTUAL+j.number,scan=j.scan+T) for j in recent)
        together=st.queue+projected
        after=pending+projected
        if self.arm=="V":
            need_two=not can_fit_mass_volume(together,self.truck)
        else:
            need_two=self.query("together",together).verdict=="INFEASIBLE"
        if not need_two:
            return "PROJECT_ONE",None
        end=leave(first,st.time,st.dock,self.c)
        if leave(after,t+T,end,self.c)>after[0].scan+self.c["due"]:
            return "PROJECT_LATE",None
        if self.arm=="V":
            if not can_fit_mass_volume(after,self.truck):
                return "PROJECT_HEAVY",None
        elif self.query("projected_tail",after).verdict!="PLACED":
            return "PROJECT_BLOCK",None
        real=self.anchor.base.caches["real"][tuple(b["certified"])]
        return "ADVANCE",(first,real)

    def switch(self,st,b,note):
        options=sorted(tail_options(st,b,self.truck,self.c),key=lambda r:r[0])
        note["options"]=len(options)
        if not options:
            return "NO_OPTION",None
        old=set(b["sent"])
        old_tail=tuple(j for j in st.queue if j.number not in old)
        if self.query("old_tail",old_tail).verdict=="PLACED":
            return "OLD_FITS",None
        # Monotone ranking allows an early exit at the first certified pair.
        for _,group,tail,limit in options:
            front=self.query("replace",group)
            if front.verdict!="PLACED":
                continue
            back=self.query("protected",tail)
            if back.verdict=="PLACED":
                self.pledge=(st.time+self.c["step"],tail,back,limit)
                note["protected"]=list(ids(tail))
                return ("REDUCE" if len(group)<len(old) else "REPLACE"),(group,front)
        return "NO_PAIR",None

    def change(self,st,b,note):
        if self.pledge:
            tick,tail,proof,deadline=self.pledge
            self.pledge=None
            promised=ids(tail)
            require(tick==st.time and ids(st.queue[:len(tail)])==promised and st.budget>=1,
                    "broken protected prefix")
            note["protected"]=list(promised)
            if set(promised)<=set(b["sent"]) and b["exit"]<=deadline:
                return "KEEP_PLEDGE",None
            require(leave(tail,tick,st.dock,self.c)<=deadline,"broken protected deadline")
            return "HONOR_PLEDGE",(tail,proof)
        if self.arm=="R" or st.budget<2 or b["meter"].get("touches"):
            return "R",None
        if (self.arm in ("V","D","J") and b["action"]=="WAIT"
                and b["certified"] and b["ready"]==len(b["certified"])):
            return self.predict(st,b,note)
        if (self.arm in ("L","J") and not b["forecast"] and
                2<=len(b["sent"])<b["ready"]):
            return self.switch(st,b,note)
        return "R",None

    def decide(self,st):
        begin=perf_counter_ns()
        b=self.anchor.decide(st)
        self.limit=self.cap-b["meter"].get("extra",0)
        require(self.limit>=0,"base query budget")
        self.queries=[]
        note={}
        try:
            why,chosen=self.change(st,b,note)
        except Stop as cutoff:
            why,chosen=str(cutoff),None
        event={k:b[k] for k in ("slot","head","ready","pending","budget","action","sent","fallback")}
        if b["sent"]:
            event.update({k:b[k] for k in ("exit","layout","stats")})
        if chosen:
            jobs,proof=chosen
            end=leave(jobs,st.time,st.dock,self.c)
            keys=list(ids(jobs))
            require(st.budget>0 and proof.verdict=="PLACED" and all(j.number<VIRTUAL and
                    j.scan+self.c["ready"]<=st.time and end<=j.scan+self.c["due"] for j in jobs),
                    "release of hidden, late or unverified freight")
            check_layout(case_of(self.truck,self.kinds,jobs),keys,proof.layout)
            event.update(action="SEND",sent=keys,exit=end,layout=proof.layout,stats=proof.stats)
        if why=="CAP":
            event["fallback"]="CAP"
        event.update(original=b,why=why,details=note,queries=self.queries,
              unknown=b["meter"].get("unknown",0)+int(why=="UNKNOWN"),ns=perf_counter_ns()-begin)
        return event


def simulate(case,scans,days,clock,arm,emit,budget=Budget(),cap=128):
    validate_input(case,scans,days)
    require(len(scans)<VIRTUAL and leave([Ticket(i,0,d,*case.ledger[i]) for i,d in case.customers.items()],
            0,0,clock)<clock["step"],"docks or id bound")
    controller=Controller(arm,case.vehicle,case.kinds,clock,emit,budget,cap)
    trips=seen=peak=free=0
    backlog,waited=[],set()
    events=[]
    for k,t in enumerate(range(0,days*DAY+clock["due"],clock["step"])):
        while seen<len(scans) and scans[seen]<=t:
            seen+=1
            backlog.append(Ticket(seen,scans[seen-1],case.customers[seen],*case.ledger[seen]))
        emit("slot_start",k)
        item=controller.decide(State(tuple(backlog),t,case.count-trips,free,frozenset(waited),peak))
        if item["sent"]:
            trips+=1
            free=item["exit"]
            gone=set(item["sent"])
            peak=max(peak,max(free-x.scan for x in backlog if x.number in gone))
            backlog=[x for x in backlog if x.number not in gone]
        elif item["action"]=="WAIT":
            waited.add(item["head"])
        emit("event",item)
        events.append(item)
    require(seen==len(scans) and not controller.pledge,"incomplete calendar")
    return events
