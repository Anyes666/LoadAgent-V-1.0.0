"""Necessary cost and vehicle bounds. No loading solution or dispatch plan is constructed."""
from collections import defaultdict
from .archive import check
from .shared import ceildiv, GOAL

def level(g,v,fleet,premium):
    """Relax any number of trips to the cheapest per unit and cheapest absolute prices."""
    c=max(ceildiv(g,max(z["payload_g"] for z in fleet)),ceildiv(v,max(z["limit_mm3"] for z in fleet)))
    return max(c*(premium+min(z["cost_fen"] for z in fleet)),
               min(ceildiv(g*(z["cost_fen"]+premium),z["payload_g"]) for z in fleet),
               min(ceildiv(v*(z["cost_fen"]+premium),z["limit_mm3"]) for z in fleet))

def witness(subset,fleet):
    # Closed intervals. Sharing at equal endpoints remains allowed.
    past=-1
    chosen=[]
    totals=[0,0]
    mass=cube=0
    for t in sorted(subset,key=lambda a:(a["limit"],a["i"])):
        v,g,_=t["book"]
        mass+=g
        cube+=v
        check(0<=t["handover"]<=t["limit"],"invalid relaxation")
        choices=[z["cost_fen"] for z in fleet if g<=z["payload_g"] and v<=z["limit_mm3"]]
        check(choices,"no admissible truck exists")
        if t["handover"]>past:
            past=t["limit"]
            fee=min(choices)
            totals[0]+=fee
            totals[1]+=fee+GOAL
            chosen.append([t["i"],t["handover"],t["limit"],fee])
    n=max(len(chosen),ceildiv(mass,max(z["payload_g"] for z in fleet)),
          ceildiv(cube,max(z["limit_mm3"] for z in fleet)))
    raw=[level(mass,cube,fleet,x) for x in (0,GOAL)]
    return dict(n=len(subset),mass=mass,volume=cube,trips=n,witness=chosen,
                byWindow=totals,byCapacity=raw,minimum=[max(c,k) for c,k in zip(raw,totals,strict=True)])

def lower_bounds(rows,fleet,fixed,optimistic):
    check(all(t["status"]==1 for t in rows),"bounds require the full booked input")
    answer={}
    proof={}
    for kind in ("stop_service","stop","lane","all"):
        pools=defaultdict(list)
        for t in rows:
            use=t["risk"] if t["channel"]=="ISO" else t["channel"]
            k=dict(stop_service=t["point"]+"/"+use,stop=t["point"],lane=t["lane"],all="all")[kind]
            pools[k].append(t)
        records={key:witness(s,fleet) for key,s in sorted(pools.items())}
        proof[kind]=records
        f,g=(sum(w["minimum"][i] for w in records.values()) for i in (0,1))
        answer[kind]=dict(groups=len(records),trips=sum(w["trips"] for w in records.values()),
            independent=sum(len(w["witness"]) for w in records.values()),fee=f,withGoal=g,
            unmet=max(0,f-optimistic),unmetGoal=max(0,g-optimistic),
            feeVsNetBudget=f-fixed,goalVsNetBudget=g-fixed)
    return dict(bothBudgetsRequireOneFen=True,withActualModelWait=fixed,
                freeWaitBudget=optimistic,groups=answer),proof
