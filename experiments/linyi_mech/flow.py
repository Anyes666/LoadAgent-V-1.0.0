"""Deterministic event clock. Arrivals and releases precede dispatch at each instant."""
from collections import Counter, defaultdict
import heapq
from itertools import count

from experiments.linyi_v21.inputs import check


def automatic(case, op):
    return case["auto"] and op not in case.get("manual_steps", ())


def capacity(site, case):
    return dict(person=case["workers"],
                scan=site["auto_induction"] if automatic(case,"scan") else site["inspection_desks"],
                arm=site["auto_pack"] if automatic(case,"build") else site["manual_pack"],
                film=site["auto_wrap"] if automatic(case,"wrap") else site["manual_wrap"],
                review=1, bench=1, cart=site["transporters"], lift=site["forklifts"], dock=site["docks"],
                yard=site["yard"], inlet=site["input_batches"], mid=site["pack_output"],
                output=site["finished"])


def run(world,cfg,case):
    units={u["id"]:u for u in world["units"]}
    trucks={t["id"]:t for t in world["trucks"]}
    site,sec=cfg["site"],cfg["seconds"]
    check(cfg["production_enabled"] is False,"research only")
    caps=capacity(site,case)
    check(all(isinstance(n,int) and n>0 for n in caps.values()) and site["crossings"]==1,"resources")
    down=case.get("outage",[-1,-1])
    free={k:set(range(n)) for k,n in caps.items()}
    periods,events,crossings=[],[],[]
    taken={}
    def grab(kind,w,t):
        i=min(free[kind])
        free[kind].remove(i)
        taken[kind,w]=(i,t)
        return i
    def give(kind,w,t):
        i,start=taken.pop((kind,w))
        check(t>=start and i not in free[kind],"release")
        free[kind].add(i)
        if t>start:
            periods.append([kind,i,w,start,t])
    def occupied(kind,w):
        return taken[kind,w][0]

    # Codes are a unit or truck plus the next operation and its true earliest release.
    queued={}
    clock=[]
    serial=count()
    waits=[]
    def later(t,job):
        heapq.heappush(clock,(t,next(serial),job))
    def queue(w,step,at):
        check(w not in queued,"one state at a time")
        queued[w]=(step,at)
    def new(w,op,at):
        later(at,lambda:queue(w,op,at))
    for w,u in units.items():
        new(w,"scan",u["at"])
    for w,t in trucks.items():
        new(w,"yard",t["arrival"])
    for a in down:
        if a>=0:later(a,lambda:None)
    staged=set()
    pos=Counter()
    completed={}
    tickets_at=defaultdict(list)
    for u in units.values():
        tickets_at[u["trip"]].append(u["id"])
    priority={"secure":0,"load":1,"dock":2,"yard":3,"move":4,"wrap":5,
              "refill":6,"build":7,"review":8,"scan":9}
    empty=sec["empty_supply_lot"]
    check(type(empty) is int and empty>0,"empty pallet lot")
    def rank(w):
        op,at=queued[w]
        tr=trucks[units[w]["trip"]] if w in units else trucks[w]
        return (priority[op],tr["due"] if tr["call"]<=now else 10**10,at,w)

    def attempt(w):
        nonlocal empty
        op,at=queued[w]
        u=units.get(w)
        needs=[]
        auto=automatic(case,op)
        person=not auto
        slots=[]
        tr=w if u is None else u["trip"]
        add_cross=[]
        held=[]
        if op=="yard":
            if not free["yard"]:return "yard"
            grab("yard",w,now)
            queued[w]=("dock",now)
            return None
        if op=="dock":
            if not all(v in staged for v in tickets_at[tr]):return "await_batch"
            if not free["dock"]:return "dock"
            needs=["person"]
            duration=sec["dock_setup"]
        elif op=="load":
            needs=["lift","person"]
            duration=sec["fork_load"]
        elif op=="secure":
            needs=["person"]
            duration=sec["check_and_secure"]
        elif op=="refill":
            needs=["lift","person"]
            duration=sec["empty_supply_s"]
        elif op=="review":
            needs=["person","review"]
            duration=sec["exception"]+sec["rescan"]
        elif op in ("scan","build","wrap"):
            if op=="scan":
                held=["inlet"]
                needs=["scan"]
                key="induct"
            elif op=="build":
                if empty<=0:
                    if empty==0 and not any(v[0]=="refill" for v in queued.values()):
                        queued[w]=("refill",now)
                        return None
                    return "empty_pallet"
                held=["mid"]
                needs=["arm"]
                key="palletize"
            else:
                held=["output"]
                needs=["film"]
                key="wrap"
            if person:needs.append("person")
            s=sec[key]
            duration=s[2*auto]+s[2*auto+1]*u["pieces"]
            if op=="build" and auto and now<down[1] and now+duration>down[0]:
                if not case.get("separate_bench") or now<down[0]:
                    return "maintenance"
                needs=["bench","person"]
                duration=s[0]+s[1]*u["pieces"]
        elif op=="move":
            needs=["cart"] + (["person"] if person else [])
            out=sec["transfer"][auto]
            duration=out+sec["empty_return"][auto]
            span=sec["crossing"]
            for t0,t1 in [(now,now+out),(now+out,now+duration)]:
                start=t0+(t1-t0-span)//2
                stop=start+span
                check(t0<=start<stop<=t1,"crossing length")
                conflicts=[b for a,b in crossings if start<b and stop>a]
                if conflicts:
                    later(now+max(conflicts)-start,lambda:None)
                    return "crossing"
                add_cross.append((start,stop))
        else:
            raise ValueError("unknown state")
        for k in held+needs:
            if not free[k]:return k
        del queued[w]
        if op=="refill":
            empty=-1
        for k in held:grab(k,w,now)
        if op=="dock":
            give("yard",w,now)
            grab("dock",w,now)
        if op=="build":
            empty-=1
            give("inlet",w,now)
        if op=="wrap":
            give("mid",w,now)
        if op=="move":
            if u["ready"]:give("inlet",w,now)
            else:give("output",w,now)
        for k in needs:
            idx=grab(k,w,now)
            slots.append([k,idx])
        for a,b in add_cross:
            crossings.append((a,b))
            periods.append(["crossing",0,w,a,b])
        end=now+duration
        rec=dict(w=w,op=op,trip=tr,a=now,b=end,ready=at,resources=slots)
        if op in ("dock","load","secure"):rec["bay"]=occupied("dock",w)
        if op=="load":
            rec["unit"]=trucks[w]["layout"][pos[w]][0]
        if op=="move":
            arrive=now+out
            rec["drop"]=arrive
            rec["cross"]=add_cross
            later(arrive,lambda:staged.add(w))
        events.append(rec)

        def complete():
            nonlocal empty
            for k in needs:give(k,w,end)
            if op=="scan" and u["issue"]:queue(w,"review",end)
            elif op in ("scan","review"):queue(w,"move" if u["ready"] else "build",end)
            elif op=="refill":
                empty=sec["empty_supply_lot"]
                queue(w,"build",end)
            elif op=="build":queue(w,"wrap",end)
            elif op=="wrap":queue(w,"move",end)
            elif op=="dock":queue(w,"load",end)
            elif op=="load":
                staged.remove(rec["unit"])
                pos[w]+=1
                queue(w,"load" if pos[w]<len(tickets_at[w]) else "secure",end)
            elif op=="secure":
                give("dock",w,end)
                completed[w]=end
        later(end,complete)
        return None

    while clock:
        now=clock[0][0]
        while clock and clock[0][0]==now:
            heapq.heappop(clock)[2]()
        while True:
            blocked={}
            for w in sorted(queued,key=rank):
                reason=attempt(w)
                if reason is None:break
                blocked[w]=reason
            else:break
        if clock:
            for w,reason in blocked.items():
                waits.append([w,queued[w][0],now,clock[0][0],reason])
    check(not taken and not staged and not queued and set(completed)==set(trucks),"unresolved work")
    return dict(scenario=case,events=events,intervals=periods,waits=waits,depart=completed,
                dispatch_authorized=False,production_enabled=False)
