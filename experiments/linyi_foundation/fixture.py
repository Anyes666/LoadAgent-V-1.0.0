"""Build an isolated teaching fixture from frozen synthetic demand and public-in-project labels.
Only frozen order attributes and trip membership are retained. No outcomes are inputs.
"""
from pathlib import Path
from hashlib import sha256
import json

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PREV = ROOT / "artifacts/linyi_mech/RUN_20261213_223927_cell"
DRAFT = ROOT / "docs/contracts/LoadAgent_临沂V2_科研场景定版建议_20261213.json"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def make():
    require(digest(PREV / "world.json") == "8da310f52e12edea2e1c7becdbe28f5d4e4ba24c9c4ce2e5c3364b87af18daf9","构造开发集指纹不符")
    require(digest(DRAFT) == "b21a27ce329bcfce3f60f8b543d1763f98838f6c9104690cb67b8a35790c1f3f","网络版本不符")
    require(digest(PREV / "vehicles.json")==read(PREV/"manifest.json")["outputs"]["vehicles.json"],"车型版本不符")
    v=read(PREV / "vehicles.json")
    w=read(PREV / "world.json")
    require(w["info"]["cohort"]=="synthetic","禁止输入受控明细")
    n=read(DRAFT)
    nodes={s["id"]:s["label"] for l in n["lines"] for s in l["candidate_stops"]}
    # All spatial coordinates use mm. Warehouse floor is z=0. East +x, South +y.
    geom=dict(outer=[72000,72000],apron=5500,main=[47760,25880],dock=[58500,67500],
              shuttle=[52000,61000],slot=[55200,64200],slotY=[9000,29800,42000,54000],
              slotPitch=1700,slotLimit=7,deck=220,cartLift=330,conveyor=460,forkLift=300,
              pack=[12500,20800],feed=[9000,20800],wrap=[16200,20800],handoff=[20000,22250],
              forkReach=1550,homeY=4150,receipt=[13500,68500],preSort=[5400,14300],prePitch=2250,
              yardLimit=2,sortLimit=6,cartHome=[[22600,28600],[25000,28600]],pallet=[1000,1200,150],
              headGap=100,rowGap=50,offset=550,gateY=-29500,queueLimit=12,queuePitch=1750,
              desk=[13500,66600],filmPost=[16200,23800],supplyPost=[11000,23800],walkX=4280,
              sparePallets=32,feeder=[36000,66900],feederPitch=[1550,1600],
              feederLanes=7,feederDepth=5,quarantine=[25200,63600],inboundY=-57000,waitingY=-52300,
              insertClearance=12,transferHeight=220)
    # Illustrative long-haul windows are not measurements. Absolute service commitments
    # are booked independently of departure, planned travel and arrival outcomes.
    lineHours=[43,54,37,49,57,40,48,46]
    deadlineHours=[49,60,43,55,63,46,54,52]
    trips=[]
    lots=[]
    by_id={u["id"]:u for u in w["units"]}
    for i,t in enumerate(w["trucks"]):
        side=i%2
        tr=v[t["model"]]
        stop=t["stop"]
        trip=dict(id=t["id"],lane=stop.split("-")[0],stop=stop,city=nodes[stop],bay=side,source=t["source"],
                  call=t["call"],confirm=t["confirm"],gate=t["arrival"],vehicle=f"V{i+1:02}",
                  truck=t["model"],box=tr["mm"],door=tr["door_mm"],payload=tr["payload_g"],cube=tr["limit_mm3"],
                  drive=lineHours[i]*3600,appointment=(lineHours[i]+2)*3600,deadline=deadlineHours[i]*3600,
                  quoteFen=None,reportedFen=None,feeEvidence="UNKNOWN",units=[])
        for j,(uid,_,oldx,oldy,oldz) in enumerate(t["layout"]):
            u=by_id[uid]
            require(u["trip"]==t["id"] and u["order"]==uid.split(".")[0],"原票归属")
            require(oldz==0 and oldy in (0,1000) and len(t["layout"])<=geom["slotLimit"],"固定队形")
            # Keep prior rank and row pattern; allow the pallet and door shifter finite clearances.
            row=(tr["mm"][0]-oldx)//1200-1
            depth=tr["mm"][0]-geom["headGap"]-600-row*(1200+geom["rowGap"])
            x=geom["dock"][side]+(-1 if oldy==0 else 1)*geom["offset"]
            cargo=dict(id=uid,order=u["order"],trip=i,at=u["at"],pieces=u["pieces"],
                       net=u["net_g"],gross=u["weight_g"],article=u["article_mm"],tiers=u["tiers"],
                       envelope=[u["mm"][1],u["mm"][0],u["mm"][2]],full=u["ready"],review=u["issue"],
                       slot=[geom["slot"][side],geom["slotY"][i//2]+geom["slotPitch"]*j],
                       rank=j+1,place=[x,-depth,0],handling="DRY_BOX_SIM",physicalVerified=False)
            trip["units"].append(len(lots))
            lots.append(cargo)
        trips.append(trip)
    orders=[dict(id=o["id"],scan=o["at"],pieces=o["pieces"],net=o["net_g"],stop=o["stop"],trip=o["trip"],
                 freightFen=None) for o in w["orders"]]
    cfg=dict(version="LY-FOUNDATION-1.0",timezone="Asia/Shanghai",epoch="2026-12-13T08:00:00+08:00",
             source="SYNTHETIC_TRAINING",seed=12013,production=False,realRelease=False,optimization=False,
             network=n["lines"],orders=orders,lots=lots,trips=trips,geom=geom,
             provenance=dict(demand=digest(PREV/"world.json"),vehicles=digest(PREV/"vehicles.json"),
                             network=digest(DRAFT),drawing="80c52af0ab91599cd269fc9d0b164377e3d12b8f3dda249a1e9be7f70214e2b3"),
             rules=dict(timeout=172800,penaltyFen=None,marginFen=300000,split=False,crossLane=False,
                        maxPalletG=750000,maxPalletMm=1550,palletG=25000,packG=2000,
                        manualOverride=False,clock="warehouse_scan_to_gate_exit",authority="SIMULATION_ONLY",
                        scope="ordinary dry boxed training freight",excluded=["FRESH_FRUIT","GLASS_BOTTLE","HAZMAT","UNKNOWN"],
                        simulatedCheckOnly=True),
             sec=dict(inspect=19,inspectPiece=2,recheck=212,emptyLot=8,supply=105,buildBase=24,buildPiece=9,
                      film=100,gateCheck=45,back=45,prepare=90,secure=240,leave=40,unload=90,receipt=180,
                      unloadSetup=300,receivingWait=[120,480,60,300,540,780,120,360]),
             speed=dict(belt=1000,feed=750,agvLoaded=1350,agvEmpty=1650,forkLoaded=1000,forkEmpty=1400,
                        forkDoor=600,shift=180,roller=450,walk=1200,forkInsert=390),
             cases=[
                 dict(id="NORMAL",label="正常班次"),
                 dict(id="MAINT",label="码托检修",shutdown=[900,1800]),
                 dict(id="HOLD",label="整票隔离",hold="S003"),
                 dict(id="TRUCK",label="车辆未到",absent="T03"),
                 dict(id="ARRIVE",label="晚到车辆",lateTruck="T01",lateBy=3000),
                 dict(id="SAFETY",label="固定复核未通过",safety="T04"),
                 dict(id="ROAD",label="途中延误",delayTrip="T01",extraTransit=36000),
                 dict(id="AGE",label="期初积压",carryOrder="S001",carrySeconds=172800),
                 dict(id="BILL",label="结算口径练习",billTrip="T01",billFreight=600200,billQuote=300000,billReported=263000),
             ])
    validate(cfg)
    return cfg


def validate(cfg):
    require(cfg["source"]=="SYNTHETIC_TRAINING" and not cfg["production"] and not cfg["realRelease"] and not cfg["optimization"],"用途越界")
    g=cfg["geom"]
    rules=cfg["rules"]
    require(not any(rules[k] for k in ["split","crossLane","manualOverride"]) and
            rules["penaltyFen"] is None and rules["timeout"]==48*3600 and rules["marginFen"]==300000
            and rules["authority"]=="SIMULATION_ONLY" and rules["simulatedCheckOnly"],"业务界限")
    require(g["pallet"]==[1000,1200,150] and g["deck"]==g["transferHeight"] and 0<g["insertClearance"]<=40
            and 1<g["feederLanes"]<=7 and 1<=g["feederDepth"]<=5 and g["queueLimit"]==12,"设施尺寸")
    require(len({a["id"] for a in cfg["cases"]})==len(cfg["cases"]),"情景重复")
    require(min(cfg["speed"].values())>0,"速度须大于零")
    require(len(cfg["network"])==12 and sum(len(x["candidate_stops"]) for x in cfg["network"])==25,"网络")
    refs={o["id"]:o for o in cfg["orders"]}
    require(len(refs)==len(cfg["orders"])==40 and len(cfg["lots"])==46 and len(cfg["trips"])==8,"批量")
    require(len({u["id"] for u in cfg["lots"]})==len(cfg["lots"]),"重复托")
    require(len({tuple(u["slot"]) for u in cfg["lots"]})==len(cfg["lots"]),"托位重复")
    require(len({t["vehicle"] for t in cfg["trips"]})==8 and
            [t["id"] for t in cfg["trips"]]==[f"T{i:02}" for i in range(1,9)],"车辆重复或顺序不符")
    require(sorted(i for t in cfg["trips"] for i in t["units"])==list(range(len(cfg["lots"]))),"配载单元守恒")
    for key,o in refs.items():
        parts=[x for x in cfg["lots"] if x["order"]==key]
        require(o["scan"]>=0 and o["freightFen"] is None,"输入越界")
        require(parts and sum(x["pieces"] for x in parts)==o["pieces"] and sum(x["net"]for x in parts)==o["net"],"原票守恒")
        require(all(x["at"]==o["scan"] for x in parts),"扫描时间")
    for i,t in enumerate(cfg["trips"]):
        items=[cfg["lots"][v] for v in t["units"]]
        require(t["bay"]==i%2 and 0<len(items)<=g["slotLimit"] and t["feeEvidence"]=="UNKNOWN"
                and t["quoteFen"] is None and t["reportedFen"] is None,"车单边界")
        require(t["lane"]==t["stop"].split("-")[0] and t["drive"]>0 and t["deadline"]>0,"网点与承诺")
        require(max(x["at"]for x in items)<=t["call"]<=t["confirm"]<=t["gate"],"车辆时钟")
        require(sum(u["gross"] for u in items)<=t["payload"],"总重")
        require(sum(u["envelope"][2]*1200000 for u in items)<=t["cube"],"总体积")
        for j,u in enumerate(items):
            parent=refs[u["order"]]
            require(parent["stop"]==t["stop"] and parent["trip"]==t["id"] and u["trip"]==i and u["rank"]==j+1,"拆票或错点")
            require(not u["physicalVerified"] and u["handling"]=="DRY_BOX_SIM","准入")
            require(u["slot"]==[g["slot"][t["bay"]],g["slotY"][i//2]+g["slotPitch"]*j],"暂存区不符")
            require(0<u["net"]<u["gross"]==u["net"]+rules["palletG"]+rules["packG"]<=rules["maxPalletG"],"含托重量")
            d,w,h=u["article"]
            require(min(w,d,h,u["pieces"],u["tiers"])>0,"箱件尺寸")
            capacity=(1200//d)*(1000//w)
            require(u["envelope"]==[1000,1200,150+h*u["tiers"]] and capacity*(u["tiers"]-1)<u["pieces"]<=capacity*u["tiers"],"箱件包络")
            x,y,z=u["place"]
            require(z==0 and -t["box"][0]+600<=y<=-600 and
                    abs(x-g["dock"][t["bay"]])+500<=min(t["box"][1],t["door"][0])//2
                    and u["envelope"][2]+g["forkLift"]<=min(t["door"][1],t["box"][2])
                    and u["envelope"][2]<=cfg["rules"]["maxPalletMm"],"厢体或门限")
            require(all(abs(x-v["place"][0])>=1000 or y-v["place"][1]>=1200 for v in items[:j]),"阻挡或相交")
            require(all(abs(x-v["place"][0])>=1000 or y>=v["place"][1]+1200 for v in items[:j]),"装入路径已被前托阻挡")


if __name__=="__main__":
    target=HERE/"scene.json"
    payload=json.dumps(make(),ensure_ascii=False,indent=2)+"\n"
    if target.exists():
        require(target.read_text(encoding="utf-8")==payload,"既有场景与构造结果不同")
    else:
        with target.open("x",encoding="utf-8") as file:
            file.write(payload)
    print(target.name,digest(target))
