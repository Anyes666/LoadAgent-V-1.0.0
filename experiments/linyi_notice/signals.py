"""Implementable visible signals separated from simulated information upgrades."""
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_guarded.policy import area_passes


def push(queue,t,truck,kinds,c):
    """P0 and P2 never receive unregistered orders."""
    require(all(j.scan<=t for j in queue),"future registration in visible signal")
    left=t-c["step"]
    right=t-c["ready"]
    recent=tuple(j for j in queue if left<j.scan<=right)
    a=tuple(j for j in recent if 2*j.scan<=left+right)
    b=tuple(j for j in recent if 2*j.scan>left+right)
    # Repeated rows represent projected box counts, never a real manifest.
    pressure=bool(recent and not area_passes(queue+recent,truck,kinds))
    sustained=bool(pressure and a and b and not area_passes(queue+a+a,truck,kinds)
                   and not area_passes(queue+b+b,truck,kinds))
    return dict(P0=pressure,P2=sustained)


def total_next_window(jobs,truck,kinds):
    """Only type quantities, mass and volume matter in the additional N1 experiment."""
    return not area_passes(jobs,truck,kinds)


def observe(case,scans,ref,k,c):
    b=ref[k]
    require(b["action"]=="WAIT" and b["ready"]==len(b["certified"])>0,"reference has no offer")
    eligible=b["budget"]>=2 and not b["meter"].get("touches") and b.get("fallback")!="CAP"
    departed={i for r in ref[:k] for i in r["sent"]}
    t=k*c["step"]
    def prefix(w):
        return tuple(Ticket(i,s,case.customers[i],*case.ledger[i])
                     for i,s in enumerate(scans,1) if s<=w and i not in departed)
    current=prefix(t)
    require([j.number for j in current if j.scan+c["ready"]<=t]==b["certified"],"initial queue")
    original=push(current,t,case.vehicle,case.kinds,c)
    future=prefix(t+c["step"]-c["ready"])
    original["N1"]=total_next_window(future,case.vehicle,case.kinds)
    return {tag:eligible and result for tag,result in original.items()}


def return_end(shadow,changed,k,h,clean=True):
    """Consume only records with k<=slot<=k+h. No original sample duration is needed."""
    require(h>=0 and k>=0,"invalid lookahead")
    left=set()
    right=set()
    delta=0
    for i in range(k,k+h+1):
        # If a simulated forecast ended before a certificate, it cannot authorize a launch.
        if i>=len(shadow) or i>=len(changed):
            break
        a,b=shadow[i],changed[i]
        require(a["slot"]==b["slot"]==i,"slot mismatch")
        if i==k and (a["sent"] or not b["sent"]):
            return None
        if clean and (a.get("unknown",0) or a.get("fallback")=="CAP" or b.get("unknown",0)
                      or b.get("fallback")=="CAP" or b.get("why") in ("RECOVER","BLOCKED","NO_TRUCK")):
            return None
        for r,prev in [(a,left),(b,right)]:
            require(not prev.intersection(r["sent"]),"repeated ticket")
            prev.update(r["sent"])
        delta+=bool(b["sent"])-bool(a["sent"])
        if not left<=right or (a["sent"] and set(a["sent"]).intersection(b["sent"]) and b["exit"]>a["exit"]):
            return None
        if delta==0 and left==right and i>k:
            return i
    return None


def join(reference,branches,h):
    """Commit the first closed block. Never consume global labels, weights or optima."""
    rows=[]
    used=[]
    k=0
    while k<len(reference):
        end=None
        if k in branches:
            # This cut also prevents the certificate checker from using post-window records.
            end=return_end(reference[:k+h+1],branches[k][:k+h+1],k,h)
        if end is None:
            rows.append(reference[k])
            k+=1
        else:
            rows.extend(branches[k][k:end+1])
            used.append([k,end])
            k=end+1
    return rows,used
