"""Independent nominal fixed-position and per-withdrawal checks. No service imports."""
from math import prod
from collections import defaultdict, Counter
from .atoms import need


def positions(items, vehicle):
    """No-rearrangement check. Recompute moments from per-piece grid and serial allocation."""
    l,w,h=vehicle["mm"]
    dw,dh=vehicle["door_mm"]
    spans=sum(u["mm"][0]+50 for p in items for u in p["units"])-50
    edge=(l-spans)//2+spans
    mass=cube=mx=my=dx=dy=load=0
    clear=True
    for p in items:
        n=p["pieces"]
        per,extra=divmod(p["weightG"],n)
        seq=0
        for u in p["units"]:
            a,b,c=u["mm"]
            x=edge-a
            y=(w-b)//2
            clear=clear and x>=150 and edge<=l-150 and 2*y>=w-dw+100 and 2*(y+b)<=w+dw-100
            clear=clear and c+u["liftMm"]<=min(dh,h)
            edge=x-50
            need(seq+1==u["first"] and seq+u["pieces"]==u["last"],"serial")
            nx,ny,nz=u["grid"]
            sx,sy,sz=u["articleMm"]
            need(nx*ny*nz>=u["pieces"] and nx*sx<=a and ny*sy<=b and nz*sz<=c,"declared grid")
            g=u["tareG"]
            for ix in range(u["pieces"]):
                weight=per+int(seq<extra)
                posX=(a-nx*sx)//2+(ix%nx)*sx
                posY=(b-ny*sy)//2+((ix//nx)%ny)*sy
                dx+=weight*(2*posX+sx-a)
                dy+=weight*(2*posY+sy-b)
                seq+=1
                g+=weight
            need(g==u["grossG"],"gross mass")
            mx+=g*(2*x+a)
            my+=g*(2*y+b)
            mass+=g
            cube+=prod(u["mm"])
            load+=sum(u["times"][k] for k in ("POSITION","PRESENT","LOAD"))
        need(seq==n,"missing item")
    for moment,lateral in ((mx,my),(mx+dx,my+dy)):
        clear=clear and 2*l*mass<=5*moment<=8*l*mass and abs(lateral-w*mass)<=400*mass
    return mass,cube,spans,load,clear


def charge(rows,ids):
    if not ids:
        return 0
    return max(sum(rows[i]["price"] for i in ids),12090+sum(2*rows[i]["work"] for i in ids))


def audit(rows,buses,ps,model,vehicles,raw,summary):
    expected=defaultdict(list)
    for i,x in enumerate(rows):
        if x["prepared"]:
            expected[x["day"],x["point"]].append(i)
    need(len(expected)==len(raw)==summary["groups"],"group count")
    stats=[Counter() for _ in vehicles]
    valid=[[] for _ in vehicles]
    checks=0
    for n,(key,r) in enumerate(zip(sorted(expected),raw),1):
        d,point=key
        a=r["lot"]
        ids=expected[key]
        need(r["group"]==n and a["ids"]==ids and a["day"]==d+1 and a["point"]==point and
             len(r["cases"])==len(vehicles) and len(ids)==a["tickets"],"group content")
        shipment=[rows[i] for i in ids]
        profiles=[ps[model["stream"][i][1]] for i in ids]
        call=86400*d+100800
        cash=0
        removed=set(ids)
        invoices=sorted({x["bus"] for x in shipment})
        need(sorted(b["bus"] for b in r["bills"])==invoices, "invoice set")
        for q in r["bills"]:
            base=set(buses[q["bus"]]["ids"])
            old=charge(rows,base)
            keep=charge(rows,base-removed)
            need((old,keep,old-keep)==(q["before"],q["after"],q["refunded"]),"group refund")
            cash+=old-keep
        need(cash==a["refunded"] and a["call"]==call and
             a["purchase"]==sum(x["price"] for x in shipment) and
             a["net"]==sum(x["net"] for x in shipment),"lot bill")
        for j,(v,case) in enumerate(zip(vehicles,r["cases"])):
            g,c,span,load,geometry=positions(profiles,v)
            elapsed=415+load
            exit=call+1845+elapsed
            need((g,c,span,elapsed,exit)==(a["g"],a["v"],a["span"],a["service"],a["finish"]) and
                 case["fee"]==v["cost_fen"] and case["length"]==v["mm"][0] and
                 a["minSlack"]==min(x["scan"]+172800-exit for x in shipment),"fixed vehicle")
            failures=[(max(x["ready"] for x in shipment)>call,"NOT_READY"),
                      (min(x["call"] for x in shipment)<call,"ALREADY_STARTED"),
                      (a["minSlack"]<0,"LATE"),(g>v["payload_g"],"MASS"),
                      (c>v["limit_mm3"],"CUBE"),(span>v["mm"][0]-300,"SPAN"),(not geometry,"GEOMETRY")]
            state=next((reason for invalid,reason in failures if invalid),"OK")
            need(state==case["state"],"independent placement")
            stats[j][state]+=1
            if state!="OK":
                need("save" not in case,"blocked quote")
                continue
            checks+=1
            # Delta accounting uses the actual old waits, including the handover queue.
            orig=sum(x["readyWait"]+x["postWait"]+2000 for x in shipment)
            new=sum(-(-(call-x["ready"])//18)-(-(exit-call)//18) for x in shipment)
            paid=sum(x["paidS"]-x["work"]+x["preWait"]+x["packing"] for x in shipment)
            vehicle=75-(-(elapsed*5)//3)
            fee=v["cost_fen"]
            saved=orig+cash-new-vehicle-2*elapsed-fee
            profit=a["net"]-fee-new-paid-vehicle-4*elapsed
            direct=saved-2*elapsed+sum(x["work"] for x in shipment)
            need([case[k] for k in ("save","noRefund","directSave","breakEven","marginA",
                 "marginB0","marginStar","minRefund","feeForTarget","bothCap")]==
                 [saved,saved-cash,direct,saved+fee,a["net"]-fee,a["net"]-fee,profit,
                  max(0,cash-saved+1),profit+fee-300000,min(saved+fee-1,profit+fee-300000)],"quoted delta")
            valid[j].append((saved,profit))
    for j,x in enumerate(summary["fleet"]):
        need(x["states"]==dict(stats[j]) and x["valid"]==len(valid[j]) and
             x["bestSave"]==max(s for s,_ in valid[j]) and
             x["both"]==sum(s>0 and p>=300000 for s,p in valid[j]),"lot summary")
    return dict(groups=len(expected),trials=len(raw)*len(vehicles),verified=checks,
                better=sum(s>0 for group in valid for s,_ in group))
