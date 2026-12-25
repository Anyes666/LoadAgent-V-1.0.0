"""Online advance rules using only the visible state and a lagged trip count.

The shadow comparison does not remove a truck from the real budget. It can
only veto a proposed early release in a slot the base policy would skip.
"""
from collections import Counter
from time import perf_counter_ns

from experiments.linyi_signal.policy import (
    can_fit_mass_volume,case_of,leave,VIRTUAL,Stop,Controller)
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import require,DAY
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_joint_check.policy import Ticket,ids
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.simulation import validate_input

ARMS=("V1","C1","D1","A1","U1")


def area_passes(group,truck,kinds):
    """A one-way rejection only. Do not release a vehicle on this condition."""
    if not can_fit_mass_volume(group,truck):
        return False
    totals=Counter()
    for j in group:
        totals.update(j.demand)
    floor=0
    for k,n in totals.items():
        t=kinds[k]
        if t.height>truck.height or not any(
                a<=truck.length and b<=truck.width for a,b in (t[:2],t[:2][::-1])):
            return False
        size=t.length*t.width
        pairs=2*t.height<=truck.height and size*t.bearing7>=t.mass100*100000
        floor+=size*((n+1)//2 if pairs else n)
    return floor<=truck.length*truck.width


class Guard(Controller):
    def __init__(self,arm,vehicle,kinds,clock,emit,budget=Budget(),cap=128):
        require(arm in ARMS,"unknown gate")
        super().__init__("V",vehicle,kinds,clock,emit,budget,cap)
        self.method=arm

    def forecast(self,st,b,lead,note):
        if (b["budget"]<2 or b["meter"].get("touches") or b["action"]!="WAIT"
                or not b["certified"] or b["ready"]!=len(b["certified"])):
            return "R"
        note["lead"]=lead
        if lead>0:
            return "LEAD"
        t=st.time
        T=self.c["step"]
        first=st.queue[:b["ready"]]
        require(list(ids(first))==b["certified"],"ready manifest")
        copy=tuple(q for q in first if t-T<q.scan<=t-self.c["ready"])
        note["copy"]=list(ids(copy))
        if not copy:
            return "NO_RECENT"
        projection=tuple(q._replace(number=VIRTUAL+q.number,scan=T+q.scan) for q in copy)
        together=st.queue+projection
        tail=st.queue[b["ready"]:]+projection
        if self.method in ("V1","C1"):
            could_fit=can_fit_mass_volume(together,self.truck)
        elif self.method=="D1":
            could_fit=self.query("together",together).verdict=="PLACED"
        elif self.method=="A1":
            could_fit=area_passes(together,self.truck,self.kinds)
        else:
            # A single missing hypothetical ticket must not reverse the trigger.
            could_fit=any(area_passes(st.queue+projection[:i]+projection[i+1:],self.truck,self.kinds)
                          for i in range(len(projection)))
        if could_fit:
            return "PROJECT_ONE"
        end=leave(first,t,st.dock,self.c)
        if leave(tail,t+T,end,self.c)>tail[0].scan+self.c["due"]:
            return "PROJECT_LATE"
        if self.method=="V1":
            if not can_fit_mass_volume(tail,self.truck):
                return "PROJECT_HEAVY"
        elif self.query("projected_tail",tail).verdict!="PLACED":
            return "PROJECT_BLOCK"
        return "ADVANCE"

    def inspect(self,st,b,lead):
        """Compute the discretionary move before requesting any real placement."""
        self.limit=self.cap-b["meter"].get("extra",0)
        require(self.limit>=0 and type(lead) is int,"budget or lead")
        self.queries=[]
        note={}
        try:
            why=self.forecast(st,b,lead,note)
        except Stop as err:
            why=str(err)
        result={k:b[k] for k in ("slot","head","ready","pending","budget","action","sent","fallback")}
        if b["sent"]:
            result.update({k:b[k] for k in ("layout","exit","stats")})
        if why=="CAP":
            result["fallback"]="CAP"
        result.update(original=b,why=why,details=note,queries=self.queries,
                      unknown=b["meter"].get("unknown",0)+int(why=="UNKNOWN"))
        return result

    def decide(self,st,lead):
        start=perf_counter_ns()
        b=self.anchor.decide(st)
        event=self.inspect(st,b,lead)
        if event["why"]=="ADVANCE":
            first=st.queue[:b["ready"]]
            proof=self.anchor.base.caches["real"][tuple(b["certified"])]
            end=leave(first,st.time,st.dock,self.c)
            require(st.budget>0 and proof.verdict=="PLACED" and all(
                j.number<VIRTUAL and j.scan+self.c["ready"]<=st.time and end<=j.scan+self.c["due"]
                for j in first),"unconfirmed or unavailable cargo")
            check_layout(case_of(self.truck,self.kinds,first),ids(first),proof.layout)
            event.update(action="SEND",sent=list(ids(first)),exit=end,layout=proof.layout,stats=proof.stats)
        event["ns"]=perf_counter_ns()-start
        return event


def calendar(case,scans,days,c):
    validate_input(case,scans,days)
    require(len(scans)<VIRTUAL and c["response"]+c["gate"]+c["work"]+
            c["each"]*sum(r[0] for r in case.ledger.values())<c["step"],"overlap")
    return range(0,days*DAY+c["due"],c["step"])


def states(case,scans,days,c,reference):
    """Feed the compared controller only a completed-count scalar from the past.

    The iterator advances the shadow after the real decision has been made.
    """
    ticks=calendar(case,scans,days,c)
    require(len(reference)==len(ticks),"calendar")
    seen=spent=control=peak=free=0
    queue=[]
    waited=set()
    for k,t in enumerate(ticks):
        while seen<len(scans) and scans[seen]<=t:
            seen+=1
            queue.append(Ticket(seen,scans[seen-1],case.customers[seen],*case.ledger[seen]))
        row=yield k,State(tuple(queue),t,case.count-spent,free,frozenset(waited),peak),spent-control
        require(k==row["slot"]==reference[k]["slot"],"shifted slot")
        if row["sent"]:
            spent+=1
            free=row["exit"]
            gone=set(row["sent"])
            require(gone and gone<=set(ids(queue)) and spent<=case.count,"illegal move")
            peak=max(peak,max(free-x.scan for x in queue if x.number in gone))
            queue=[x for x in queue if x.number not in gone]
        elif row["action"]=="WAIT":
            waited.add(row["head"])
        control+=int(bool(reference[k]["sent"]))
    require(seen==len(scans),"calendar ended before final registration")


def play(case,scans,days,c,arm,emit,reference,budget=Budget(),cap=128,screen=False,guard=None):
    engine=Guard(arm,case.vehicle,case.kinds,c,emit,budget,cap)
    traffic=states(case,scans,days,c,reference)
    events=[]
    prior=None
    while True:
        try:
            k,st,lead=traffic.send(prior)
        except StopIteration:
            break
        if guard:
            guard()
        if screen:
            # While actions coincide, the historical R ledger is exactly the
            # current R controller on the candidate's state. Stop at divergence.
            b=reference[k]
            require(lead==0 and st.budget==b["budget"],"nonmatching prefix")
            start=perf_counter_ns()
            event=engine.inspect(st,b,lead)
            event["ns"]=b["ns"]+perf_counter_ns()-start
            events.append(event)
            if event["why"]=="ADVANCE":
                return k,events
        else:
            emit("slot_start",k)
            event=engine.decide(st,lead)
            emit("event",event)
            events.append(event)
        prior=event
    return next((i for i,e in enumerate(events) if e["why"]=="ADVANCE"),None),events
