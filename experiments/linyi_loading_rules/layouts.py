"""A full fixed rule × fixed lot cross-section. Never choose the best layout for a group."""
from collections import Counter
from .physical import need, prepare, evaluate, positions
from .cash import quote


def pct(n,d):
    return (n*10000+d//2)//d if d else None


def quantiles(values):
    if not values:
        return [None]*3
    a=sorted(values)
    return [a[(q*len(a)-1)//100] for q in (10,50,95)]


def lines_for(idx,ps,model,records):
    return [(i,ps[model["stream"][i][1]],records[model["stream"][i][1]]) for i in idx]


def cases(mode,ps,model,records,trucks,lots,accounts,auditor=None):
    rows=[]
    for pack,account in zip(lots,accounts,strict=True):
        raw=pack["lot"]
        lines=lines_for(raw["ids"],ps,model,records)
        prep=prepare(lines,mode)
        for truck,prior in zip(trucks,pack["cases"],strict=True):
            box,cols=evaluate(prep,mode,truck)
            need(box["seconds"]+415==account["work"] and truck["mm"][0]==prior["length"], "service change")
            keys=positions(cols) if box["code"]=="OK" else []
            state=account["state"] if account["state"]!="OK" else box["code"]
            money=quote(account,truck["cost_fen"]) if state=="OK" else None
            if mode["code"]=="S":
                need((box["depth"],box["mass"],box["cube"],state)==(raw["span"],raw["g"],raw["v"],prior["state"]),
                     "baseline geometry drift")
                if money is not None:
                    need(all(prior[a]==money[a] for a in ("save","noRefund","directSave","breakEven","marginA","marginStar"))
                         and prior["minRefund"]==money["minimumRefund"],"baseline quotation")
            n=sum(p["pieces"] for _,p,r in lines)
            if auditor is not None and keys:
                need(auditor(lines,mode,truck,box,keys)==n,"independent count")
            record=dict(group=pack["group"],day=raw["day"],stop=raw["point"],tickets=len(lines),
                        pieces=n,mm=truck["mm"][0],fee=truck["cost_fen"],state=state,clock=account["state"],
                        slack=account["slack"],geom=box,money=money,positions=keys,net=raw["net"],
                        floorBps=pct(box["area"],truck["mm"][0]*truck["mm"][1]),
                        massBps=pct(box["mass"],truck["payload_g"]),volumeBps=pct(box["cube"],truck["limit_mm3"]))
            rows.append(record)
    return rows


def score(row):
    return row["state"]=="OK"


def snapshot(a):
    return dict(group=a["group"],mm=a["mm"],state=a["state"],tickets=a["tickets"],depth=a["geom"]["depth"],
                money=a["money"])


def tally(mode,rows,old,ref):
    def same(keys,x,y):
        return all(x[k]==y[k] for k in keys)
    allow=[r for r in rows if score(r)]
    geometry=[r for r in rows if r["geom"]["code"]=="OK"]
    risk=[r["geom"]["pressure"] for r in allow]
    marks=Counter()
    changes=Counter()
    illustrations={}
    for a,b,s in zip(rows,old,ref,strict=True):
        need(same(("group","mm","day","stop","tickets","net","clock"),a,b) and
             same(("group","mm","day","stop","tickets","net","clock"),a,s),"unaligned group")
        key=("both" if score(b) else "new") if score(a) else ("lost" if score(b) else "neither")
        marks[key]+=1
        changes[(b["state"]+"-"+a["state"])]+=1
        if key in ("new","lost") and key not in illustrations:
            illustrations[key]=[snapshot(b),snapshot(a)]
    gain=lambda r:r["money"]["save"]
    best=max(allow,key=gain) if allow else None
    return dict(code=mode["code"],versus=mode["compare"],mm=rows[0]["mm"] if rows[0]["mm"]==rows[-1]["mm"] else 0,
          total=len(rows),nominal=len(geometry),eligible=len(allow),failure=dict(Counter(x["state"] for x in rows)),
          uniqueGeometryLots=len({r["group"] for r in geometry}),uniqueLots=len({r["group"] for r in allow}),
          tickets=sum(r["tickets"] for r in allow),uniqueTickets=sum({r["group"]:r["tickets"] for r in allow}.values()),
          verifiedPieces=sum(r["pieces"] for r in geometry),vertices=sum(len(r["positions"]) for r in geometry),
          transitions=dict(changes),new=marks["new"],lost=marks["lost"],common=marks["both"],neither=marks["neither"],
          fromSingle=sum(score(a) and not score(s) for a,s in zip(rows,ref)),
          lostSingle=sum(not score(a) and score(s) for a,s in zip(rows,ref)),
          examples=illustrations,best=snapshot(best) if best else None,
          saved=sum(gain(r)>0 for r in allow),covers=sum(r["money"]["marginA"]>=0 for r in allow),
          target=sum(r["money"]["marginA"]>=300000 for r in allow),
          joint=sum(r["money"]["joint"] for r in allow),realAuthorization=None,
          appliedStack=sum(r["geom"]["stacked"]>0 for r in allow),clockMiss=sum(r["clock"]!="OK" for r in rows),
          uprightAlert=sum(u[1]>0 for u in risk),criticalOnly=sum(not u[1] and u[2]>0 for u in risk),
          floorAlert=sum(u[3]>0 for u in risk),higherAlert=sum(u[4]>0 for u in risk),
          totalInterfaces=sum(u[0] for u in risk),frontN=[max((u[i] for u in risk),default=None) for i in (5,6,7)],
          tightestSlackS=min((a["slack"] for a in allow),default=None),
          p10p50p95={k:quantiles([a[k] for a in allow]) for k in ("massBps","volumeBps","floorBps","slack")})


def aggregate(mode,rows,old,single,truck_count):
    out=tally(mode,rows,old,single)
    out["fleet"]=[tally(mode,rows[j::truck_count],old[j::truck_count],single[j::truck_count]) for j in range(truck_count)]
    for key in ("total","nominal","eligible","saved","new","lost","common","neither","joint","verifiedPieces","vertices"):
        need(sum(s[key] for s in out["fleet"])==out[key],"group summary "+key)
    need(out["new"]+out["common"]==out["eligible"] and out["total"]==3200,"paired denominators")
    return out
