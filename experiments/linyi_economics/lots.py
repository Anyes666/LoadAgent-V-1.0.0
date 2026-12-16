"""One pre-existing day and destination lot at a time. No regrouping or scheduling."""
from collections import Counter, defaultdict
from .atoms import DAY, TARGET, TIMES, need, wait, totals


def recalculated(rows, bus, indices):
    """Best assumed refund. If at least one ticket remains, its whole fixed fee remains."""
    ids = bus["ids"]
    need(len(set(ids))==len(ids) and indices and len(set(indices))==len(indices)
         and set(indices)<=set(ids), "invalid withdrawal")
    removed=set(indices)
    old=sum(rows[i]["price"] for i in ids)
    extra=12090+2*sum(rows[i]["work"] for i in ids)
    need(all(rows[i]["bus"]==bus["bus"] and rows[i]["i"]==i for i in ids)
         and old==bus["purchase"] and extra==bus["extra"] and
         old+bus["topup"]==max(old,extra), "reference manifest")
    p=sum(rows[i]["price"] for i in removed)
    h=2*sum(rows[i]["work"] for i in removed)
    paid=max(old,extra)
    after=max(old-p,extra-h) if len(ids)>len(removed) else 0
    need(0<=after<=paid, "refund sign")
    return dict(bills=1,empty=int(not after),refunded=paid-after,purchase=p,
                before=paid,after=after,extra=extra,removedWork2=h)


def refund(rows,buses,ids):
    by_bus=defaultdict(list)
    for i in ids:
        by_bus[rows[i]["bus"]].append(i)
    lines = [dict(bus=b,**recalculated(rows,buses[b],sub)) for b,sub in by_bus.items()]
    return totals(lines,("bills","empty","refunded","purchase","before","after")),lines


def solo_comparison(rows,buses):
    """Show both directions of the single-removal fallacy with actual archived examples."""
    results=[]
    for b,ids in [(275,[843,907]),(70,buses[70]["ids"])]:
        together=recalculated(rows,buses[b],ids)
        alone=[recalculated(rows,buses[b],[i])["refunded"] for i in ids]
        need(len(alone)==2,"witness size")
        results.append(dict(bus=b,count=len(buses[b]["ids"]),solo=alone,
            combined=together["refunded"],empty=bool(together["empty"]),paid=together["before"],
            kept=together["after"],error=sum(alone)-together["refunded"]))
    need(results[0]["error"]>0>results[1]["error"], "witness sign")
    return results


def quote(row, fee, refund_fen):
    """Keep the salary paid. The second direct cost model replaces origin payroll."""
    need(0<=refund_fen<=row["refunded"] and fee>=0 and
         type(fee) is int and type(refund_fen) is int, "fee domain")
    k0=row["avoided"]-row["ownChange"]
    net=row["net"]
    bstar=net-row["workAudit"]-fee
    return dict(noRefund=k0-fee,save=k0+refund_fen-fee,
            directSave=k0+refund_fen-fee+row["handoffLabor"]-2*row["service"],
            minRefund=max(0,fee-k0+1),breakEven=k0+refund_fen,marginA=net-fee,
            marginB0=net-fee,marginStar=bstar,feeForTarget=net-row["workAudit"]-TARGET,
            bothCap=min(k0+refund_fen-1,net-row["workAudit"]-TARGET))


def clock(cargo, call, service):
    finish=call+1800+45+service
    if any(x["ready"]>call for x in cargo):
        return "NOT_READY",finish
    if any(x["call"]<call for x in cargo):
        return "ALREADY_STARTED",finish
    if any(x["limit"]<finish for x in cargo):
        return "LATE",finish
    return "OK",finish


def one_group(local,buses,model,ps,ids):
    cargo=[local[i] for i in ids]
    d,point=cargo[0]["day"],cargo[0]["point"]
    need(len(set(ids))==len(ids) and ids==sorted(ids) and
         all(x["prepared"] and x["point"]==point and x["day"]==d for x in cargo), "day lot")
    jx=[model["stream"][i][1] for i in ids]
    ts=[model["templates"][j] for j in jx]
    need(all(j<len(ps) and t["eligible"] and t["stop"]==point and t["paid"]==x["paidS"]-x["work"]
             for j,t,x in zip(jx,ts,cargo)), "prepared template identity")
    service=415+sum(t["load"] for t in ts)
    call=d*DAY+100800
    state,end=clock(cargo,call,service)
    e,bills=refund(local,buses,ids)
    a=dict(day=d+1,point=point,tickets=len(ids),ids=ids,call=call,service=service,finish=end,
           minSlack=min(x["limit"]-end for x in cargo),clock=state,
           afterReady=max(x["ready"] for x in cargo)-call,firstHandoff=min(x["call"] for x in cargo),
           g=sum(t["g"] for t in ts),v=sum(t["v"] for t in ts),span=sum(t["dx"] for t in ts)-50,
           net=sum(x["net"] for x in cargo),handoffLabor=sum(x["work"] for x in cargo),**e)
    if state=="OK":
        # Retain identical preparation, payroll and pre-unload waits on both sides.
        old=sum(x["transfer"]+x["readyWait"]+x["postWait"] for x in cargo)
        new=sum(wait(call-x["ready"])+wait(end-call) for x in cargo)
        common=sum(x["preWait"]+x["packing"]+x["paidS"]-x["work"] for x in cargo)
        gate=wait(45,6000)
        dock=wait(service,6000)
        a.update(avoided=old,newWait=new,alreadyPaid=common,gate=gate,dock=dock,
           ownChange=new+gate+dock+2*service,workAudit=common+new+gate+dock+4*service,
           deltaTime=sum(end-x["exit"] for x in cargo))
    return a,bills,list(zip(ids,[ps[j] for j in jx]))


def evaluate(local,buses,model,ps,fleet,audit):
    day_lots=defaultdict(list)
    for x in local:
        if x["prepared"]:
            day_lots[x["day"],x["point"]].append(x["i"])
    output=[]
    for n,key in enumerate(sorted(day_lots)):
        a,bills,lines=one_group(local,buses,model,ps,day_lots[key])
        cases=[]
        for truck in fleet:
            l,w,h=truck["mm"]
            state=a["clock"]
            if state=="OK":
                if a["g"]>truck["payload_g"]:
                    state="MASS"
                elif a["v"]>truck["limit_mm3"]:
                    state="CUBE"
                elif a["span"]>l-300:
                    state="SPAN"
                else:
                    proof=audit(truck,None,lines)
                    need((proof["massG"],proof["cubeMm3"],proof["loadS"]+415)==
                         (a["g"],a["v"],a["service"]) and not proof["safetyCertified"], "placement record")
                    state="OK" if proof["ok"] else "GEOMETRY"
            cost=truck["cost_fen"]
            branch=dict(length=l,fee=cost,state=state)
            if state=="OK":
                branch.update(quote(a,cost,a["refunded"]))
            cases.append(branch)
        output.append(dict(group=n+1,lot=a,bills=bills,cases=cases))
    need(sum(x["lot"]["tickets"] for x in output)==sum(x["prepared"] for x in local),
         "prepared scope")
    return output


def summarize(output,fleet):
    stats=[]
    for k,truck in enumerate(fleet):
        count=Counter(r["cases"][k]["state"] for r in output)
        ok=[(r["lot"],r["cases"][k],r["group"]) for r in output if r["cases"][k]["state"]=="OK"]
        def high(field):
            return max((b[field] for _,b,_ in ok),default=None)
        def example(field):
            if not ok:
                return None
            a,b,i=max(ok,key=lambda row:row[1][field])
            return dict(group=i,**{x:v for x,v in a.items() if x!="ids"},**b)
        stats.append(dict(length=truck["mm"][0],fee=truck["cost_fen"],groups=len(output),
           states=dict(count),valid=len(ok),tickets=sum(a["tickets"] for a,_,_ in ok),
           bestSave=high("save"),bestDirect=high("directSave"),highestPrice=high("breakEven"),
           highestTargetFee=high("feeForTarget"),bestJoint=high("bothCap"),
           cheaper=sum(b["save"]>0 for _,b,_ in ok),equal=sum(b["save"]==0 for _,b,_ in ok),
           margin=sum(b["marginStar"]>=TARGET for _,b,_ in ok),
           both=sum(b["save"]>0 and b["marginStar"]>=TARGET for _,b,_ in ok),
           fullBetter=sum(b["noRefund"]>0 for _,b,_ in ok),slower=sum(a["deltaTime"]>0 for a,_,_ in ok),
           lessRefund=sum(a["refunded"]<a["purchase"] for a,_,_ in ok),
           moreRefund=sum(a["refunded"]>a["purchase"] for a,_,_ in ok),
           best=example("save"),joint=example("bothCap")))
    return dict(groups=len(output),cases=sum(x["groups"] for x in stats),fleet=stats,
                timing=dict(Counter(r["lot"]["clock"] for r in output)),
                tickets=sum(r["lot"]["tickets"] for r in output),
                clockBlocked=sum(r["lot"]["tickets"] for r in output if r["lot"]["clock"]!="OK"),
                oneAtTime=True)
