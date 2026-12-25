"""Exact no-change shortcuts. This separate implementation does not enter any frozen arm."""
from collections import Counter
from math import prod
from types import FunctionType

from experiments.linyi_joint_check.policy import Ticket, ids
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_transfer.policy import Dispatch, _options


class _KeepFirst(Exception):
    """The original remainder has just been proved loadable and no swap can improve it."""


class LeanDispatch(Dispatch):
    def screen(self, st, b):
        """Requires only the revealed state and the baseline's current action."""
        m = len(b["sent"])
        truck, c = self.truck,self.c
        step = c["step"]
        arrival = st.time+step+c["response"]+c["gate"]
        limits = (truck.payload100,prod(truck[:3]),prod(truck[:2]))
        ready = st.queue[:b["ready"]]
        any_pair = False
        for j,group in enumerate(_options(ready,tuple(b["sent"]))):
            picked=set(ids(group))
            tail=tuple(t for t in st.queue if t.number not in picked)
            first=self.base._exit(st,group)
            last=max(arrival,first)+c["work"]+c["each"]*sum(t.boxes for t in tail)
            total=m*first+len(tail)*last
            peak=max(st.longest,first-group[0].scan,last-tail[0].scan)
            burden=self._resources(tail)
            if j==0:
                ref_total,ref_peak,ref_burden=total,peak,burden
                continue
            if first>group[0].scan+c["due"] or last>tail[0].scan+c["due"] or last>arrival+step:
                continue
            if any(max(a,b0)>maximum for a,b0,maximum in zip(self._resources(group),burden,limits)):
                continue
            any_pair=True
            if total<ref_total and peak<=ref_peak and all(a<=z for a,z in zip(burden,ref_burden)):
                return "FULL"
        return "TAIL" if any_pair else "NO_PAIR"

    def _query(self, b, jobs, end, scope, meter):
        result = super()._query(b,jobs,end,scope,meter)
        if self._only_if_rescue:
            require(scope=="tail","expected anchor remainder")
            self._only_if_rescue=False
            if result[0]=="PLACED":
                raise _KeepFirst
        return result

    def _exchange(self, st, b, x, meter):
        gate=self.screen(st,b)
        if gate=="NO_PAIR":
            x["reason"]="NO_PAIR"
            return None
        self._only_if_rescue=(gate=="TAIL")
        try:
            return super()._exchange(st,b,x,meter)
        except _KeepFirst:
            require(len(x["trials"])==1,"wrong stop position")
            x["trials"][0]["result"].append("PLACED")
            x["reason"]="NO_GAIN"
            return None
        finally:
            self._only_if_rescue=False


def replay_filter(st, event, records, arm, case, clock, after):
    """Replay the real shortcut with certificates; do not patch the real checker or start a solver."""
    source=iter(records)
    def lookup(jobs,kinds,truck,budget):
        row=next(source,None)
        require(row and row["tickets"]==list(ids(jobs)), "unexpected query in optimized decision")
        return Result(**row["result"])
    original=Dispatch._query
    class Stored(Dispatch):
        _query=FunctionType(original.__code__,dict(original.__globals__,check=lookup))
    class Replay(LeanDispatch,Stored):
        pass
    trace=[]
    def emit(tag,payload):
        if tag=="candidate":
            trace.append((payload["scope"],payload["tickets"]))
    driver=Replay(arm,case.vehicle,case.kinds,clock,emit)
    x=dict(reason="BASE",trials=[],chosen=0,meter={})
    changes=driver._exchange(st,event["base"],x,Counter())
    require(trace==[(r["scope"],r["tickets"]) for r in records[:after]],"shortcut query order")
    require(x["chosen"]==event["exchange"]["chosen"],"changed swap")
    if changes:
        require(list(ids(changes[0]))==event["sent"] and changes[1].layout==event["layout"],
                "changed optimized manifest")
    else:
        require(event["sent"]==event["base"]["sent"],"missed an actual switch")


def evaluate(case,scans,c,arm,events,queries=None):
    """Replay lookups against the historical, verified sequence. Never call a solver."""
    driver = LeanDispatch(arm,case.vehicle,case.kinds,c,lambda *_:None)
    by_slot={}
    for q in queries or ():
        if q["phase"]=="exchange":
            by_slot.setdefault(q["slot"],[]).append(q)
    seen=free=peak=0
    left=case.count
    pending,waited=[],set()
    totals=Counter()
    details=[]
    for e in events:
        t=e["slot"]*c["step"]
        while seen<len(scans) and scans[seen]<=t:
            seen+=1
            pending.append(Ticket(seen,scans[seen-1],case.customers[seen],*case.ledger[seen]))
        x=e["exchange"]
        if x["trials"]:
            st=State(tuple(pending),t,left,free,frozenset(waited),peak)
            gate=driver.screen(st,e["base"])
            before=x["meter"].get("checks",0)
            after=before
            if gate=="NO_PAIR":
                after=0
            elif gate=="TAIL" and x["trials"][0]["result"]==["PLACED","PLACED"]:
                # A placed remainder necessarily had one fresh physical query.
                after=1
                gate="NO_GAIN"
            if gate in ("NO_PAIR","NO_GAIN"):
                require(x["chosen"]==0 and e["sent"]==e["base"]["sent"], "would miss an actual swap")
            require(0<=after<=before,"lookup balance")
            if queries is not None:
                records=by_slot.get(e["slot"],[])
                require(len(records)==before,"missing source certificates")
                replay_filter(st,e,records,arm,case,c,after)
            totals.update(dict(offered=1,before=before,after=after,removed=before-after,
                               actual_swaps=int(e["choice"]=="S1"),affected=int(after<before)))
            totals[gate]+=1
            details.append((e["slot"],gate,before,after,x["reason"]))
        if e["sent"]:
            left-=1
            free=e["exit"]
            gone=set(e["sent"])
            peak=max(peak,max(free-j.scan for j in pending if j.number in gone))
            pending=[j for j in pending if j.number not in gone]
        elif e["action"]=="WAIT":
            waited.add(e["head"])
    require(totals["before"]==sum(e["exchange"]["meter"].get("checks",0) for e in events),
            "missing exchange calls")
    return totals,details
