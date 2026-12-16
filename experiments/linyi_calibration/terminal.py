"""D1: rebuild complete batches and all remaining cargo after each unload."""
from collections import Counter,defaultdict
from experiments.linyi_continuous import loading
from experiments.linyi_service import strip
from . import accounts, trips
from .archive import check
from .corridor import DAY,OFFSET
from .pack import ceil

def validate_legs(bills,layout,truck):
    """Independent original-coordinate unload. The cost of a failed later leg cannot be ignored."""
    stops=[x["stop"] for x in bills]
    check(stops==sorted(stops,reverse=True) and len({x["lane"] for x in bills})==1,"stop order")
    units=[u for b in bills for u in loading._units(b)]
    placed=layout["placements"]
    check(len(units)==len(placed),"placement count")
    pos=[[x["unit_id"],x["x_mm"],x["y_mm"],x["z_mm"]] for x in placed]
    for u,a in zip(units,placed,strict=True):
        check(u["id"]==a["unit_id"] and u["mm"]==a["mm"] and u["grossG"]==a["mass_g"] and
              u["order_id"]==a["order_id"],"unit identity")
    remaining=[]
    for stop in sorted(set(stops)):
        n=sum(len(b["units"]) for b in bills if b["stop"]>=stop)
        # Recheck reverse-path accessibility and full support on the unrepositioned prefix.
        cg=strip.projected(units[:n],truck,pos[:n])
        remaining.append(dict(stop=stop,projection=cg,beforeUnits=n,
            aboardG=sum(x["grossG"] for x in units[:n]),
            drop=[int(b["id"]) for b in reversed(bills) if b["stop"]==stop]))
    return remaining

def rebuild(data,arm,result,clock,bills,stream):
    truck=data["truck"];rules=data["rules"]
    ticks=set(clock)
    tickets,pending=trips._tickets(data,arm,result,ticks)
    slots=[0]*truck["quantity"]
    groups=defaultdict(lambda:defaultdict(list))
    refusals=Counter()
    for ready,i in pending:
        row=stream[i]
        b=bills[data["stream"][i][1]]
        check(arm["full"] and b["gateAssumption"]=="FACTORY_AND_RESTRAINT_PASS" and b["bulk"]
             and not b["hard"] and not b["realClearance"],"declaration state")
        review=(row["day"]+1)*DAY+OFFSET
        if ready>review:
            check(tickets[i].trip==-1 and tickets[i].call>=ready,"missed review")
            refusals["latePreparationOrders"]+=1
            continue
        check(review in ticks and tickets[i].call>=review,"early release")
        groups[review][b["lane"] if arm["corridor"] else b["stop"]].append(i)
    accepted=[]
    for now,batches in sorted(groups.items()):
        for batch in sorted(batches.values(),key=min):
            ordered=sorted(batch)
            ordered.sort(key=lambda i:tickets[i].template["stop"],reverse=True)
            obj=[dict(tickets[i].template,id=str(i)) for i in ordered]
            check(len({stream[i]["base"] for i in ordered})==len(ordered),"template reuse")
            token=next((k for k,t in enumerate(slots) if t<=now),None)
            net=sum(x["netFreightFen"] for x in obj)
            gross=sum(x["freightFen"] for x in obj)
            layout=loading.plan(obj,truck)
            if token is None:
                code="noCapacity"
            elif not layout or layout["count"]!=len(ordered):
                code="incompleteLayout"
            else:
                legs=validate_legs(obj,layout,truck)
                if not all(x["projection"]["centered"] for x in legs):
                    code="afterUnload"
                elif net-truck["cost_fen"]<rules["target"]:
                    code="belowTarget"
                else:
                    code=None
            if code:
                check(all(tickets[i].trip==-1 for i in ordered),"ineligible departure")
                refusals[code]+=1
                continue
            j=len(accepted)
            check(j<len(result["trips"]),"missing trip")
            trip=result["trips"][j]
            end=trips._checked_trip(trip,j,ordered,now,token,layout,tickets,truck,rules,ticks)
            slots[token]=end+truck["turn_s"]
            accepted.append(dict(trip,legs=legs,load_plan=layout,token_free_s=slots[token],
                vehicle_cost_fen=truck["cost_fen"],net_margin_fen=net-truck["cost_fen"],
                gross_margin_fen=gross-truck["cost_fen"],scan_to_exit_s=[end-tickets[i].scan for i in ordered]))
    check(len(accepted)==len(result["trips"]) and sum(len(t["ids"]) for t in accepted)==result["own"],
          "trip reconciliation")
    return trips._aggregate(data,accepted,dict(refusals),rules["deadline"])

def complete(trips_raw,roads,policy,link=3600):
    """Post hoc arrival proxy only. Includes equipment travel back after every fork cycle."""
    check(type(link) is int and link>=0,"connection time")
    byid={}
    for trip in trips_raw:
        start=trip["exit"]
        prior=None
        placed=trip["load_plan"]["placements"]
        remaining=len(placed)
        for leg in trip["legs"]:
            road=roads[leg["stop"]]
            raw=start+road["seconds"]
            arrive=raw if prior is None else max(raw,prior+link)
            ids=leg["drop"]
            units=[u for u in reversed(placed) if int(u["order_id"]) in ids]
            work=45+90+240+40+sum(u["load_s"] for u in units)
            remaining-=len(units)
            check(remaining+len(units)==leg["beforeUnits"] and units==list(
                reversed(placed[remaining:remaining+len(units)])),"unload accessibility")
            prior=arrive+work
            # One unloading team of two people. Charge the full service dwell at the standing rate.
            labor=ceil(work*policy["labor_fen_per_person_hour"]*2,3600)
            vehicle=ceil(work*policy["vehicle_wait_fen_per_truck_hour"],3600)
            mass={i:sum(u["mass_g"] for u in units if int(u["order_id"])==i) for i in ids}
            laborPart=accounts.share(labor,ids,mass)
            standPart=accounts.share(vehicle,ids,mass)
            leg.update(baseProxy=raw,pairs=road["pairs"],arrivalProxy=arrive,serviceS=work,
                        complete=prior,dropUnits=len(units),remainingUnits=remaining,
                        unloadFen=labor,stopFen=vehicle)
            for i in ids:
                check(i not in byid,"duplicate unloading")
                byid[i]=dict(complete=prior,unloadFen=laborPart[i],stopFen=standPart[i])
        check(remaining==0,"cargo remains on board")
    return byid
