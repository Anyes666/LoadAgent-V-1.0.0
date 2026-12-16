"""Post hoc feasibility bounds on frozen manifests. Never changes calls, loads or engine inputs."""
from collections import Counter, defaultdict
from .batch import Trial, HERE, ROOT, check, dump, read


def shortfall(latest, wave, offers):
    """Necessary condition on a prefix of vehicle deadlines, not a policy or a feasible assignment."""
    check(type(wave) is int and wave>0 and type(offers) is int and offers>0,"wave inputs")
    due=Counter()
    for s in latest:
        check(type(s) is int,"call deadline must be seconds")
        due[max(0,s//wave)]+=1
    cumulative=0
    rows=[]
    for j in sorted(due):
        cumulative+=due[j]
        rows.append(dict(wave=j,byS=j*wave,due=cumulative,maxCalls=j*offers,
                         deficit=max(0,cumulative-j*offers)))
    return dict(minLateTrucks=max((r["deficit"] for r in rows),default=0),prefix=rows)


def partition(deadline,close,call,tail,exit_s):
    check(0<=close<=call and tail>0 and call+tail<=exit_s,"invalid downstream chain")
    if deadline<close+tail:
        return "atWave"
    if deadline<call+tail:
        return "laterOffer"
    if deadline<exit_s:
        return "afterCall"
    return "timely"


def channel(p,trip,units):
    rows=[("BOOK",p["responseS"]),("INBOUND",p["approachS"]),("CHECKIN",p["checkS"]),
          ("BACK",p["backS"]),("PREPARE",p["prepareS"])]
    check(bool(trip["units"]),"empty trip")
    for pos,key in enumerate(trip["units"]):
        u=units[key]
        check(u["carrier"]==trip["carrier"],"carrier drift")
        times=u["times"]
        sequence=(("PRESENT",times["PRESENT"]),("LOAD",p["palletLoadS"][pos])) if u["carrier"]=="PALLET" else (
            ("FORM_PRESENT",times["FORM_PRESENT"]),("FORM_LOAD",times["FORM_LOAD"]))
        rows.extend([("POSITION",times["POSITION"]),*sequence])
    rows.extend([("SECURE",p["secureS"]),("EXIT",p["exitS"])])
    check(all(type(s) is int and s>0 for _,s in rows),"service duration")
    return rows


def analyze(p,row,units,summary):
    jobs=defaultdict(list)
    for owner,step,_,start,end,_ in row["ops"]:
        jobs[owner].append((step,start,end))
    tickets={b["id"]:b for b in row["orders"]}
    memo={}
    ticket_counts=Counter()
    vehicle_counts=Counter()
    for tr in row["trips"]:
        key=tr["id"]
        plan=channel(p,tr,units)
        events=sorted(jobs[key],key=lambda a:a[1])
        check([(k,b-a) for k,a,b in events]==plan,"service sequence")
        check(events[0][1]==tr["call"] and events[-1][2]==tr["exit"] and
              all(x[2]<=y[1] for x,y in zip(events,events[1:])),"parallel or missing duty")
        close,call=tr["close"],tr["call"]
        tail=sum(v for _,v in plan)
        check(close>=p["waveS"] and close%p["waveS"]==call%p["waveS"]==0,"invalid offer wave")
        deadlines={b:tickets[b]["scan"]+p["deadlineS"] for b in tr["orders"]}
        gate=min(deadlines.values())
        def classify(s):
            return partition(s,close,call,tail,tr["exit"])
        per_ticket={b:classify(s) for b,s in deadlines.items()}
        check((classify(gate)=="timely")==all(v=="timely" for v in per_ticket.values()),"vehicle vs order")
        memo[key]=dict(minimumS=tail,firstDueS=gate,latestCallS=gate-tail,
                       lastWaveS=max(0,(gate-tail)//p["waveS"])*p["waveS"],
                       closeS=close,callS=call,exitS=tr["exit"],phase=classify(gate),perTicket=per_ticket,
                       nonServiceS=tr["exit"]-call-tail)
        ticket_counts.update(per_ticket.values())
        vehicle_counts[classify(gate)]+=1
    bound=shortfall([v["latestCallS"] for v in memo.values()],p["waveS"],p["offers"])
    late=len(memo)-vehicle_counts["timely"]
    check(len(memo)==summary["trips"] and late>=bound["minLateTrucks"],"invalid deadline lower bound")
    check(ticket_counts["timely"]==summary["timely"] and sum(ticket_counts.values())==
          summary["timely"]+summary["late"],"ticket partition")
    elapsed=[x["minimumS"] for x in memo.values()]
    return dict(fixedTrips=len(memo),vehiclesWithLate=late,ordersByPhase=ticket_counts,trucksByPhase=vehicle_counts,
                minimumTailRangeS=[min(elapsed,default=None),max(elapsed,default=None)],**bound),memo


def run(t,refs,rebuilt):
    required=["payload.json","money.json","roads.json","fixture_profiles.json","summary.json"]
    _,p,m=t.upstream(refs["prepared"],required)
    _,_,r=t.upstream(rebuilt,required)
    stable={k:m["private_hashes"].get(k,m["outputs"].get(k))==r["private_hashes"].get(k,r["outputs"].get(k))
            for k in required}
    check(all(stable.values()),"derived inputs changed")
    pub,_,_=t.upstream(refs["verified"],["summary.json","verification.json"])
    _,wd,wm=t.upstream(refs["whole"])
    location=wm["native"]+"/result.json"
    native=read(t.pin("result",wd/location,wm["private_hashes"][location]))
    payload=read(p/"payload.json")
    totals=read(pub/"summary.json")
    check(wm["parent_run"]==refs["prepared"] and totals["source"]==wm["run_id"],"parent")
    matched=read(pub/"verification.json")["scenarios"]
    units={u["id"]:u for b in payload["tickets"] for u in b["units"]}
    ledger,report={},{}
    for sid,row in native.items():
        t.m["stage"]="fixed service lower bound "+sid
        check(matched[sid]["status"]=="PASS","unverified input")
        report[sid],ledger[sid]=analyze(payload["params"],row,units,totals["scenarios"][sid])
    dump(t.private/"deadline_terms.json",ledger,True)
    dump(t.out/"bounds.json",dict(whole=wm["run_id"],preparation=refs["prepared"],rebuild=rebuilt,
           identical=stable,scenarios=report,scope="fixed manifests and service requirements; prefix test only"))
    base=report["BASE"]
    print("identical",len(stable),"minimum",base["minLateTrucks"],"actual",base["vehiclesWithLate"],
          dict(base["ordersByPhase"]),flush=True)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("rebuilt")
    args=parser.parse_args()
    refs=read(HERE/"selection.json")
    with Trial("bounds","bounds "+args.rebuilt,dict(whole=refs["whole"],rebuild=args.rebuilt),
               [HERE/"selection.json",HERE/"bounds.py",ROOT/"tests/test_linyi_warehouse_bounds.py"]) as task:
        run(task,refs,args.rebuilt)
