"""Check the bill -> lift -> vertical layer -> truck trace separately from the FIFO scheduler."""
from collections import Counter
from math import prod

from experiments.linyi_single_lane.source import check


def verify_goods(src, q, label, design, case):
    mode,levels,pressure=design["cases"][case]
    check(all(src[k]==q[k] for k in src if k not in ("pieces","mm","outer")), "source overwritten")
    n=src["pieces"]
    check(q["source_n"]==n and q["pieces"]==len(q["mass"])==q["per_register"]*n,"count")
    p=q["per_register"]
    expected=(mode!="legacy" and label in design["plate"]) or (mode=="including_template" and label in design["possible"])
    check(expected==q["panel"],"commodity rule")
    a,b,h=q["mm"]
    if expected:
        check([a,b]==design["small_mm" if mode=="small" else "base_mm"],"board footprint")
        check((h-1)*n*p*a*b<src["declared"]<=h*n*p*a*b,"pack height")
        if mode=="package":
            cap=n*a*b*design["limit_by_group_mm"]
            check((p-1)*cap<src["declared"]<=p*cap,"package count")
        else:
            check(p==1,"unrequested disassembly")
    else:
        check(p==1 and q["mm"]==src["mm"],"other product changed")
    for i in range(n):
        part=q["mass"][p*i:p*(i+1)]
        check(min(part)>0 and sum(part)==src["grams"]//n+int(i<src["grams"]%n),"original mass")
    check(q["outer"]==prod(q["mm"])*n*p>=src["declared"],"declared volume")
    next_index=0
    for col in q["columns"]:
        lo,hi=col["first"],col["end"]
        check(lo==next_index and 0<=lo<hi<=n*p and hi-lo<=levels,"contiguous pieces")
        check(col["mm"]==[a,b,(hi-lo)*h] and col["grossG"]==sum(q["mass"][lo:hi]),"column identity")
        if hi-lo>1:
            check(label in design["light"] and not src.get("no_stack",False)
                  and (hi-lo)*h<=3*min(a,b),"unauthorized stack")
            for j in range(lo,hi):
                check(sum(q["mass"][j+1:hi])<=pressure,"bearing limit")
        next_index=hi
    check(next_index==n*p,"missing piece")


def trip_layout(rows,t):
    """Return each lift at its own XYZ, in load sequence. Unload in reverse sequence."""
    m=t["vehicle"][0]
    length,payload=[(13000,30000000),(17500,40000000)][m]
    coords=iter(t["positions"])
    parked=[]
    lifts=[]
    total=mx=my=cube=0
    for i in t["ids"]:
        q=rows[i]
        a,b,h=q["mm"]
        for col in q["columns"]:
            uid,x,y,z=next(coords)
            check(uid==col["id"] and z==0 and 150<=x<=length-a-150 and 75<=y<=2375-b,"edges")
            for j in range(col["first"],col["end"]):
                g=q["mass"][j]
                check(0<g<=2000000 and z+h+85<=2900,"lift capacity or opening")
                check(z==0 or lifts[-1][0]==i and lifts[-1][3:6]==[x,y,z-h],"unsupported layer")
                # Previous columns are floor-supported solid prisms. The lower layers in
                # this column are below the travel height and exactly support this piece.
                for x0,x1,y0,y1,top in parked:
                    if y+b+50>y0 and y1+50>y:
                        check(x+a+50<=x0 or x1+50<=x,"overlap")
                        check(x+a<=x0 or z+85>=top,"swept path")
                lifts.append([i,j//q["per_register"],j,x,y,z,g])
                total+=g
                cube+=a*b*h
                mx+=g*(2*x+a)
                my+=g*(2*y+b)
                z+=h
            parked.append((x,x+a,y,y+b,z))
    check(next(coords,None) is None and cube<=length*2450*3000 and total<=payload,"truck capacity")
    check(2*length*total<=5*mx<=8*length*total and abs(my-2450*total)<=400*total,"mass center")
    check(total==sum(rows[i]["grams"] for i in t["ids"]),"load weight")
    return lifts


def audit(rows,record):
    check([q["i"] for q in rows]==list(range(len(rows))),"bill sequence")
    times={}
    free={}
    prev=-1
    dock_free=0
    total=Counter()
    costs=Counter()
    tickets=[]
    for t in record["trips"]:
        m,j=token=tuple(t["vehicle"])
        call=t["call"]
        check(m in (0,1) and j in (0,1) and call%14400==0 and call>prev
              and free.get(token,0)<=call,"fleet/calendar")
        cargo=[rows[k] for k in t["ids"]]
        check(cargo and all(q["scan"]+1800<=call for q in cargo),"future cargo")
        t["lifts"]=trip_layout(rows,t)
        work=415+30*len(t["lifts"])
        arrival=call+1800
        dock=max(arrival+45,dock_free)
        end=dock+work
        free[token]=end+172800
        check([arrival,dock,end,free[token]]==[t[k] for k in ("arrival","dock","exit","free")],"clock")
        fee=dict(transport=[730000,823048][m],
                 freight_wait=sum((call-r["scan"]-1800+17)//18 for r in cargo),
                 vehicle_wait=(5*(dock-arrival)+2)//3,work=work+90)
        check(t["cost"]==fee,"amount")
        costs.update(fee)
        dock_free,prev=end,call
        total["lifts"]+=len(t["lifts"])
        total["stacked_lifts"]+=sum(l[5]>0 for l in t["lifts"])
        tickets.extend(t["ids"])
        for k in t["ids"]:
            times[k]=end
    check(Counter(tickets+record["unresolved"])==Counter(range(len(rows))),"unserved/duplicate")
    check(tickets==sorted(tickets),"FIFO")
    status=["held" if i not in times else "timely" if times[i]-q["scan"]<=172800 else "late"
            for i,q in enumerate(rows)]
    total.update(status)
    desc={k:total[k] for k in ("timely","late","held","lifts","stacked_lifts")}
    desc.update(trips=len(record["trips"]), cost_fen=dict(costs), on_time_all=total["timely"]==len(rows),
                held_g=sum(rows[k]["grams"] for k in record["unresolved"]),
                moves_required=sum(q["pieces"] for q in rows), columns=sum(len(q["columns"]) for q in rows),
                changed_dims=sum(q["panel"] for q in rows),
                stack_orders=sum(len(q["columns"])<q["pieces"] for q in rows),
                area=sum(q["area"] for q in rows), excess=sum(q["outer"]-q["declared"] for q in rows))
    return desc,status
