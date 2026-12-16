"""Fixed-clock necessary tests. The original calendar is never rescheduled."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate
from .archive import check
from .mechanics import (FIX,DUE,DAY,TARGET,MOVE,OPER,MINIMUM,select,fitting,check_source)
from .proof import limit,values
from .supports import rates as price_coefficients,mass_volume,confirm

LOOK=DUE-FIX
COLUMNS=("a","b","c","ac","aac","acc","bc","z")
MODES=("FLEX","CANCEL","RESERVE","HANDOFF")


def marginal_caps(ext,buses):
    """Upper bound for any subset. A full release of the floor includes its fixed term once."""
    cap={}
    for n,b in enumerate(buses):
        ids=b["ids"]
        price=sum(ext[i]["price"] for i in ids)
        work=sum(ext[i]["work"] for i in ids)
        floor=MINIMUM+2*work
        check(ids and (price,max(0,floor-price))==(b["purchase"],b["topup"]),"old invoice")
        for j,i in enumerate(ids):
            check(i not in cap and ext[i]["bus"]==n,"old membership")
            cap[i]=(ext[i]["price"] if price>=floor else 2*ext[i]["work"]+
                    MINIMUM//len(ids)+int(j<MINIMUM%len(ids)))
        check(sum(cap[i] for i in ids)==max(price,floor),"full refund")
    check(len(cap)==len(ext),"scope")
    return cap


def starts(seconds):
    check(seconds==sorted(seconds),"order")
    return [(x,i,bisect_right(seconds,x+LOOK)) for i,x in enumerate(seconds)
            if i==0 or x!=seconds[i-1]]


def open_at(time,row):
    # Same second as handoff start: decision is processed first, matching the fixed-lot rule.
    return time<=row["call"]


def cancel_spans(seconds,rows,ext):
    result=[]
    for second,i,end in starts(seconds):
        stop=bisect_right(seconds,second)
        latest=max(ext[rows[j][2]]["call"] for j in range(i,stop))
        result.append((second,i,min(end,bisect_right(seconds,latest))))
    return result


def deferred(seconds):
    result=[]
    for day in range(1,31):
        call=day*DAY+14400
        result.append((call,bisect_left(seconds,call-LOOK),bisect_right(seconds,call)))
    return result


def choose_limit(s,v,env):
    # Env holds price-independent support inequalities for unlimited replication.
    A=min(s["a"],env["net"])
    B=min(s["b"]-OPER,env["preWork"])
    C=min(s["c"]-MOVE,env["preGain"])
    joint=min(env["joint"],limit(s),A-TARGET,B,C-1)
    strong=min(joint,env["strong"],limit(s,TARGET),B-TARGET)
    zero=min(joint,s["z"]-MOVE-1,env["noRefund"]-1)
    return A,B,C,joint,strong,zero


def prefixes(entries,spans,area,prices):
    """Nonnegative linear inequalities. A price in yuan/m² corresponds to 1/10000 fen/mm²."""
    out=[{} for _ in spans]
    floor=[e[1].area for e in entries]
    for j,key in enumerate(COLUMNS):
        number=[e[3][j] for e in entries]
        plus=list(accumulate((max(0,n) for n in number),initial=0))
        scores=[plus[b]-plus[a] for _,a,b in spans]
        for p in prices:
            room=area*p
            # All costs are nonnegative. A support with zero residual cannot beat this term.
            if not scores or max(scores)<=room//10000:
                break
            adjusted=list(accumulate((max(0,n*10000-w*p) for n,w in zip(number,floor)),initial=0))
            scores=[min(s,(room+adjusted[b]-adjusted[a])//10000) for s,(_,a,b) in zip(scores,spans)]
        for z,s in zip(out,scores,strict=True):
            z[key]=s
    return out


def minimum_count(rows,need):
    total=0
    for k,a in enumerate(sorted((e[1].net for e in rows),reverse=True),start=1):
        total+=a
        if total>=need:
            return k
    return None


def strengthen(rows,deadline,call,v,ext,buses):
    """Necessary at the listed truck fee. Charge the common lower bound for group loading."""
    need=TARGET+v.fee
    keep=list(rows)
    while True:
        k=minimum_count(keep,need)
        if k is None:
            return None
        sec=sum(sorted(e[1].sec for e in keep)[:k])
        if call is not None:
            end=call+FIX+sec
            eligible=[e for e in keep if e[0]+DUE>=end]
        else:
            eligible=[e for e in keep if e[0]<=deadline-FIX-sec]
        if len(eligible)==len(keep):
            break
        keep=eligible
    ids={e[2] for e in keep}
    attrs=[]
    for _,t,i,z in keep:
        b=buses[ext[i]["bus"]]
        # A nonempty remainder must still cover its baseline operation.
        floor=b["purchase"]<b["extra"]
        reduce=0
        if floor and not all(index in ids for index in b["ids"]):
            reduce=z[2]+t.cash-(sum(ext[i][key] for key in
                                   ("preWait","readyWait","postWait","transfer"))+2*ext[i]["work"])
            check(reduce>=0,"negative floor credit")
        wait=(k-1)*(t.sec//18)
        a,balance,gain=t.net,t.worked-wait,z[2]-reduce-wait
        attrs.append((a,balance,gain,a+gain,2*a+gain,a+2*gain,balance+gain,z[7]-wait))
    # A finite set of supporting prices is sufficient. No list of orders is selected.
    weight=[e[1].area for e in keep]
    caps={}
    for col,name in enumerate(COLUMNS):
        numbers=[q[col] for q in attrs]
        best=sum(max(q,0) for q in numbers)
        for q,w in set(zip(numbers,weight)):
            if q>0 and q*v.area<best*w:
                upper=q*v.area+sum(max(0,r*w-p*q) for r,p in zip(numbers,weight))
                best=min(best,upper//w)
        caps[name]=best
    prior=limit(caps)
    confirm(keep,attrs,v,caps)
    return dict(lowCount=k,bound=limit(caps),beforeProjection=prior,strong=limit(caps,TARGET),timeFloor=sec)


def group(traffic,scope,kind):
    for x,t,a,z in traffic:
        if select(a,scope,x["first"]):
            yield x[kind],(x["scan"],t,x["i"],z)


def sums(kept):
    return {key:sum(max(0,r[3][j]) for r in kept) for j,key in enumerate(COLUMNS)}


def review(rows,base,v,env,mode,prices,ext,buses,prior,survive,ratios,coeff,trace,point):
    seconds=[e[0] for e in rows]
    flex=mode in ("FLEX","CANCEL")
    if flex:
        spans=starts(seconds) if mode=="FLEX" else cancel_spans(seconds,rows,ext)
    else:
        spans=deferred(seconds)
    if mode!="HANDOFF":
        caps=prefixes(rows,spans,v.area,prices)
        mass_volume(rows,spans,caps,v,coeff)
    else:
        caps=None
    entry=dict(**base,clock=mode,length=v.length,fee=v.fee,windows=len(spans),tickets=len(rows),
        supplyMax=0,stockHits=0,stockNeed=None,netHits=0,cashHits=0,balanceHits=0,
        preliminary=0,remaining=0,postTarget=0,zero=0,netUpper=None,cashUpper=None,workUpper=None,
        timingOnly=0,projected=0,previousApplied=0,
        feeUpper=None,postFeeUpper=None,zeroFeeUpper=None,liveDays=0,days2=0,days7=0,
        percentages=[0]*len(ratios))
    live=set()
    flags=[(p*v.fee+50)//100 for p in ratios]
    for code,(time,start,end) in enumerate(spans):
        items=rows[start:end]
        if mode=="HANDOFF":
            items=[y for y in items if open_at(time,ext[y[2]])]
        s=caps[code] if caps is not None else sums(items)
        n=sum(q[1].net for q in items)
        check(n>=s["a"],"gross envelope")
        entry["supplyMax"]=max(entry["supplyMax"],n)
        required=minimum_count(items,TARGET+v.fee) if n>=TARGET+v.fee else None
        if required is not None:
            entry["stockHits"]+=1
            entry["stockNeed"]=min(required,entry["stockNeed"] or required)
        if not items:
            continue
        a,b,c,joint,strong,zero=choose_limit(s,v,env)
        entry["netHits"]+=a>=v.fee+TARGET
        entry["cashHits"]+=c>v.fee
        entry["balanceHits"]+=b>=v.fee
        for name,value in zip(("netUpper","workUpper","cashUpper","feeUpper","postFeeUpper","zeroFeeUpper"),
                              (a,b,c,joint,strong,zero),strict=True):
            prev=entry[name]
            if prev is None or value>prev:
                entry[name]=value
        for i,fee in enumerate(flags):
            entry["percentages"][i]+=int(joint>=fee)
        if joint<v.fee:
            continue
        entry["preliminary"]+=1
        # Additional order-wise admission and a tighter service bound for the reference price only.
        selected=[y for y in items if fitting(y[1],v)]
        if flex and not any(y[0]==time for y in selected):
            continue
        more=strengthen(selected,time+DUE,None if flex else time,v,ext,buses)
        if not more:
            continue
        entry["timingOnly"]+=more["beforeProjection"]>=v.fee
        entry["projected"]+=more["bound"]>=v.fee
        overlap=(v.length,point,time) in prior if flex and point else None
        trace.append(dict(**base,clock=mode,length=v.length,startS=time,fee=v.fee,
                         before=joint,legacy=overlap,**more))
        if more["bound"]<v.fee:
            continue
        if overlap is False:
            # The current set is a subset of the legacy STANDARD case for this stop and start.
            entry["previousApplied"]+=1
            continue
        if flex and point:
            strong=min(strong,prior[(v.length,point,time)][-1])
        entry["remaining"]+=1
        entry["postTarget"]+=min(strong,more["strong"])>=v.fee
        entry["zero"]+=zero>=v.fee
        day=time//DAY+(1 if flex else 0)
        live.add(day)
        if not flex:
            entry["days2"]+=int(day%2==0)
            entry["days7"]+=int(day%7==0)
        survive.append(dict(**base,clock=mode,length=v.length,startS=time,stock=n,
             previousSameStart=overlap,**more))
    entry["liveDays"]=len(live)
    check(entry["postTarget"]<=entry["remaining"]<=entry["preliminary"]<=min(
          entry["netHits"],entry["cashHits"],entry["balanceHits"],entry["stockHits"]) and
          entry["percentages"]==sorted(entry["percentages"],reverse=True),"screen sequence")
    return entry


def compute(d,unlimited):
    ts,vehicles=check_source(d)
    ext,buses=d["history/EXT"],d["history/buses"]
    refund=marginal_caps(ext,buses)
    traffic=[]
    for x,(_,idx) in zip(ext,d["model"]["stream"],strict=True):
        j=idx%1399
        if j in ts:
            t=ts[j]
            old=sum(x[k] for k in ("transfer","preWait","readyWait","postWait"))
            charges=values(t,old+refund[x["i"]],old)
            traffic.append((x,t,d["labels"][j],charges))
    env={(x["location"],x["pool"],x["length"]):x for x in unlimited["rows"] if x["mode"]=="P"}
    before={(z[2],z[3],z[4]):z for z in d["detail/windows"] if z[1]=="P"}
    single={line["code"]:line["points"][0] for line in d["network"] if len(line["points"])==1}
    coeff=price_coefficients(d["priorPolicy"])
    trace=[]
    check(all(z[0]=="STANDARD" for z in before.values()),"legacy scope")
    rates=d["layerPolicy"]["rates"]["floor"]
    check(rates==sorted(rates) and len(before)==171,"previous coverage")
    result=[]
    survivors=[]
    for scope in d["design"]["traffic"]:
        for level,key in (("stop","point"),("lane","lane")):
            locations=[p for line in d["network"] for p in
                       (line["points"] if key=="point" else [line["code"]])]
            grouped=defaultdict(list)
            for place,record in group(traffic,scope,key):
                grouped[place].append(record)
            for place in locations:
                rows=sorted(grouped[place],key=lambda e:(e[0],e[2]))
                for v in vehicles:
                    ceiling=env[place,scope[0],v.length]
                    for clock in MODES:
                        base=dict(location=place,pool=scope,level=level)
                        result.append(review(rows,base,v,ceiling,clock,rates,ext,buses,
                                             before,survivors,d["design"]["pricePct"],coeff,trace,
                                             place if level=="stop" else single.get(place)))
    summary=[]
    for scope in d["design"]["traffic"]:
        for level in ("stop","lane"):
            for clock in MODES:
                for truck in vehicles:
                    subset=[r for r in result if r["pool"]==scope and r["level"]==level and
                            r["clock"]==clock and r["length"]==truck.length]
                    block=dict(pool=scope,level=level,clock=clock,length=truck.length)
                    for key in ("tickets","windows","stockHits","netHits","cashHits","balanceHits",
                                "preliminary","timingOnly","projected","previousApplied","remaining","postTarget","zero","days2","days7"):
                        block[key]=sum(x[key] for x in subset)
                    block["coverage"]=[sum(x["percentages"][i] for x in subset) for i in range(5)]
                    for k in ("netUpper","workUpper","cashUpper","feeUpper","postFeeUpper","zeroFeeUpper"):
                        block[k]=max((r[k] for r in subset if r[k] is not None),default=None)
                    if scope in ("S","B") and level=="stop" and clock=="FLEX":
                        prior,=[r for r in d["receipts/bounds"]["rows"] if r["mode"]=="P" and
                            r["scope"]==("STRICT" if scope=="S" else "STANDARD") and r["length"]==truck.length]
                        check(all(block[k]==prior[k] for k in ("windows","tickets")),"clock mismatch")
                        block["oldRemaining"]=prior["floorZero"]
                        check(block["remaining"]<=prior["floorZero"] and block["postTarget"]<=prior["floorTarget"],"unmerged bound")
                    summary.append(block)
    check(len(result)==2960 and len(summary)==160 and sum(z["remaining"] for z in summary)==len(survivors),
          "calendar completeness")
    return dict(summary=summary,rows=result,eligible=False),dict(rows=survivors,refinements=trace)
