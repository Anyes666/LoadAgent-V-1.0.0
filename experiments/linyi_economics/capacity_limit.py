"""Supplement to the already verified LY-ECO-1.0 delivery. Python 3.10+, stdlib only."""
from collections import defaultdict
import csv
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
import io
import json
from math import prod
from pathlib import Path
import sys


INDEX = "20516bf59883b2195837d13ef0795705d745d871cf56d1775b421958acdef68b"
KEYS = ["data/profiles.json", "data/model.json", "data/CONT_vehicles.json", "data/checks.json",
        "data/groups.json", "data/history/EXT.json", "tables/03_目的点.csv",
        "source/experiments/linyi_economics/design.json",
        "source/experiments/linyi_viability/design.json"]
FEN = 300000


def require(test, reason):
    if not test:
        raise ValueError(reason)


def inputs(root):
    root = root.resolve()
    index = (root/"sha256.json").read_bytes()
    require(sha256(index).hexdigest()==INDEX, "use the accepted 020021 archive")
    hashes = json.loads(index)
    out = []
    for key in KEYS:
        path = (root/key).resolve()
        require(path.is_relative_to(root), "outside package")
        blob = path.read_bytes()
        require(sha256(blob).hexdigest()==hashes[key], "input changed "+key)
        if key.endswith(".csv"):
            out.append(list(csv.reader(io.StringIO(blob.decode("utf-8-sig"))))[1:])
        else:
            out.append(json.loads(blob))
    return out


def ceiling(rows, resource, capacity):
    """Rows are (integer revenue, length incl. gaps, area). No item availability assumed."""
    require(resource in (1,2) and type(capacity) is int and capacity>0, "capacity")
    if not rows:
        return None
    require(all(type(r[0]) is int and type(r[resource]) is int and r[resource]>0 for r in rows),
            "ticket dimension")
    density = max(F(0), max(F(r[0],r[resource]) for r in rows))
    upper = int(density*capacity)
    require(all(r[0]*density.denominator <= density.numerator*r[resource] for r in rows),
            "certificate")
    return dict(ratio=[density.numerator,density.denominator], upperFen=upper)


def metadata(p):
    units = p["units"]
    require(units and sum(u["pieces"] for u in units)==p["pieces"] and
            all(len(u["mm"])==3 and all(type(k) is int and k>0 for k in u["mm"]) for u in units),
            "incomplete units")
    space = sum(prod(u["mm"]) for u in units)
    area = sum(prod(u["mm"][:2]) for u in units)
    mass = sum(u["grossG"] for u in units)
    length = sum(u["mm"][0]+50 for u in units)
    require(p["packed"]==[space,mass,1] and p["area"]==area, "profile receipt")
    return p["netFreightFen"], length, area


def margins(rows, truck):
    l,w,_ = truck["mm"]
    fee = truck["cost_fen"]
    out = dict(mm=l,fee=fee,usable=l-250,area=l*w)
    for dim, name, capacity in ((1,"line",l-250),(2,"projection",l*w)):
        bound = ceiling(rows,dim,capacity)
        if bound is not None:
            a = bound["upperFen"]-fee
            bound.update(marginA=a,covered=a>=0,target=a>=FEN)
        out[name] = bound
    return out


def network(ps, model, trucks, published):
    strict = {k for k,t in enumerate(model["templates"][:len(ps)]) if t["eligible"]}
    standard = {k for k,p in enumerate(ps) if p["channel"]=="STANDARD"}
    require(strict<=standard and (len(ps),len(strict),len(standard))==(1399,197,640), "cohorts")
    require(len(published)==24 and {r[0] for r in published}=={p["stop"] for p in ps}, "stops")
    members = {k:metadata(ps[k]) for k in standard}
    require(all(members[k][1]==model["templates"][k]["dx"] for k in strict), "length convention")
    results = []
    summary = []
    for name, pool, col in (("STRICT",strict,5),("STANDARD",standard,7)):
        for row in published:
            stop = row[0]
            rows = [members[i] for i in sorted(pool) if ps[i]["stop"]==stop]
            require(len(rows)==int(row[col]), "point count")
            results.extend(dict(scope=name,stop=stop,templates=len(rows),**margins(rows,t)) for t in trucks)
        for truck in trucks:
            length = truck["mm"][0]
            cases = [z for z in results if z["scope"]==name and z["mm"]==length]
            for kind in ("line","projection"):
                active = [z for z in cases if z[kind] is not None]
                summary.append(dict(scope=name,mm=length,measure=kind,points=len(active),empty=len(cases)-len(active),
                   belowFee=sum(not z[kind]["covered"] for z in active),
                   belowTarget=sum(not z[kind]["target"] for z in active),
                   notExcluded=[z["stop"] for z in active if z[kind]["target"]],
                   bestA=max(z[kind]["marginA"] for z in active)))
    require(len(results)==240 and len(summary)==20, "network count")
    return results,summary


def factors(spec, rates):
    # Convert yuan per tonne, cubic metre, square metre to fen per g, mm3, mm2.
    raw = [(0,0)]+[(k,0) for k in spec["mass_yuan_t"]]+[(0,k) for k in spec["cube_yuan_m3"]]+spec["mixed"]
    factors = [(F(g,10000), F(v,10000000), F(0)) for g,v in raw]
    factors.extend((F(0), F(0), F(a,10000)) for a in rates)
    require(all(v>=0 for c in factors for v in c), "certificate direction")
    return factors


def daily_rows(rows, group):
    """One chosen template has identical fee and dimensions at any occurrence."""
    seen, retained = set(), set()
    original, any_day, only_three = [],[],[]
    for day,j,first in rows:
        if first:
            require((day,j) not in retained, "duplicate daily first")
            retained.add((day,j))
            original.append(j)
        if (day,j) not in seen:
            any_day.append(j)
        if j not in group or (day,j) not in seen:
            only_three.append(j)
        seen.add((day,j))
    require(len(original)<=len(any_day)<=len(only_three)<=len(rows),"daily scope")
    return original, any_day, only_three


def candidates(ps, model, ext, senders, batches, trucks, spec, rates):
    # Work on exactly the frozen windows. Do not choose vehicles, loads, or calls.
    ids = [j for j,p in enumerate(ps) if p["stop"]=="L04-P01" and p["channel"]=="STANDARD"]
    net = {j:ps[j]["netFreightFen"] for j in ids}
    ranking = sorted(ids,key=lambda j:(-net[j],j))
    require(len(ids)==28 and net[ranking[2]]>net[ranking[3]], "third place tie")
    high = set(ranking[:3])
    require(sum(net.values())==659400 and sum(net[j] for j in high)==406000 and
            not any(model["templates"][j]["eligible"] for j in high), "concentration")
    grouped = defaultdict(list)
    daily = set()
    for row,(arrival,k) in zip(ext,model["stream"],strict=True):
        j=k%len(ps)
        if j not in net:
            continue
        day = arrival//86400
        require(row["day"]==day and row["first"]==((day,j) not in daily) and row["net"]==net[j]
                and row["base"]==ps[j]["id"] and row["point"]=="L04-P01", "day identity")
        daily.add((day,j))
        item=(row["scan"],(day,j,row["first"]))
        grouped[None].append(item)
        grouped[senders[j]].append(item)
    require(len(grouped[None])==773 and len(daily)==499, "point sample")
    reach=spec["deadline"]-spec["response"]-spec["gate"]-spec["dock"]
    require(reach==170540 and spec["target"]==FEN, "time gate")
    coeffs=factors(spec,rates)
    def dot(a,b):
        return sum(x*y for x,y in zip(a,b,strict=True))
    dims={j:(ps[j]["packed"][1],ps[j]["packed"][0],ps[j]["area"]) for j in ids}
    credit={j:[max(0,net[j]-dot(h,dims[j])) for h in coeffs] for j in ids}
    answers=[]
    for case in batches:
        types=case["group"]
        truck=next(t for t in trucks if t["mm"][0]==case["length"])
        target=truck["cost_fen"]+FEN
        capacity=truck["payload_g"],truck["limit_mm3"],prod(truck["mm"][:2])
        base=[dot(h,capacity) for h in coeffs]
        def cap(items):
            return int(min(c+sum(credit[item][j] for item in items) for j,c in enumerate(base)))
        proofs=[]
        for old in case["windows"]:
            start=old["start"]
            matches=[]
            for key,source in grouped.items():
                if (key is None)!=(types=="STOP") or not any(t==start for t,_ in source):
                    continue
                rows=[r for t,r in source if start<=t<=start+reach]
                if (len(rows)==old["tickets"] and len({j for _,j,_ in rows})==old["unique"]
                     and sum(int(r[-1]) for r in rows)==old["daily"]):
                    matches.append(rows)
            require(len(matches)==1,"ambiguous sender window")
            rows=matches[0]
            first, any_day, limited=daily_rows(rows, high)
            raw=[r[1] for r in rows]
            bounds=[cap(to_use) for to_use in (first,any_day,limited,raw)]
            require(bounds==sorted(bounds) and [bounds[0],bounds[3]]==[old["dailyNet"],old["replayNet"]],
                    "published upper bound")
            proofs.append(bounds)
        scenarios={}
        for j,name in enumerate(("first","any","top3","raw")):
            scenarios[name]=dict(bestFen=max(p[j] for p in proofs),notExcluded=sum(p[j]>=target for p in proofs))
        answers.append(dict(group=types,length=case["length"],count=len(proofs),targetFen=target,**scenarios))
    require([a["count"] for a in answers]==[84,257,79], "retained windows")
    return answers


def compute(root):
    ps,model,fleet,checks,groups,ext,published,spec,via=inputs(root)
    trucks=[v for v in fleet["templates"] if v["source"]=="CONTRACT"]
    require(sorted(t["mm"][0] for t in trucks)==[4200,6800,9600,13000,17500],"fleet")
    rows,summary=network(ps,model,trucks,published)
    review=candidates(ps,model,ext,groups["sender"],checks,trucks,spec,via["rates"]["floor"])
    return dict(source=INDEX,rows=rows,summary=summary,review=review,postHoc=True,dispatch=False,
                measured=False,holdout=False,optimization=False,business="NO_GO")


def csv_bytes(result):
    def money(fen):
        return f"{Decimal(fen)/100:.2f}"
    stream=io.StringIO(newline="")
    w=csv.writer(stream)
    header=["模板范围","点号","模板数","车长毫米","整车费元","可计单列毫米","单列门槛元每米","单列最高元每米"]
    for label in ("单列","单层总面积"):
        header.extend([label+v for v in ("净运费上界元","毛利A上界元","必要条件")])
    w.writerow(header)
    for row in result["rows"]:
        fee=row["fee"]
        d=row["line"]
        rate="" if d is None else f"{10*Decimal(d['ratio'][0])/d['ratio'][1]:.4f}"
        values=[{"STRICT":"严格候选","STANDARD":"假设补证"}[row["scope"]],row["stop"],row["templates"],
                row["mm"],money(fee),row["usable"],f"{10*Decimal(fee+FEN)/row['usable']:.4f}",rate]
        for key in ("line","projection"):
            c=row[key]
            if c is None:
                values.extend(["","","无该类模板"])
            else:
                label="未排除" if c["target"] else ("不足三千" if c["covered"] else "不足车费")
                values.extend([money(c["upperFen"]),money(c["marginA"]),label])
        w.writerow(values)
    return stream.getvalue().encode("utf-8-sig")


if __name__=="__main__":
    result=compute(Path(sys.argv[1]))
    print(json.dumps(dict(sha256=sha256(csv_bytes(result)).hexdigest(),**result),ensure_ascii=False))
