"""Independent acceptance of the teaching run. No calls to the AnyLogic scheduler."""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
from .fixture import HERE,ROOT,read,require,digest,validate
from .accounting import summarize,overdue
from .geometry import support,swept,tracks_of,verify_contacts
from .building import building


def interval(key, step, left, right, waits, lookup):
    """Operations must tile the life of an actor with all pauses explained."""
    cursor=left
    for pos,x in enumerate(waits):
        if x[0]!=key or x[1]!=step or not left<=x[2]<right:
            continue
        require(x[2]==cursor and x[3]<=right and x[4] and pos not in lookup,
                f"等待交叠 {key} {step} {left} {right}")
        cursor=x[3]
        lookup.add(pos)
    require(cursor==right,f"等待断档 {key} {step} {cursor} {right}")


def timeline(cfg, r, case):
    grouped=defaultdict(list)
    g=cfg["geom"];sec=cfg["sec"]
    specs={v["id"]:v for v in cfg["lots"]}
    ids=[t["id"] for t in cfg["trips"]]
    owners={**{k:v["trip"] for k,v in specs.items()},**{k:i for i,k in enumerate(ids)}}
    for op in r["ops"]:
        k,step,b,e,tools,slot,tr,tag=op
        require(owners[k]==tr and 0<=b<=e<=r["ends"],"工序边界或车次")
        grouped[k].append(op)
    event_set=Counter(tuple(v) for v in r["events"])
    def check(t,k,status):
        event_set[(t,k,status,owners[k])]-=1
    waits=r["waits"]
    occupied=set()
    for k,step,b,e,why in waits:
        require(0<=b<e<=r["cut"] and k in owners and why,"无效等待")
    def chain(k,start):
        for row in grouped[k]:
            step=row[7] if row[1]=="WALK" else row[1]
            require(row[2]>=start,f"同一主体同时作业 {k}")
            interval(k,step,start,row[2],waits,occupied)
            start=row[3]
        return start
    index={(x[0],x[1]):x for x in r["ops"]}
    store={}; has_hold=case.get("hold")
    for k,u in specs.items():
        chain(k,u["at"])
        stages=[o[1] for o in grouped[k] if o[1]!="WALK"]
        require(index[k,"REGISTER"][2:4]==[u["at"],u["at"]],"进仓时点")
        if u["order"]==has_hold:
            require(stages==["REGISTER"],"隔离后误处理")
            check(u["at"],k,"HOLD_WHOLE_TICKET")
            continue
        expected=["REGISTER","ADMIT","DWS"]+(["REVIEW"] if u["review"] else [])+["FEED","CELL"]
        if not u["full"]:
            if (k,"SUPPLY") in index:expected+=["SUPPLY"]
            expected+=["ASSEMBLE","FILM"]
        require(stages==expected+["RELEASE","CART","TRANSFER","RETURN"],"货物工序缺漏")
        for j,o in enumerate(grouped[k]):
            if o[1]=="WALK":
                require(o[7] in ("REVIEW","SUPPLY","FILM") and grouped[k][j+1][1]==o[7],"走岗目标")
        store[k]=index[k,"TRANSFER"][3]
        check(store[k],k,"STAGED")
        for step,seconds in (("DWS",2+sec["inspect"]+sec["inspectPiece"]*u["pieces"]),
                 ("REVIEW",sec["recheck"]),("SUPPLY",sec["supply"]),
                 ("ASSEMBLE",sec["buildBase"]+sec["buildPiece"]*u["pieces"])):
            if (k,step) not in index:continue
            a=index[k,step]
            require(a[3]-a[2]==seconds,f"工时 {k} {step}")
            if step=="REVIEW":check(a[3],k,"RECHECKED")
            if step=="ASSEMBLE" and "shutdown" in case:
                start,end=case["shutdown"]
                require(a[3]<=start or a[2]>=end,"检修中开机")
    require([x[0] for x in r["ops"] if x[1]=="ADMIT"]==[x[0] for x in r["ops"] if x[1]=="DWS"],"量检乱序")
    require(len(r["trips"])==len(ids),"车次遗漏")
    for i,(tr,summary) in enumerate(zip(cfg["trips"],r["trips"])):
        k=tr["id"]
        t,gate,ready,dock,depart,arrival,handoff,loaded,state,diff,reported,authorized=summary
        require(k==t and authorized is False,"实际放行越权")
        until=chain(k,tr["call"])
        if state in ("BACK","CHECKIN"):interval(k,state,until,r["cut"],waits,occupied)
        lots=[cfg["lots"][j]["id"] for j in tr["units"]]
        grouped_loads=[x for x in grouped[k] if x[1]=="LOAD"]
        require([x[7] for x in grouped_loads] in ([],lots) and len(grouped_loads)==loaded,"串单或部分发运")
        for row in grouped_loads:check(row[3],row[7],"ON_TRUCK")
        if has_hold and any(specs[p]["order"]==has_hold for p in lots):
            require(state=="PLAN_HOLD" and ready<0 and not grouped[k],"隔离未阻止原车单")
            check(tr["call"],k,"PLAN_HOLD")
        else:
            require(ready==max(store[p] for p in lots),"齐货时点")
            expect_gate=tr["gate"]+(case["lateBy"] if case.get("lateTruck")==k else 0)
            require(index[k,"BOOK"][2:4]==[tr["call"],tr["confirm"]] and
                    index[k,"TRAVEL_IN"][2:4]==[tr["confirm"],expect_gate],"邀车时点")
            if case.get("absent")==k:
                require(state=="NO_SHOW" and gate<0,"未到车辆误入")
                check(expect_gate,k,"NO_VEHICLE")
            else:
                require(gate==expect_gate,"到场时点")
                check(gate,k,"AT_GATE")
        if gate<0:require(dock<0,"无车靠台")
        stages=[x[1] for x in grouped[k]]
        base=[] if state=="PLAN_HOLD" else ["BOOK","TRAVEL_IN"]
        if gate>=0 and state!="CHECKIN":base+=["CHECKIN"]
        if dock>=0:
            require(dock>=max(gate,ready) and dock==index[k,"BACK"][2] and loaded==len(lots),"未齐备靠台")
            base+=["BACK","PREPARE"]+["LOAD"]*len(lots)+["SECURE"]
            locked=case.get("safety")==k
            check(index[k,"SECURE"][3],k,"SAFETY_HOLD" if locked else "SIM_CHECK_ONLY")
            require(state==("LOCKED" if locked else "DONE") and locked==(depart<0),"固定复核拦截")
        else:require(depart<0,"未靠台离场")
        if depart>=0:
            base+=["EXIT","ROAD","STOP_WAIT","UNLOAD","RECEIPT"]
            road=tr["drive"]+(case["extraTransit"] if case.get("delayTrip")==k else 0)
            wait=sec["receivingWait"][i]
            due_to_complete=max(arrival,tr["appointment"])+wait+sec["unloadSetup"]+loaded*sec["unload"]+sec["receipt"]
            require(depart==index[k,"EXIT"][3] and arrival==depart+road==index[k,"ROAD"][3]
                    and handoff==due_to_complete==index[k,"RECEIPT"][3],"运输或签收时钟")
            check(depart,k,"EXITED");check(arrival,k,"DESTINATION");check(handoff,k,"HANDED_OVER")
        else:require(arrival==handoff==-1,"假交接")
        require(stages==base,f"车辆流程不闭合 {k}")
        for step,cost in [("CHECKIN","gateCheck"),("BACK","back"),("PREPARE","prepare"),
                          ("SECURE","secure"),("EXIT","leave"),("RECEIPT","receipt")]:
            if (k,step) in index:
                op=index[k,step]
                require(op[3]-op[2]==sec[cost],"车辆作业工时")
        expected=(case["billFreight"]-case["billQuote"],case["billReported"]) if case.get("billTrip")==k else (None,None)
        require((diff,reported)==expected,"毛利扣费误判")
    require(len(occupied)==len(waits),"多余等待")
    require(not any(event_set.values()),"事件时间或归属不一致")
    require(set(grouped)<=set(owners),"未识别主体")
    require(len(r["tickets"])==len(cfg["orders"]),"漏票")
    for order,row in zip(cfg["orders"],r["tickets"]):
        k=order["id"];i=ids.index(order["trip"]);tr=r["trips"][i]
        deadline=cfg["trips"][i]["deadline"]
        dep=tr[4];receipt=tr[6]
        scan=order["scan"]-(case["carrySeconds"] if case.get("carryOrder")==k else 0)
        state=("HANDED" if receipt>=0 else "ISOLATED" if case.get("hold")==k else
               {"LOCKED":"SAFETY_HOLD","NO_SHOW":"NO_VEHICLE"}.get(tr[8],"PENDING"))
        require(row==[k,i,scan,dep,receipt,deadline,overdue(scan,dep,r["cut"]),
                      max(0,receipt-deadline) if receipt>=0 else None,state],"逐票时间或完结状态错误")
    require(r["ends"]==max(r["cut"],max(x[3] for x in r["ops"])),"尾部事件丢失")

def resources(cfg,r,case):
    grouped=defaultdict(list)
    tools=Counter()
    cut=r["cut"]
    by={(x[0],x[1]):x for x in r["ops"]}
    g=cfg["geom"]
    for dev,k,b,e in r["holds"]:
        require(0<=b<e<=cut,f"资源跨界 {dev}")
        grouped[dev].append((b,e,k))
        tools[dev,k,b,e]+=1
    for dev,rows in grouped.items():
        end=0
        for b,e,k in sorted(rows):
            require(b>=end,f"资源重复占用 {dev} {k}")
            end=e
    def use(dev,k,b,e):
        require(tools[(dev,k,b,e)]==1,f"资源占用缺失 {dev} {k} {b} {e}")
        tools[(dev,k,b,e)]-=1
    tags={u["id"]:u for u in cfg["lots"]}
    loaded={}
    for k,step,b,e,alloc,slot,trip,tag in r["ops"]:
        side=cfg["trips"][trip]["bay"]
        expected={"WALK":"P1","REVIEW":"P1,QA","SUPPLY":"P1,SUPPLY_RAIL","FILM":"P1,FILM",
                  "ASSEMBLE":"ARM","TRANSFER":"ROLLER"+str(side),"CART":"TRUNK,EAST_X" if side else "TRUNK",
                  "RETURN":"TRUNK,EAST_X" if side else "TRUNK","PREPARE":f"P{side+2}",
                  "SECURE":f"P{side+2}"}.get(step,"")
        if step=="LOAD":
            crossing=not side and tags[tag]["slot"][1]+g["forkReach"]+2600>g["main"][1]-1500
            expected=f"P{side+2},F{side+1}"+(",EAST_X" if crossing else "")
            loaded[tag]=e
        require(alloc==expected,f"岗位或设备不符 {k} {step}")
        if alloc:
            for key in alloc.split(","):use(key,k,b,e)
    lane_moves=defaultdict(list)
    for x in r["legs"]:
        if x[9] in ("SCAN_SLOT","STEP_UP"):
            key=x[-1];lane=(x[6]-g["feeder"][0])//g["feederPitch"][0]
            slot=(g["feeder"][1]-x[7])//g["feederPitch"][1]
            require(0<=lane<g["feederLanes"] and 0<=slot<g["feederDepth"],"待检位越界")
            lane_moves[key].append((x[1],f"Q{lane}.{slot}"))
    quarantine=0
    for k,u in tags.items():
        if case.get("hold")==u["order"]:
            use("QUARANTINE"+str(quarantine),k,u["at"],cut)
            quarantine+=1
            continue
        lane=lane_moves[k]+[(by[k,"ADMIT"][2],None)]
        require(lane[0][0]==u["at"] and len(lane)>1,"无入线排位")
        for (start,q),(end,_) in zip(lane,lane[1:]):
            use(q,k,start,end)
        side=cfg["trips"][u["trip"]]["bay"]
        slot=by[k,"DWS"][5]
        require(0<=slot<g["sortLimit"],"分拣位越界")
        for dev,step,end in [
                ("I"+k,"ADMIT",by[k,"DWS"][2]),("DWS","DWS",by[k,"FEED"][2]),
                ("S"+str(slot),"DWS",by[k,"CELL"][3]),("CELL","CELL",by[k,"CART"][3]),
                ("PAD","RELEASE",by[k,"CART"][3]),(f"C{side+1}","CART",by[k,"RETURN"][3]),
                ("B"+k,"CART",loaded.get(k,cut))]:
            use(dev,k,by[k,step][2],end)
    for tr in cfg["trips"]:
        k=tr["id"];side=tr["bay"]
        if (k,"CHECKIN") in by:
            use(f"Y{side+1}",k,by[k,"CHECKIN"][2],by[k,"BACK"][3] if (k,"BACK") in by else cut)
        if (k,"BACK") in by:
            use(f"N{side+6}",k,by[k,"BACK"][2],by[k,"EXIT"][3] if (k,"EXIT") in by else cut)
    require(not any(tools.values()),"冗余资源记录")
    # A resource-caused wait must be covered by actual occupancy of another actor.
    for actor,step,b,e,cause in r["waits"]:
        if cause in grouped:
            coverage=sum(max(0,min(z,e)-max(a,b)) for a,z,k in grouped[cause] if k!=actor)
            require(coverage==e-b,f"无占用却等待 {cause} {actor} {b} {e}")
        else:
            require(cause in ("INLET_FULL","INFEED_SETTLE","LANE_FIFO","TAIL_GAP","RECEIVING_FIFO",
                              "BELT_INDEX","ENTRY_GAP","SORT_FULL","AWAIT_FULL_BATCH","MAINTENANCE"),
                    f"未分类等待 {cause}")
    mag=cfg["sec"]["emptyLot"]
    balance,spare=mag,g["sparePallets"]
    ledger=[[0,balance,"OPEN","",spare]]
    for k,op,b,e,*_ in r["ops"]:
        if op=="ASSEMBLE":
            balance-=1;ledger.append([b,balance,"ISSUE",k,spare])
        if op=="SUPPLY":
            require(balance==0,"空托未用完即补给")
            balance+=mag;spare-=mag;ledger.append([e,balance,"SUPPLY",k,spare])
        require(min(balance,spare)>=0,"空托欠账")
    require(ledger==r["stock"],"空托账不平")
    stats=summarize(cfg,r)
    limits={"outside":g["feederDepth"]*g["feederLanes"],"inlet":g["queueLimit"],
            "sort":g["sortLimit"],"yard":g["yardLimit"],"dock":len(g["dock"])}
    for k,x in stats["capacity_peak"].items():
        require(0<=x<=limits[k],f"超容 {k}")
    return stats


def cases_match(records, summaries):
    standard=records["NORMAL"]
    outcomes={"NORMAL":{"HANDED":40},"TRUCK":{"HANDED":34,"NO_VEHICLE":6},
        "HOLD":{"HANDED":35,"ISOLATED":1,"PENDING":4},
        "SAFETY":{"HANDED":24,"SAFETY_HOLD":5,"PENDING":11}}
    for k,r in records.items():
        stat=summaries[k]
        require(stat["states"]==outcomes.get(k,outcomes["NORMAL"]),"整票完结分布")
        require(stat["gate_over"]==int(k=="AGE") and stat["late"]==(5 if k=="ROAD" else 0),"时效混淆")
        require(stat["undetermined"]==40-stat["states"]["HANDED"],"未交接误算为按时")
        require(stat["profit_fen"] is None and not stat["release"],"未授权核算")
        if k in ("BILL","AGE","ROAD"):
            for name in ("holds","stock","waits","legs"):
                require(standard[name]==r[name],f"{k} 污染了 {name}")
            if k!="ROAD":
                require(standard["ops"]==r["ops"],"评估字段改变流程")
        if k=="MAINT":
            require(any(w[4]=="MAINTENANCE" for w in r["waits"]),"检修案例未触发")
        if k=="BILL":
            bill=stat["trips"][0]["checks"]
            require(bill["difference_meets"] is True and bill["reported_meets"] is False,"两种毛利合并")
        if k=="ARRIVE":
            require(all(x>0 for x in stat["trip_wait_s"].values()),"未区分三种等待")
        if k=="SAFETY":
            require(stat["unresolved_trips"]==["T06","T08"] and r["trips"][3][4]<0,"留置未挡住后车")

def verify_dir(folder, check_geometry=True):
    m=read(folder/"manifest.json")
    require(m["status"]=="SUCCESS" and m["exit_code"]==0 and not m["production"] and not m["optimization"],"不完整批次")
    for name,x in m["outputs"].items():
        require(digest(folder/name)==x,f"留档指纹损坏 {name}")
    for name,x in m["source_hashes"].items():
        require(digest(folder/"source"/name)==x,"快照变化")
    exp=m["scenario"]
    native=folder/m["native"]
    cfg=read(native/"parameters.json")
    validate(cfg)
    require(cfg==read(HERE/"scene.json") and read(folder/"building.json")==building(cfg),"场景或设施版本不同")
    require((native/"engine.txt").read_text().splitlines()[:2]==["com.anylogic.engine.Engine",exp],"非原生运行")
    include=[c for c in cfg["cases"] if exp=="Audit" or c["id"]==("SAFETY" if exp=="BlockedBay" else "NORMAL")]
    records={};summaries={}
    for case in include:
        k=case["id"]
        r=read(native/(k+".json"))
        require(k==r["id"] and r["release"] is False and r["cut"]==28800,"场景错配或权限错误")
        timeline(cfg,r,case)
        info=resources(cfg,r,case)
        paths=tracks_of(r["legs"])
        info["support"]=support(cfg,r,paths)
        if check_geometry:
            info["swept"]=swept(cfg,r,paths)
        records[k]=r;summaries[k]=info
    faults={}
    if exp=="Audit":
        from .faults import sample_faults
        cases_match(records,summaries)
        faults=sample_faults(cfg,records["NORMAL"],read(native/"contact.json"))
    clock=read(native/"clock.json")
    ticks={p[0] for p in clock}
    require(all(a[0]<b[0] for a,b in zip(clock,clock[1:])) and clock[0][0]==0 and clock[-1][1]==0,"原生时钟无效")
    require(all(n==sum(x["ends"]>t for x in records.values()) for t,n in clock),"原生时钟活动情景数")
    for r in records.values():
        require({t for x in r["ops"] for t in x[2:4]}<=ticks and {x[0] for x in r["events"]}<=ticks,"事件未落在原生时钟")
    draw=verify_contacts(cfg,next(iter(records.values())),read(native/"contact.json"),read(native/"frames.json"),exp=="Audit")
    return dict(status="PASS",batch=m["run_id"],model=m["model_sha256"],experiment=exp,clock_count=len(clock),
                frames=draw,geometry=check_geometry,scenarios=summaries,detected_errors=faults)


def verify_run(run_id):
    return verify_dir(ROOT/"artifacts/linyi_foundation"/run_id)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("run_id")
    p.add_argument("--save",type=Path)
    args=p.parse_args()
    info=verify_run(args.run_id)
    if args.save:
        with args.save.open("x",encoding="utf-8") as f:
            json.dump(info,f,ensure_ascii=False,indent=2)
    print(info["status"],info["batch"],len(info["scenarios"]),"case(s)",info["clock_count"],"clock events",info["frames"]["contacts"],"position checks")
