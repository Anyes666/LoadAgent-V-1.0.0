"""Read-only accounting. All money is integer fen or missing. All clocks are seconds.
The fixed teaching manifests are counted without choosing dispatches or filling missing prices.
"""
from collections import Counter
from .fixture import require


def overdue(scan, depart, cut, limit=172800):
    return (depart if depart>=0 else cut)-scan>limit


def waits_for_trip(arrive, ready, start, cut):
    """Partition a wait at the start of reversing. Censored intervals end at the origin cutoff."""
    end=start if start>=0 else cut
    if arrive>=0 and ready>=0:
        require(end>=max(arrive,ready),"未齐备即靠台")
    a=arrive if arrive>=0 else end
    s=ready if ready>=0 else end
    vehicle=max(0,s-a) if arrive>=0 else None
    goods=max(0,a-s) if ready>=0 else None
    both=end-max(a,s) if arrive>=0 and ready>=0 else None
    gate=end-a if arrive>=0 else None
    if gate is not None:
        require(gate==vehicle+(both or 0),"车辆等候未闭合")
    return {"vehicle_for_goods_s":vehicle,"goods_for_vehicle_s":goods,
            "joint_queue_s":both,"arrival_to_reverse_s":gate,"censored":start<0}


def margin(fen, reported, threshold):
    check=lambda x: None if x is None else x>=threshold
    return {"difference_fen":fen,"difference_meets":check(fen),
            "reported_fen":reported,"reported_meets":check(reported),
            "threshold_fen":threshold,"deductions":None,"penalty_fen":None,"profit_fen":None,
            "authority":False,"evidence":"ILLUSTRATIVE" if fen is not None else "UNKNOWN"}


def load_features(scene, trip):
    """Box/pallet centroid proxy. Equal package weight within a lot is an assumption."""
    g=scene["geom"]
    parts=[scene["lots"][j] for j in trip["units"]]
    mass=sum(u["gross"] for u in parts)
    total_cube=sum(u["envelope"][2]*1200000 for u in parts)
    bare=sum(u["pieces"]*u["article"][0]*u["article"][1]*u["article"][2] for u in parts)
    sx=sy=sz=0.
    for u in parts:
        x,y,_=u["place"]
        x-=g["dock"][trip["bay"]]
        tare=u["gross"]-u["net"]
        sx+=tare*x;sy-=tare*y;sz+=75*tare
        d,w,h=u["article"]
        nx,ny=1000//w,1200//d
        piece=u["net"]/u["pieces"]
        for j in range(u["pieces"]):
            sx+=piece*(x+(j%nx)*w-(nx-1)*w//2)
            sy-=piece*(y+(j//nx%ny)*d-(ny-1)*d//2)
            sz+=piece*(150+(j//(nx*ny)+.5)*h)
    return {"manifest_g":mass,"tare_and_pack_g":sum(u["gross"]-u["net"] for u in parts),
            "goods_mm3":bare,"unit_mm3":total_cube,"pallet_body_mm3":len(parts)*150*1200000,
            "cube_limit_mm3":trip["cube"],"payload_g":trip["payload"],
            "floor_fraction":len(parts)*1200000/(trip["box"][0]*trip["box"][1]),
            "volume_fraction":total_cube/trip["cube"],"weight_fraction":mass/trip["payload"],
            "centroid_from_rear_mm":[round(x/mass,2) for x in (sx,sy,sz)],
            "centroid_assumption":"EQUAL_BOX_MASS_PER_LOT_TARE_AT_DECK_CENTER",
            "axle_pass":None,"securement_pass":None,"field_verified":False}


def peak(rows):
    n=high=0
    for _,delta in sorted([(r[2],1) for r in rows]+[(r[3],-1) for r in rows]):
        n+=delta;high=max(high,n)
        require(n>=0,"容量记账负值")
    require(n==0,"容量未归零")
    return high


def summarize(scene, r):
    info=[]
    for i,(trip,row) in enumerate(zip(scene["trips"],r["trips"])):
        k,arrived,staged,dock,depart,reach,handoff,loaded,state,f1,f2,_=row
        timings=waits_for_trip(arrived,staged,dock,r["cut"])
        duties=[x for x in r["ops"] if x[0]==k]
        sec={s:sum(x[3]-x[2] for x in duties if x[1]==s) for s in ("POSITION","PRESENT","LOAD","ROAD","STOP_WAIT","UNLOAD","RECEIPT","SECURE")}
        tickets=[x for x in r["tickets"] if x[1]==i]
        info.append(dict(trip=k,stop=trip["stop"],city=trip["city"],state=state,
                         tickets=len(tickets),loaded=loaded,arrival_s=arrived,ready_s=staged,dock_s=dock,
                         depart_s=depart,destination_s=reach,handoff_s=handoff,deadline_s=trip["deadline"],
                         pickup_to_handoff_s=handoff-depart if handoff>=0 else None,
                         gate_over=sum(x[6] for x in tickets),late=sum(bool(x[7]) for x in tickets),
                         checks=margin(f1,f2,scene["rules"]["marginFen"]),seconds=sec,
                         **timings,manifest=load_features(scene,trip)))
    holds=r["holds"]
    interval=Counter()
    for dev,_,beg,end in holds:interval[dev]+=end-beg
    used={k:duration for k,duration in sorted(interval.items()) if k in
          ("P1","F1","F2","G1","G2","LAND1","LAND2","N6","N7","Y1","Y2","C1","C2","ARM","TRUNK","PAD","DWS","CELL","EAST_X","FILM","LABEL","FEEDER","SUPPLY_RAIL","TRAY_LIFT","RETURN_LINE","DOCK1","DOCK2","QA")}
    costs=Counter()
    for item,step,beg,end,*_ in r["ops"]:
        if step in ("ADMIT","REVIEW","SUPPLY","ISSUE","RECYCLE","FILM","POSITION","PRESENT","LOAD","UNLOAD","RECEIPT","SECURE"):costs[step]+=1
    states=Counter(x[-1] for x in r["tickets"])
    return dict(id=r["id"],n_tickets=len(r["tickets"]),states=dict(states),
                tickets_departed=sum(x[3]>=0 for x in r["tickets"]),gate_over=sum(x[6] for x in r["tickets"]),
                late=sum(bool(x[7]) for x in r["tickets"]),undetermined=sum(x[7] is None for x in r["tickets"]),
                loaded=sum(t["loaded"] for t in info),exited=sum(t["depart_s"]>=0 for t in info),
                handed=sum(t["handoff_s"]>=0 for t in info),last_exit=max(t["depart_s"] for t in info),
                last_handoff=max(t["handoff_s"] for t in info),op_count=len(r["ops"]),paths=len(r["legs"]),
                reservations=len(holds),wait_intervals=len(r["waits"]),active_s=used,transactions=dict(costs),
                people_s=used.get("P1",0),
                fee_fen=None,penalty_fen=None,profit_fen=None,release=False,
                trip_wait_s={k:sum(t[k] or 0 for t in info) for k in ["vehicle_for_goods_s","goods_for_vehicle_s","joint_queue_s"]},
                unresolved_trips=[t["trip"] for t in info if t["censored"]],
                capacity_peak={"outside":peak([h for h in holds if h[0][0]=="Q" and h[0][1].isdigit()]),
                   "inlet":peak([h for h in holds if h[0].startswith("IS")]),
                   "sort":peak([h for h in holds if h[0][0]=="S" and h[0][1].isdigit()]),
                   "yard":peak([h for h in holds if h[0] in ("Y1","Y2")]),
                   "dock":peak([h for h in holds if h[0] in ("N6","N7")])},trips=info)
