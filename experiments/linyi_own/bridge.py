"""How much is the same company's add-on worth? Fixed cohort and cash bridge."""
from collections import Counter, defaultdict
from .archive import Run, check, read, dump
from .cohort import SOURCE, AUDITS, cohorts
from .ledger import ORDER_COST, TRIP_COST

PAIRS={"LOCAL":"EXT","OPEN":"BASE","BOOK":"BASE","ROOM":"BASE","BACK":"BASE","WROOM":"WBASE"}
GROUPS=(*ORDER_COST,*TRIP_COST,"topup","salary")
TERMS=("preWait","readyWait","postWait")
STABLE=("i","order","base","arrival","point","net","gross","qty","grams","cube")
BASE=("ref","day","call","baseNet","fee","baseTickets","stop","residual","baseRawG","baseRawV")


def signed_gain(old,new,keys):
    return {k:old[k]-new[k] for k in keys}


def signed(sum0,sum1):
    base=sum0["finance"]
    trial=sum1["finance"]
    check(sum0["n"]==sum1["n"] and sum0["baseBatchHash"]==sum1["baseBatchHash"] and
          base["revenue"]==trial["revenue"] and base["local"]["net"]==trial["local"]["net"],
          "different company revenue or base contracts")
    add=signed_gain(base["costs"],trial["costs"],GROUPS)
    gain=trial["profit"]-base["profit"]
    check(sum(add.values())==gain,"cash attribution")
    gates=dict(shipped=sum1["own"]>0,closed=sum1["n"]==sum1["own"]+sum1["external"],
        resources=True,withinDeadline=sum1["late"]+sum1["baseLate"]==0,
        ownGross=sum1["trips"]>0 and sum1["passes"]==sum1["trips"],
        capacityAssumed=sum1["supply"]["classShort"]==0 and sum1["supply"]["stockPass"],
        positive=trial["profit"]>0,improves=gain>0)
    return dict(gain=gain,items=add,directLaborGain=trial["directOnly"]-base["directOnly"],
        noTopupGain=gain-add["topup"],priorZeroGain=trial["ifZeroPrior"]-base["ifZeroPrior"],
        gates=gates,conditional=all(gates.values()),actualApproved=False)


def removed_bus(old_rows,target,b):
    # Freeze untouched service, including the residual hours of all other carriers.
    drop=[i for i in b["ids"] if i in target]
    check(drop and len(drop)==len(set(drop)),"removal ids")
    charge=sum(old_rows[i]["price"] for i in drop)
    freed=2*sum(old_rows[i]["work"] for i in drop)
    empty=len(drop)==len(b["ids"])
    remain=0 if empty else max(0,b["extra"]-freed-(b["purchase"]-charge))
    return dict(ids=drop,empty=empty,savedTopup=b["topup"]-remain,
                oldPaid=b["purchase"]+b["topup"],newPaid=b["purchase"]-charge+remain)


def pair(x,y,old_rows,new_rows,old_trips,new_trips,old_buses):
    bridge=signed(x,y)
    selected={i for t in new_trips for i in t["ids"]}
    check(len(selected)==y["own"] and len(new_rows)==x["n"] and not x["own"],"counterfactual partition")
    parts=Counter()
    other=Counter()
    focus=[]
    changed=Counter()
    cells=defaultdict(Counter)
    for z,w in zip(old_rows,new_rows,strict=True):
        check(all(z[k]==w[k] for k in STABLE),"unequal demand")
        owned=w["i"] in selected
        check(owned==(w["trip"]>=0),"uncredited ticket")
        gains=signed_gain(z,w,ORDER_COST)
        (parts if owned else other).update(gains)
        c=cells[z["day"]]
        c["signed"]+=sum(gains.values())
        c["focus" if owned else "others"]+=sum(gains.values())
        c["net"]+=w["net"]
        c["count"]+=1
        changed["shiftedStarts"]+=z["unload"]!=w["unload"]
        changed["shiftedScans"]+=z["scan"]!=w["scan"]
        changed["shiftedExits"]+=z["exit"]!=w["exit"]
        changed["shiftedOthers"]+=not owned and z["exit"]!=w["exit"]
        changed["otherMoreWait"]+=not owned and sum(gains[k] for k in TERMS)<0
        changed["otherLessWait"]+=not owned and sum(gains[k] for k in TERMS)>0
        if owned:
            focus.append(dict(i=w["i"],base=w["base"],day=w["day"],point=w["point"],net=w["net"],gross=w["gross"],
                qty=w["qty"],g=w["grams"],book=w["book"],waitS=w["call"]-w["ready"],
                shiftS=w["exit"]-z["exit"],before=z["exit"]-z["scan"],after=w["exit"]-w["scan"],
                gains=gains,onTicket=sum(gains.values()),paidDelta=w["paidS"]-z["paidS"],
                oldBus=z["bus"],oldScan=z["scan"],arrival=w["arrival"],scan=w["scan"],ready=w["ready"],
                call=w["call"],loadStart=w["loadStart"],loadEnd=w["loadEnd"],exit=w["exit"]))
    visits=[]
    for z,w in zip(old_trips,new_trips,strict=True):
        check(all(z[k]==w[k] for k in BASE) and not z["ids"],"base attribution mismatch")
        v=sum(z[k]-w[k] for k in TRIP_COST)
        cons=[t for t in focus if t["i"] in w["ids"]]
        change=sum(t["onTicket"] for t in cons)+v
        visits.append(dict(day=w["day"],call=w["call"],baseNet=w["baseNet"],ids=w["ids"],truckDelta=v,
            onTicket=sum(t["onTicket"] for t in cons),fixedRoster=change,
            direct=change-sum(t["paidDelta"] for t in cons)+z["dockLabor"]-w["dockLabor"],
            delayed=w["exit"]-z["exit"],scoreDelta=w["ownB"]-z["ownB"],dwell=w["vehicleQueue"]))
    trip_delta=sum(v["truckDelta"] for v in visits)
    payroll=bridge["items"]["salary"]
    topup=bridge["items"]["topup"]
    check(all(parts[k]+other[k]==bridge["items"][k] for k in ORDER_COST),"partition mismatch")
    check(trip_delta==sum(bridge["items"][k] for k in TRIP_COST),"trip charges mismatch")
    values=dict(ownShipment=sum(parts.values()),otherOrders=sum(other.values()),trip=trip_delta,topup=topup,salary=payroll)
    check(sum(values.values())==bridge["gain"],"pairing residual")
    # Remove only moved shipments from the previous manifests, with no re-batching.
    moved=[removed_bus(old_rows,selected,old_buses[k]) for k in sorted({t["oldBus"] for t in focus})]
    check(sorted(i for b in moved for i in b["ids"])==sorted(selected),"unremoved ticket")
    saved=sum(b["savedTopup"] for b in moved)
    check(parts["price"]+saved==sum(b["oldPaid"]-b["newPaid"] for b in moved),"external payable")
    ticket=sum(v["fixedRoster"] for v in visits)
    check(ticket==sum(parts.values())+trip_delta,"own ledger")
    fixed=None
    if selected:
        fixed=dict(noRebatch=ticket+saved,nonRefundable=ticket-parts["price"],priorTopupImpact=saved,
            underlying=ticket,perSecond=sum(v["direct"] for v in visits)+saved,
            movedBuses=len(moved),emptied=sum(b["empty"] for b in moved),
            rebatchAndQueues=bridge["gain"]-ticket-saved)
    return dict(**bridge,components=values,ownItems=dict(parts),otherItems=dict(other),changed=changed,
        fixed=fixed,distinctTemplates=len({b["base"] for b in focus})),dict(focus=focus,visits=visits,
           byArrivalDay=dict(sorted(cells.items())),oldBusRemoval=moved)


def run():
    with Run("bridge","bridge",SOURCE+["bridge.py"],targets=PAIRS) as r:
        results={}
        for d,ss in cohorts(r).items():
            tag=AUDITS[d]
            r.note(f"Matching revenue rights and cohort expenses for {d} d")
            def get(folder,k):
                return read(r.get(tag,folder+"/"+k+".json","audit"))
            data={}
            for ref in ("EXT","BASE","WBASE"):
                z,b,t=[get(k,ref) for k in ("tickets","carrier","own")]
                for key,before in PAIRS.items():
                    if ref!=before:
                        continue
                    w=get("tickets",key)
                    summary,priv=pair(ss[ref],ss[key],z,w,t,get("own",key),b)
                    data[key]=dict(prior=ref,**summary)
                    dump(r.private/f"matches/{d}_{key}.json",priv,True)
                    del w
                del z,b
            win,miss=data["ROOM"]["gain"],data["BACK"]["gain"]
            check(win>miss and win>0>miss,"expected-value projection not bracketed")
            p=-(-(-miss*10000)//(win-miss))
            check(miss*(10000-p)+p*win>=0 and miss*(10001-p)+(p-1)*win<0,"payment threshold")
            repeated=ss["WBASE"]["finance"]["profit"]-ss["EXT"]["finance"]["profit"]
            gain=ss["WROOM"]["finance"]["profit"]-ss["EXT"]["finance"]["profit"]
            check(repeated+data["WROOM"]["gain"]==gain,"income ownership")
            results[d]=dict(pairs=data,probabilityBreakEvenBps=p,minProbabilityExact=[-miss,win-miss],
                       oneOffBase=ss["BASE"]["finance"]["profit"]-ss["EXT"]["finance"]["profit"],
                       contractedBase=repeated,totalVsEXT=gain,allSuccess=win,allFailed=miss)
        dump(r.out/"bridge.json",dict(results=results,release=False))


if __name__=="__main__":
    run()
