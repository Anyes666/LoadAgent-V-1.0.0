"""Jobs for a bounded origin desk. Timings in seconds, capacity vectors [mm3 or mm2, g, tickets]."""
from collections import Counter, defaultdict
from .archive import DESIGN, check
from .pack import ceil

DAY=86400
WINDOW=DESIGN["service_s"]
STOCK=DESIGN["stock_s"]
PEOPLE=("REVIEW","TECH","INSPECTOR","PORTER","EXPERT","ISOTECH","HAND","CARRIER")
OPS=("UNLOAD","SCAN","DWS","REVIEW","PUT","EXAM","REJOIN","REPACK","BUILD","BIND","PUTAWAY","HANDOFF")
RESOURCES={
    "UNLOAD":"RECV PORTER MOVER","SCAN":"RFID","DWS":"DWS BELT","REVIEW":"REVIEW","PUT":"PORTER MOVER",
    "EXAM":"EXPERT","REJOIN":"PORTER MOVER","REPACK":"EXPERT PORTER","BUILD":"BENCH PACKBOT",
    "BIND":"BENCH HAND HOIST","PUTAWAY":"DOLLY MOVER","HANDOFF":"RETURNBAY PORTER MOVER"}
ISO={"UNLOAD":"RECV ISOMOVER ISOTECH","PUT":"ISOMOVER ISOTECH","EXAM":"ISOTECH",
     "HANDOFF":"RETURNBAY ISOTECH ISOMOVER"}
DOCK=["YARD","DOCK","FORK","INSPECTOR","CARRIER"]
GATE=45
FIXED=45+90+240+40

def task(op,secs,restricted):
    roles=(ISO if restricted and op in ISO else RESOURCES)[op].split()
    check(type(secs) is int and secs>0 and len(set(roles))==len(roles),"job")
    return dict(op=op,seconds=secs,roles=roles)

def recipe(b,full):
    iso=b["hard"]
    bulk=full and b["bulk"]
    n,p,u=b["intakeN"],b["pieces"],len(b["units"])
    work=[]
    def put(key,t):
        work.append(task(key,t,iso))
    put("UNLOAD",45+45*n)
    put("SCAN",8)
    if b["auto"]:
        put("DWS",16*n)
    else:
        put("REVIEW",212)
    needs=b["requiresDeclaration"] or b["channel"]!="STANDARD"
    if needs:
        put("PUT",30+30*n)
        put("EXAM",90+30*n+6*p)
    if bulk:
        put("REJOIN",30+30*n)
        put("REPACK",120+30*p+30*u)
        put("BUILD",45*u+10*p)
        put("BIND",35*u)
        put("PUTAWAY",60*u)
    put("HANDOFF",60+40*n)
    return work

def rows(bills,full):
    result=[]
    for b in bills:
        bulk=b["bulk"] and full
        stock={} if not bulk else {"TOTE" if b["kind"]=="BUNDLE" else "SKID":len(b["units"])}
        pick=recipe(b,full)
        zone="ISO" if b["hard"] else "WAIT" if any(x["op"]=="PUT" for x in pick) else "IN"
        result.append(dict(bulk=bulk,zone=zone,stock=stock,jobs=pick,raw=b["raw"],
            floor=[b["area"],b["packed"][1],1] if bulk else [0,0,0],
            book=b["packed"] if bulk else b["raw"]))
    return result

def space(v):
    return [ceil(v[0]*6,5),*v[1:]]

def calibration(bills,orders,legacy):
    """No observed outcomes used. Size once on work content, with all candidate fallbacks."""
    n=7
    s=[x for x in orders if x["day"]<n]
    check(len(s)>0 and all(0<=x["arrival_s"]<DAY*n for x in s),"calibration range")
    counts=Counter(x["base"] for x in s)
    old,stock,limits=(legacy[k] for k in ("pools","stock","limits"))
    labor=Counter()
    charges=Counter()
    hand=[0]*3
    maximum=[0]*3
    floor=[0]*3
    roleByOp=defaultdict(Counter)
    byid={b["id"]:i for i,b in enumerate(bills)}
    mix=rows(bills,True)
    for key,cnt in counts.items():
        taskrow=mix[byid[key]]
        for j in taskrow["jobs"]:
            for role in j["roles"]:
                labor[role]+=cnt*j["seconds"]
                roleByOp[role][j["op"]]+=cnt*j["seconds"]
        for k,z in taskrow["stock"].items():
            check(z<=stock[k],"individual stock bound")
            charges[k]+=cnt*z
        for i,load in enumerate(taskrow["book"]):
            hand[i]+=cnt*load
            maximum[i]=max(maximum[i],load)
            floor[i]+=cnt*taskrow["floor"][i]
    util=DESIGN["utilization_pct"]
    def size(x,work,secs):
        return max(x,ceil(work*100*secs,DAY*n*util))
    pools={k:size(x,labor[k],1) for k,x in old.items()}
    check(set(labor)<=set(old),"unregistered capacity")
    racks={k:size(x,charges[k],STOCK) for k,x in stock.items()}
    zones={k:list(v) for k,v in limits.items()}
    zones["HAND"]=[max(maximum[i],size(x,hand[i],WINDOW)) for i,x in enumerate(limits["HAND"])]
    # FLOOR is physical. It is never enlarged, and booked through warehouse exit.
    for t in mix:
        for zone,v in [("IN",t["raw"]), (t["zone"],t["raw"]), ("FLOOR",t["floor"])]:
            check(all(a<=b for a,b in zip(space(v),limits[zone])),"single zone bound")
        check(all(a<=b for a,b in zip(t["book"],limits["HAND"])),"single handoff bound")
    return dict(days=n,orders=len(s),secondsByRole=dict(labor),secondsByOp=dict(roleByOp),
             windowsDemand=hand,stockDemand=dict(charges),floorDemand=floor,
             before=dict(pools=old,stock=stock,limits=limits),after=dict(pools=pools,stock=racks,limits=zones),
             utilizationPercent=util,principle="MIX maximum preparation and all external fallback. Dock is fixed.",
             coversFuture=False)

def scenario(bills,config,arm):
    result=dict(arm)
    result.update(config["after" if arm["sized"] else "before"])
    result["plans"]=rows(bills,arm["full"])
    return result

def runtime():
    return dict(window=WINDOW,station=STOCK,delay=DESIGN["slot_hold_s"],
       decision=DESIGN["decision_s"],age=DESIGN["age_s"],deadline=DESIGN["cutoff_s"],
       target=DESIGN["target_fen"],stop=DESIGN["hard_stop_days"]*DAY,
       gate=GATE,dock=FIXED,dockRoles=DOCK,roles=PEOPLE)
