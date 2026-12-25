"""Independent post-run evidence checks. No dispatch or change to the source run."""
from collections import Counter,defaultdict
import csv
from datetime import datetime
import hashlib
import json
from math import prod
import platform
import re
import shutil
import traceback

import openpyxl
from experiments.linyi_service import strip
from experiments.linyi_v21.cargo import reconstruct
from .source import HERE, ROOT, PRIVATE, check, sha, read, scaled
from .run import git, now, hashes
from .analysis import save, sheet

PARENT = "RUN_20261216_203216_diagnostic"


def inputs(rows, cfg, manifest):
    inventory = read(ROOT/"research/r32_real_data_audit/manifests/inventory.json")
    mapping = ROOT/"acceptance/临沂V2场景审计_20261213_193154/25点证据.csv"
    geo = PRIVATE/"企业训练数据集_v1/config/geometry_rules.json"
    development = read(ROOT/"experiments/linyi_v21/development.json")
    for key,path,expected in [
        ("stops",mapping,read(PRIVATE/cfg["prior"]/"manifest.json")["mapping"]),
        ("rules",geo,development["reference_hashes"]["templates"])]:
        check(sha(path)==expected,key)
        manifest[key]=dict(reference=path.relative_to(ROOT.parent).as_posix(),sha256=expected)
    with mapping.open(encoding="utf-8-sig") as f:
        stops = {r["到达部门原标签"]:r["研究点号"] for r in csv.DictReader(f)}
    groups = defaultdict(list)
    rules = read(geo)
    total = 0
    batches = {}
    for entry in inventory[:8]:
        code = entry["source"]
        path = PRIVATE/entry["file"]
        check(sha(path) == entry["sha256"] == manifest[code]["sha256"], "input identity")
        book = openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            tab = book.worksheets[0]
            values = tab.values
            headings = next(values)
            n=0
            for i,vals in enumerate(values,2):
                if i in entry["nonrecord_rows"]:
                    continue
                n+=1
                v=dict(zip(headings,vals))
                if code == "F08":
                    batches[v["发车批次"]]=v
                    continue
                total+=1
                if v["目的网点"] in stops:
                    ident=hashlib.sha256(f"{entry['sha256']}|{tab.title}|{i}".encode()).hexdigest()[:20]
                    groups[v["开单网点"],v["目的网点"]].append((ident,v))
            check(n==entry["valid"], "source record count")
        finally:
            book.close()
    direct=dict(max(groups.values(),key=len))
    check((total,sum(map(len,groups.values())),len(direct))==(64887,1769,662),"direct cohort")
    check(direct.keys()=={r["key"] for r in rows},"direct row match")
    t0=datetime.fromisoformat(cfg["origin"])
    linked=Counter()
    for q in rows:
        v=direct[q["key"]]
        for src,dst,scale in [("重量(KG)","grams",1000),("体积","declared",10**9),
                               ("合计运费","freight",100),("件数","pieces",1)]:
            check(q[dst]==scaled(v[src],scale),"raw quantity")
        for src,dst in [("入库时间","scan"),("开单时间","opened")]:
            check((datetime.fromisoformat(str(v[src]))-t0).total_seconds()==q[dst],"raw time")
        check((str(v["装车时间"]) < str(v["入库时间"])) == q["reversed_load"],"inverted records")
        b=batches.get(v["干线批次"])
        check(bool(b)==q["matched"],"batch ref")
        if b:
            linked[v["干线批次"]]+=1
            check(v["开单网点"]==b["网点"] and v["目的网点"]==b["到站"],"batch endpoints")
        raw = dict(id=q["key"],pieces=q["pieces"],weight_raw=str(v["重量(KG)"]),volume_raw=str(v["体积"]),
                   name_for_rules=re.sub(r"\s+","",str(v["货物名称"] or "")),scan_proxy=str(v["入库时间"]),
                   year=2025,lane_id="L09",candidate_stop_id="L09-P01",clock_source="reported_inbound_proxy")
        item=reconstruct(raw,rules,development["cargo"],"base")
        check(tuple(q["mm"])==item["mm"] and item["basis"]==q["basis"] and item["template"]==q["template"],"form")
    check([len(linked), sum(linked.values()),sum(batches[k]["总单数"] for k in linked)]==[23,659,1302],"header")
    return dict(original=total,exact_rows=len(rows),batch_tickets=sum(linked.values()),forms=len(rows))


def witness(cargo,model,placements):
    length,limit=((13000,30000000),(17500,40000000))[model]
    weight=mx=my=0
    parked=[]
    pos=iter(placements)
    for q in cargo:
        p=q["pieces"]
        a,b,c=q["mm"]
        for i in range(p):
            k,x,y,z=next(pos)
            check(k==f"{q['i']}.{i}" and z==0 and 150<=x<=length-a-150 and 75<=y<=2450-75-b
                  and c+85<=2900,"boundary")
            g=q["grams"]//p+int(i<q["grams"]%p)
            check(0<g<=2000000,"lift")
            for left,right,lo,hi,height in parked:
                if hi+50>y and y+b+50>lo:
                    check(x+a+50<=left or right+50<=x,"overlap")
                    check(x+a<=left or height<=85,"sweep")
            weight+=g
            mx+=(2*x+a)*g
            my+=(2*y+b)*g
            parked.append((x,x+a,y,y+b,c))
    check(next(pos,None) is None and weight==sum(q["grams"] for q in cargo)<=limit, "count or payload")
    check(sum(q["pieces"]*prod(q["mm"]) for q in cargo)<=length*2450*3000,"cube")
    check(2*length*weight<=5*mx<=8*length*weight and abs(my-2450*weight)<=400*weight,"center")
    return len(parked)


def diagnose(group,m,fleet):
    """At each x at most floor(W/w) rectangles of width >= w may cross.
    Integrating this count along x gives a necessary bound on their summed length.
    """
    length=[12750,17250][m]
    padded = [(q["mm"][0]+50,q["mm"][1]+50,q["pieces"]) for q in group]
    if sum(l*w*n for l,w,n in padded)>length*2350:
        return "excluded_area",None
    for width in sorted({w for _,w,_ in padded}):
        if sum(l*n for l,w,n in padded if w>=width)>length*(2350//width):
            return "excluded_width",None
    cargo=sorted(group,key=lambda q:-q["mm"][0])
    items=[]
    for q in cargo:
        g,r=divmod(q["grams"],q["pieces"])
        for i in range(q["pieces"]):
            items.append(dict(id=f"{q['i']}.{i}",mm=q["mm"],grossG=g+int(i<r),liftMm=85))
    v=fleet[m]
    demo=strip.pack(items,v)
    if demo:
        pos=strip.center_block(items,v,demo["placements"])
        if strip.projected(items,v,pos)["centered"]:
            witness(cargo,m,pos)
            return "fits_by_order",dict(model=m,ids=[q["i"] for q in cargo],positions=pos)
    return "unknown",None


def verify_trace(trace,score,rows,layouts,selected,delay):
    free,delays,fees,ids={},[],Counter(),[]
    time=prev=0
    check(trace["delay"]==delay,"ready offset")
    for trip in trace["trips"]:
        m,j=trip["vehicle"]
        token=(m,j)
        start=trip["call"]
        check(m in (0,1) and j in (0,1) and start>=free.get(token,0) and start>=prev and
              start!=trace["skip"] and start%14400==0,"fleet or wave conflict")
        prev=start+14400
        cargo=[rows[i] for i in trip["ids"]]
        arrival=start+1800
        dock=max(time,arrival+45)
        check(all(q["scan"]+delay<=start for q in cargo),"visibility")
        pos=layouts[tuple(trip["ids"]),m]
        check("positions" not in trip or trip["positions"]==pos,"trace layout")
        time=dock+415+30*sum(q["pieces"] for q in cargo)
        free[token]=time+172800
        check([arrival,dock,time,free[token]]==[trip[k] for k in ("arrival","dock","exit","free")],"clock")
        bill=dict(transport=[730000,823048][m],freight_wait=sum((start-delay-q["scan"]+17)//18 for q in cargo),
                  vehicle_wait=(5*(dock-arrival)+2)//3,work=time-dock+90)
        check(trip["cost"]==bill,"charges")
        fees.update(bill)
        delays.extend(time-q["scan"] for q in cargo)
        ids+=trip["ids"]
    check(ids==[i for i in selected if not rows[i]["unresolved"]] and
          trace["unresolved"]==[i for i in selected if rows[i]["unresolved"]],"full denominator")
    late=sum(t>172800 for t in delays)
    check([score[k] for k in ("late","exits","open","on_time","covered","charges","cost","trips")]==
          [late,len(ids),len(selected)-len(ids),len(ids)-late,len(ids)==len(selected) and not late,dict(fees),
           sum(fees.values()),len(trace["trips"])],"reconciled totals")


def review(p,private,result,tmp,m):
    rows=read(private/"orders.json")
    cfg=read(HERE/"design.json")
    report=inputs(rows,cfg,m["data_hash"])
    print("Original rows, inverted times, line batches and 662 shape transformations checked.",flush=True)
    lay=read(private/"layouts.json")
    layouts={(tuple(r["ids"]),r["model"]):r["positions"] for r in lay}
    report["placements"]=sum(witness([rows[i] for i in ids],model,pos) for (ids,model),pos in layouts.items())
    check(len(layouts)==len(lay),"distinct layout keys")
    report["layouts"]=len(lay)
    fleet=read(p/"settings.json")["fleet"][-2:]
    summary=read(p/"summary.json")
    check([q["i"] for q in rows]==list(range(662)),"source order")
    blocked=[r for r in rows if r["unresolved"]]
    report["blocked"]={k:sum(q[k] for q in blocked) for k in ("grams","pieces","declared","freight")}
    # Independent whole-bill arithmetic under the inherited single layer rule.
    blocked_ids=[]
    total=0
    for q in rows:
        l,w,h=q["mm"]
        n=q["pieces"]
        total+=n*(l+50)*(w+50)
        if q["grams"]>2000000*n or h>2815 or n>(17250//(l+50))*(2350//(w+50)):
            blocked_ids.append(q["i"])
    check(blocked_ids==[r["i"] for r in blocked],"single exclusions")
    span=rows[-1]["scan"]+172800-rows[0]["scan"]
    available=(span//172800+1)*2*(12750+17250)*2350
    base=summary["profiles"]["base"]["bound"]
    check((total,available)==(base["demand"],base["capacity"]),"area certificate")
    report["interval"]=dict(required_mm2=total,maximum_mm2=available)
    cases,proofs,totals=[],[],Counter()
    for delay in cfg["ready_offsets_s"]:
        records=[read(private/f"continuous_{delay}.json")]+read(private/f"days_{delay}.json")
        for day,baseline in enumerate(records):
            selected=[q["i"] for q in rows if day==0 or q["scan"]//86400==day-1]
            verify_trace(baseline["trace"],baseline["score"],rows,layouts,selected,delay)
            totals["schedules"]+=1
            totals["trips"]+=len(baseline["trace"]["trips"])
            for j,b in enumerate(baseline["branches"]):
                verify_trace(b["trace"],b["score"],rows,layouts,selected,delay)
                totals["schedules"]+=1
                totals["trips"]+=len(b["trace"]["trips"])
                both=baseline["score"]["covered"] and b["score"]["covered"]
                diff=b["score"]["cost"]-baseline["score"]["cost"]
                check(both==b["both"] and b["diff"]==(diff if both else None),"fork score")
                check(b["trace"]["skip"]==baseline["trace"]["trips"][j]["call"] and
                      b["trace"]["trips"][j]["call"]==b["trace"]["skip"]+14400,"deferred wave")
                if not (day and delay==1800 and both):
                    continue
                st=baseline["trace"]["states"][j]
                t=st["call"]
                prior=baseline["trace"]["trips"][:j]
                departed={i for trip in prior for i in trip["ids"]}
                waiting=[rows[i] for i in selected if i not in departed and rows[i]["scan"]<=t-delay]
                check(len(waiting)==st["queued"],"visible queue")
                available={ (k,s) for k in (0,1) for s in (0,1) } - {tuple(x["vehicle"]) for x in prior if x["free"]>t}
                mx=max(k for k,_ in available)
                full="no_difference"
                same="no_difference"
                for kind,needed,count,model in [("full",st["time_changed"],len(waiting),mx),
                                                ("same",st["floor_changed"],st["floor_n"],st["floor_model"])]:
                    if not needed:
                        continue
                    value,demo=diagnose(waiting[:count],model,fleet)
                    if kind=="full":
                        full=value
                    else:
                        same=value
                    if demo:
                        proofs.append(dict(day=day,call=t,kind=kind,**demo))
                cases.append(dict(day=day,call_s=t,queued=len(waiting),actual_n=st["loaded"],floor_n=st["floor_n"],
                                  raw_time_changed=st["time_changed"],floor_time_changed=st["floor_time"],
                                  full=full,floor_offer=same,delta_fen=diff))
    report.update(totals)
    report["usable"]=len(cases)
    report["time_cases"]=Counter(row["full"] for row in cases)
    report["floor_cases"]=Counter(row["floor_offer"] for row in cases)
    report["readout"]=dict(technical="PASS",full_service=False,optimization=False,release=False)
    sheet(result/"audit_cases.csv",cases)
    save(tmp/"additional_positions.json",proofs)
    save(result/"checks.json",report)
    print(json.dumps(report,ensure_ascii=False))


def main():
    start=now()
    name=start.strftime("RUN_%Y%m%d_%H%M%S_review")
    out=ROOT/"artifacts/linyi_single_lane"/name
    p=out.parent/PARENT
    parent=read(p/"manifest.json")
    private=ROOT.parent/parent["private_output"]
    tmp=private.parent/name
    out.mkdir(parents=True)
    print(name,flush=True)
    m=dict(run_id=name,started_at=start.isoformat(),mode="POST_HOC_DIAGNOSTIC_AUDIT",status="PARTIAL",
           git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),stage="source",
           config_hash=sha(HERE/"review.md"),algorithm_version="SL1-Review-1",business_rules=parent["business_rules"],
           random_seed=None,method="deterministic certificate and single fixed ordering",
           command="python -B -X utf8 -m experiments.linyi_single_lane.review",cwd=str(ROOT),
           environment=dict(python=platform.python_version(),os=platform.platform(),openpyxl=openpyxl.__version__),
           private_output=tmp.relative_to(ROOT.parent).as_posix(),data_hash=dict(parent["data_hash"]),
           parent=PARENT, parent_hash=sha(p/"manifest.json"),exit_code=None)
    def mark():
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    ready=False
    try:
        mark()
        tmp.mkdir(parents=True)
        ready=True
        source=out/"source"
        for rel in [*parent["source_hashes"],"experiments/linyi_single_lane/review.py",
                    "experiments/linyi_single_lane/review.md","experiments/linyi_v21/cargo.py",
                    "experiments/linyi_v21/inputs.py","experiments/linyi_v21/__init__.py",
                    "tests/test_linyi_single_lane_review.py"]:
            dst=source/rel
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/rel,dst)
        m["source_hashes"]=hashes(source)
        check(all(sha(p/"source"/k)==m["source_hashes"][k]==v for k,v in parent["source_hashes"].items()),"snapshot")
        m["stage"]="parent"
        mark()
        check(parent["status"]=="SUCCESS" and hashes(private)==parent["private_hashes"],"private output hashes")
        check(all(sha(p/k)==v for k,v in parent["outputs"].items()),"aggregate output hashes")
        for key,r in parent["data_hash"].items():
            if not key.startswith("F"):
                check(sha(ROOT.parent/r["reference"])==r["sha256"],"input "+key)
        m["parent_inputs"]=dict(private=parent["private_hashes"],public=parent["outputs"])
        m["stage"]="recheck"
        mark()
        review(p,private,out,tmp,m)
        check(all(sha(ROOT/k)==v for k,v in m["source_hashes"].items()),"source integrity")
        (out/"run.log").write_text("PASS on source identities, rows, layouts, schedules and balances. Technical only.\n",encoding="utf-8")
        m.update(status="SUCCESS",exit_code=0,stage="completed")
    except Exception as e:
        m.update(status="FAILED",exit_code=1,error=type(e).__name__,missing="remaining checks")
        (out/"run.log").write_text("Failed at "+m["stage"]+" "+type(e).__name__,encoding="utf-8")
        if ready:
            (tmp/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(),private_hashes=hashes(tmp) if ready else {},
                 outputs={p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!="manifest.json"})
        mark()


if __name__=="__main__":
    main()
