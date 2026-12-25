"""Exhaust all assignments on two indistinguishable registered prefixes."""
from itertools import product

from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_transfer.policy import simulate
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_public_fifo.inputs import require


def fixture(last):
    case=single_boxes([(60,w,10,1000) for w in (14,4,14)],quota=2)
    return case,(3600,13500,last)


def dispatch(case,scans):
    return simulate(case,scans,1,CLOCK,"R",lambda *_:None)


def widths_only(case):
    """One non-stackable, full-length, upright box per ticket."""
    truck=case.vehicle
    require(all(n==1 for n,*_ in case.ledger.values()) and
            all(t.length==truck.length>truck.width and t.height<=truck.height and
                t.bearing7==0 and t.mass100>0 for t in case.kinds.values()),"strip assumptions")
    return [case.kinds[next(iter(case.customers[i]))].width for i in range(1,len(case.customers)+1)]


def sequence(case,scans,slots):
    """Independent width test is both necessary and sufficient under the fixture."""
    c=CLOCK
    widths=widths_only(case)
    queue=list(range(len(scans)))
    exits=[0]*len(scans)
    for k in sorted(set(slots)):
        jobs=[i for i in queue if slots[i]==k]
        if (not jobs or queue[0] not in jobs or not set(jobs)<=set(queue[:len(jobs)+1]) or
            any(scans[i]+c["ready"]>k*c["step"] for i in jobs) or
            sum(case.ledger[i+1][1] for i in jobs)>case.vehicle.payload100 or
            sum(widths[i] for i in jobs)>case.vehicle.width):
            return None
        end=k*c["step"]+c["response"]+c["gate"]+c["work"]+len(jobs)*c["each"]
        for i in jobs:
            if end>scans[i]+c["due"]:
                return None
            exits[i]=end
            queue.remove(i)
    return exits


def evaluate(last):
    case,scans=fixture(last)
    row=dispatch(case,scans)
    ref=[next(r["exit"] for r in row if i in r["sent"]) for i in (1,2,3)]
    require(ref==[31120,31120,45490] and row[1]["action"]=="WAIT","reference policy")
    prefix=dict(registered=list(scans[:2]),cargo=widths_only(case)[:2],quota=case.count,
                ready=row[1]["ready"],pending=row[1]["pending"],action=row[1]["action"])
    require(scans[1]<=CLOCK["step"]<scans[2],"future exposed")
    eligible=[]
    # Beyond slot 3 only worsens the largest delay of the known two-truck repair.
    # To avoid relying on dominance, still enumerate every slot through the last 48 h deadline.
    windows=[range((s+CLOCK["ready"]+CLOCK["step"]-1)//CLOCK["step"],
                   (s+CLOCK["due"])//CLOCK["step"]+1) for s in scans]
    for slots in product(*windows):
        exits=sequence(case,scans,slots)
        if exits is None:
            continue
        eligible.append(dict(slots=list(slots),trips=len(set(slots)),exits=exits,send=slots[0]==1,
                             saved_s=sum(ref)-sum(exits),delay_s=max(0,*[a-b for a,b in zip(exits,ref)])))
    strict=[r for r in eligible if r["trips"]<=case.count and not r["delay_s"]]
    def best(first):
        return min((r for r in strict if r["send"]==first),
                   key=lambda r:(r["trips"],-r["saved_s"],r["slots"]),default=None)
    return dict(scans=list(scans),known_at_slot1=prefix,reference=ref,eligible=len(eligible),
                strict=strict,send=best(True),wait=best(False),
                least_trips_if_send_protected=min(r["trips"] for r in eligible if r["send"] and not r["delay_s"]),
                least_delay_if_send_two=min(r["delay_s"] for r in eligible if r["send"] and r["trips"]<=case.count))


def prove():
    first,second=evaluate(27000),evaluate(27001)
    require(first["known_at_slot1"]==second["known_at_slot1"] and
            first["wait"]["saved_s"]==second["wait"]["saved_s"]==0 and
            first["send"]["saved_s"]==28800 and first["send"]["slots"]==[1,2,2] and
            second["send"] is None and second["least_trips_if_send_protected"]==3 and
            second["least_delay_if_send_two"]==14400,"example no longer separates actions")
    return dict(fast=first,slow=second)
