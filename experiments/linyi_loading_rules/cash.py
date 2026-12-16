"""Paired customer, packaging and carrier ledgers. All monetary fields are integer fen."""
from collections import Counter, defaultdict
from .physical import box_attrs,carton,need

OPTIONS=("OLD","C36","C65")


def wait(seconds,rate=200):
    need(type(seconds) is int and seconds>=0,"negative waiting time")
    return (seconds*rate+3599)//3600


def buy(v,g,rate):
    need(all(type(a) is int and a>0 for a in (v,g,*rate)) and len(rate)==2,"purchased space")
    q=max(v,3200*g)*rate[0]
    unit=3200000000*rate[1]
    return (2*q+unit)//(2*unit)


def bill(indices, prices, local):
    members=list(indices)
    need(len(members)==len(set(members)) and all(0<=i<len(prices) for i in members),"manifest")
    return max(sum(prices[i] for i in members),12090+2*sum(local[i]["work"] for i in members)) if members else 0


def rebate(ids, buses, prices, local):
    chosen=set(ids)
    need(ids and len(chosen)==len(ids) and all(0<=i<len(local) for i in ids),"withdrawal")
    owners={local[i]["bus"] for i in chosen}
    total=after=empty=0
    for b in owners:
        original=buses[b]["ids"]
        need(all(i in original for i in ids if local[i]["bus"]==b) and all(local[i]["bus"]==b for i in original),
             "no double withdrawal")
        kept=[i for i in original if i not in chosen]
        total+=bill(original,prices,local)
        after+=bill(kept,prices,local)
        empty+=not kept
    need(after<=total,"negative refund")
    return dict(bills=len(owners),empty=empty,before=total,after=after,refunded=total-after,
                purchase=sum(prices[i] for i in chosen))


def stream_check(ps,model,records,ext,local,buses,rate):
    need(len(local)==len(ext)==len(model["stream"])==41334 and
         len(ps)==len(records)==1399 and len(buses)==11553, "flow scope")
    seen=set()
    group=defaultdict(list)
    for i,((arrival,j),a,b) in enumerate(zip(model["stream"],ext,local,strict=True)):
        k=j%len(ps)
        p=ps[k]
        key=(b["day"],k)
        need(b["i"]==a["i"]==i and b["day"]==a["day"]==arrival//86400 and
             a["base"]==b["base"]==p["id"] and a["arrival"]==b["arrival"]==arrival and
             a["point"]==b["point"]==p["stop"] and a["net"]==b["net"]==p["netFreightFen"] and
             a["qty"]==b["qty"]==p["pieces"] and a["order"]==b["order"] and
             a["first"]==b["first"]==(key not in seen)==(j<len(ps)) and not a["prepared"],"same stream")
        seen.add(key)
        need(b["prepared"]==(b["first"] and records[k]["gate"] in ("L1","LM","B1","BM","K","F")),"eligibility")
        for row in (a,b):
            need(row["arrival"]<=row["unload"]<=row["scan"]<=row["ready"]<=row["call"]<row["handover"]
                 <=row["exit"]<=row["limit"]==row["scan"]+172800 and row["trip"]==-1
                 and row["penalty"] is None and row["safetyCertified"] is False and not row["late"], "clock and responsibility")
            need(row["book"]==p["packed" if row["prepared"] else "raw"] and
                 row["price"]==buy(*row["book"][:2],rate) and row["transfer"]==2000 and
                 row["packing"]==(records[k]["modelPackFen"] if row["prepared"] else 0),"order price")
            need([row[k] for k in ("preWait","readyWait","postWait")]==[
                wait(row["unload"]-arrival),wait(row["call"]-row["ready"]),wait(row["exit"]-row["handover"])],
                "waiting charge")
        if b["prepared"]:
            group[b["day"],b["point"]].append(i)
            need(model["templates"][k]["paid"]==b["paidS"]-b["work"],"work link")
    need(len(group)==640 and sum(map(len,group.values()))==3697,"prepared denominator")
    claimed=set()
    prices=[r["price"] for r in local]
    for j,x in enumerate(buses):
        ids=x["ids"]
        need(x["bus"]==j and ids and not claimed.intersection(ids) and
             all(local[i]["bus"]==j and local[i]["exit"]==x["departure"] for i in ids)
             and x["purchase"]+x["topup"]==bill(ids,prices,local),"old departures")
        claimed.update(ids)
    need(len(claimed)==len(local),"coverage")
    return [group[k] for k in sorted(group)]


def reset(ps,records,model,local,buses,prior,rate,variant):
    """Frozen departure membership and payroll. No time savings credited to later orders."""
    previous=prior["cases"]["LOCAL"]["finance"]
    ref=prior["cases"]["EXT"]["finance"]
    prices=[]
    delta=Counter({k:0 for k in ["changed","cash","extraSec","grams","cube","price","topup","net"]})
    adjusted=[]
    for i,r in enumerate(local):
        j=model["stream"][i][1]
        price=r["price"]
        if r["prepared"] and carton(records[j]["gate"],variant):
            v,g,mat,released=box_attrs(ps[j],records[j],variant)
            jobs=model["bulk"][str(j)]["jobs"]
            need(sum(2*job["seconds"] for job in jobs if job["op"]=="REPACK")==released and
                 mat==0 and v<=r["book"][0] and g<=r["book"][1],"staff release")
            price=buy(v,g,rate)
            need(price<=r["price"],"invalid volume reduction")
            adjusted.append(dict(i=i,j=j,gate=records[j]["gate"],volume=v,grams=g,
                                 material=r["packing"],saved=r["price"]-price,old=r["price"]))
            delta.update(changed=1,cash=r["packing"]-mat,extraSec=released,grams=r["book"][1]-g,
                         cube=r["book"][0]-v,price=r["price"]-price,net=r["net"])
        prices.append(price)
    bills=[]
    for b in buses:
        before=b["purchase"]+b["topup"]
        charge=bill(b["ids"],prices,local)
        p=sum(prices[i] for i in b["ids"])
        need(before>=charge>=p,"minimum payment")
        if p!=b["purchase"]:
            bills.append(dict(bus=b["bus"],old=before,new=charge,priceDrop=b["purchase"]-p,netDrop=before-charge))
            delta.update(topup=charge-p-b["topup"])
    need(delta["price"]==sum(r["priceDrop"] for r in bills) and
         delta["price"]-delta["topup"]==sum(r["netDrop"] for r in bills)>=0,"floor identity")
    net=sum(x["net"] for x in local)
    shifts=max(90,(max(x["handover"] for x in local)+28799)//28800)
    costs={k:sum(r[k] for r in local) for k in ("preWait","readyWait","postWait","packing","transfer")}
    costs.update(price=sum(prices),topup=delta["topup"]+sum(b["topup"] for b in buses),salary=shifts*835200)
    costs["packing"]-=delta["cash"]
    profit=net-sum(costs.values())
    seconds=sum(r["paidS"] for r in local)-delta["extraSec"]
    direct=profit+costs["salary"]-seconds
    need(net==ref["revenue"]==previous["revenue"] and
         profit==previous["profit"]+delta["cash"]+delta["price"]-delta["topup"] and
         direct-previous["directOnly"]==profit-previous["profit"]+delta["extraSec"],"paired cost closure")
    count=sum(carton(r["gate"],variant) for r in records)
    need(count=={"OLD":0,"C36":36,"C65":65}[variant],"carton scope")
    summary=dict(box=variant,templates=count,changed=delta["changed"],grossRemovedG=delta["grams"],
       cubeRemovedMm3=delta["cube"],netAffected=delta["net"],materialSaving=delta["cash"],
       jobSeconds=delta["extraSec"],priceDrop=delta["price"],floorRise=delta["topup"],
       absorbed=sum(x["netDrop"]==0 for x in bills),busesChanged=len(bills),
       cashOnSlot=delta["price"]-delta["topup"],profit=profit,direct=direct,payroll=costs["salary"],
       costs=costs,net=net,gain=profit-previous["profit"],againstExt=profit-ref["profit"],
       ifNoReprice=previous["profit"]+delta["cash"],afterWorkChange=direct-previous["directOnly"],
       unchargedHold=delta["extraSec"],newApproval=None,minutesReassigned=False)
    return summary,prices,adjusted,bills


def restate(group, raw, ps,records,model,local,buses,prices,variant):
    """Withdraw a whole day-point group, never several groups together."""
    lot=raw["lot"]
    need(group==lot["ids"] and len(group)==lot["tickets"],"lot order")
    cargo=[local[i] for i in group]
    indices=[model["stream"][i][1] for i in group]
    lines=[(i,ps[j],records[j]) for i,j in zip(group,indices)]
    mark=rebate(group,buses,prices,local)
    if variant=="OLD":
        need(all(lot[k]==v for k,v in mark.items()),"original refund")
    call=lot["day"]*86400+14400
    work=415+sum(sum(u["times"].values()) for _,p,_ in lines for u in p["units"])
    finish=call+1845+work
    state=next((s for bad,s in ((max(x["ready"] for x in cargo)>call,"NOT_READY"),
           (min(x["call"] for x in cargo)<call,"ALREADY_STARTED"),
           (min(x["limit"] for x in cargo)<finish,"LATE")) if bad),"OK")
    need(state==lot["clock"] and (call,work,finish)==(lot["call"],lot["service"],lot["finish"]) and
         all(r["day"]+1==lot["day"] and r["point"]==lot["point"] for r in cargo) and
         lot["net"]==sum(r["net"] for r in cargo), "timeline")
    move=dict(**mark,net=lot["net"],finish=finish,state=state,call=call,work=work,
              slack=min(x["limit"]-finish for x in cargo),digestDay=lot["day"])
    if state=="OK":
        avoided=sum(x["transfer"]+x["readyWait"]+x["postWait"] for x in cargo)
        new=sum(wait(call-x["ready"])+wait(finish-call) for x in cargo)
        pre=sum(x["preWait"]+x["paidS"]-x["work"] for x in cargo)
        for _,p,r in lines:
            _,_,pack,release=box_attrs(p,r,variant)
            pre+=pack-release
        change=new+wait(45,6000)+wait(work,6000)+2*work
        audit=pre+change+2*work
        move.update(beforeCall=pre,avoid=avoided,newWait=new,direct=audit,additional=change,
            released=sum(x["work"] for x in cargo),netSeconds=sum(finish-x["exit"] for x in cargo))
        if variant=="OLD":
            need((avoided,new,pre,change,audit)==tuple(lot[k] for k in (
                 "avoided","newWait","alreadyPaid","ownChange","workAudit")), "original work")
    return move,lines


def quote(account,fee):
    if account["state"]!="OK":
        return None
    base=account["avoid"]-account["additional"]
    full=base+account["refunded"]
    margin=account["net"]-fee
    balance=margin-account["direct"]
    return dict(save=full-fee,noRefund=base-fee,breakEven=full,marginA=margin,marginB=None,
                marginStar=balance,strictFee=full-1,minimumRefund=max(0,fee-base+1),
                directSave=full-fee+account["released"]-2*account["work"],
                joint=full>fee and margin>=300000 and balance>=0,actualDecision=False)
