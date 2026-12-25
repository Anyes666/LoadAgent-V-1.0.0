"""Frozen B/D/L/D2 and sensitivity arms. All ticket-level outputs stay in the private run."""
from collections import Counter, defaultdict
from datetime import datetime
from math import prod
import hashlib
import re

import openpyxl
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, scaled, sha
from experiments.linyi_single_lane.analysis import save, sheet
from .model import HandlingReplay, prepare, reasons
from .verify import audit, verify_goods


def extract(rows, cfg, manifest):
    inventory=ROOT/"research/r32_real_data_audit/manifests/inventory.json"
    check(sha(inventory)==manifest["inventory"]["sha256"],"invalid inventory")
    index={q["source"]:q for q in read(inventory)}
    refs={q["ref"]:q for q in rows}
    names={}
    counts=Counter()
    cohorts=defaultdict(Counter)
    labels=set(cfg["plate"]+cfg["possible"]+cfg["light"]+[cfg["cable"],"设备"])
    epoch=datetime(2025,7,1)
    for code in ["F01","F02","F03","F04","F05","F06","F07","F12"]:
        e=index[code]
        f=PRIVATE/e["file"]
        if code=="F12":
            manifest[code]=dict(reference="企业数据/F12",sha256=e["sha256"])
        check(sha(f)==manifest[code]["sha256"]==e["sha256"],"source workbook")
        book=openpyxl.load_workbook(f,read_only=True,data_only=True,keep_links=False)
        try:
            tab=book.worksheets[0]
            it=tab.iter_rows(min_row=e["header"] if "header" in e and type(e["header"])==int else (6 if code=="F12" else 1),
                             values_only=True)
            header=next(it)
            n=0
            for i,values in enumerate(it,7 if code=="F12" else 2):
                if i in e["nonrecord_rows"] or not any(v is not None for v in values):
                    continue
                n+=1
                v=dict(zip(header,values))
                if code=="F12":
                    counts["f12"]+=1
                    counts["f12_equal"]+=all(v[x]==v[y] for x,y in
                        [("装车件数","运单件数"),("装车重量(KG)","运单重量(KG)"),("装车体积","运单体积")])
                    counts["f12_n"]+=int(v["运单件数"])
                    continue
                counts["orders"]+=1
                ref=f"{code}:{i}"
                label=re.sub(r"\s+","",str(v["货物名称"] or ""))
                note=str(v.get("运单备注") or "")
                if label in labels:
                    side="inside" if ref in refs else "other"
                    cohorts[label][side]+=1
                    if v["件数"] and v["体积"] is not None and float(v["体积"])==5*float(v["件数"]):
                        cohorts[label][side+"_5m3"]+=1
                if ref not in refs:
                    continue
                q=refs[ref]
                ident=hashlib.sha256(f"{e['sha256']}|{tab.title}|{i}".encode()).hexdigest()[:20]
                check(q["key"]==ident and q["i"] not in names,"row lineage")
                for key,col,scale in [("pieces","件数",1),("grams","重量(KG)",1000),("declared","体积",10**9),
                                      ("freight","合计运费",100)]:
                    check(q[key]==scaled(v[col],scale),"source value mismatch")
                check((datetime.fromisoformat(str(v["入库时间"]))-epoch).total_seconds()==q["scan"],"scan proxy")
                counts["notes"]+=bool(note)
                counts["held_notes"]+=bool(q["unresolved"]) and bool(note)
                counts["dimension_hint"]+=bool(re.search(r"\d+(?:\.\d+)?\s*[xX×*]\s*\d+(?:\.\d+)?\s*[xX×*]\s*\d+",note))
                counts["held_unit_hint"]+=bool(q["unresolved"]) and bool(re.search(
                    r"\d+(?:\.\d+)?(?:张|片|包|卷|托|块|捆|件|箱|米|方|吨|公斤|厘米|毫米)|可叠|禁压|勿压|不能压|整托|木架|木箱",note))
                q["no_stack"]=bool(re.search(r"禁压|勿压|怕压|易碎|禁叠|勿叠|不可叠|不能叠|不能压|单放|不要压|禁止堆",note))
                counts["marked"]+=q["no_stack"]
                names[q["i"]]=label if label in labels else "其他"
            check(n==e["valid"],"record count "+code)
        finally:
            book.close()
        check(sha(f)==e["sha256"],"input changed")
    check(len(names)==len(refs)==662 and counts["orders"]==64887 and counts["f12"]==18,"scope")
    counts["held"]=sum(bool(q["unresolved"]) for q in rows)
    held=Counter(names[q["i"]] for q in rows if q["unresolved"])
    check(counts["held"]==13 and "其他" not in held,"historical exceptions")
    return names,dict(counts=counts,cohorts=cohorts,held=held)


def first_pass(src, names, settings, cfg, case):
    qlist=[]
    for row in src:
        label=names[row["i"]]
        q=prepare(row,label,case,cfg,settings)
        verify_goods(row,q,label,cfg,case)
        q["original_blocks"]=q.pop("unresolved")
        qlist.append(q)
    replay=HandlingReplay(qlist,settings)
    record=replay.trace(qlist,cfg["ready_s"])
    score,state=audit(qlist,record)
    check(len(state)==len(src)==662,"coverage")
    for q in qlist:
        i=q["i"]
        q.update(status=state[i],blocks=replay.why.get(i,[]))
        check((state[i]=="held")==bool(q["blocks"]),"held status")
        check(not reasons(q,replay.fleet[-1],settings) or state[i]=="held","bypass")
    score.update(original_released=sum(bool(q["original_blocks"]) and q["status"]!="held" for q in qlist),
                 original_timely=sum(bool(q["original_blocks"]) and q["status"]=="timely" for q in qlist),
                 new_held=sum(not q["original_blocks"] and q["status"]=="held" for q in qlist),
                 flags=Counter(code for reason in replay.why.values() for code in reason),
                 held_type=Counter(names[i] for i in record["unresolved"]))
    return qlist, record, score


def compare(left,right):
    a,ta=left
    b,tb=right
    check(len(a)==len(b)==662,"size")
    cells=Counter(x["status"]+"_"+y["status"] for x,y in zip(a,b,strict=True))
    common=sum(x["status"]!="held" and y["status"]!="held" for x,y in zip(a,b,strict=True))
    check(sum(cells.values())==662,"transition")
    ma={t["call"]:t for t in ta["trips"]}
    mb={t["call"]:t for t in tb["trips"]}
    shared=ma.keys() & mb.keys()
    return dict(cells=cells,common_sent=common,shared_calls=len(shared),
                changed_lists=sum(ma[k]["ids"]!=mb[k]["ids"] for k in shared),
                changed_models=sum(ma[k]["vehicle"][0]!=mb[k]["vehicle"][0] for k in shared),
                only_left=len(ma)-len(shared),only_right=len(mb)-len(shared))


def run_study(source,settings,reference,names,info,cfg,out,private,note):
    result=dict(evidence=info,cases={},comparisons={})
    traces={}
    table=[]
    controlled=[]
    for case in cfg["cases"]:
        goods,record,stats=first_pass(source,names,settings,cfg,case)
        if case=="B":
            original=reference["trace"]
            retraced=[{k:v for k,v in t.items() if k!="lifts"} for t in record["trips"]]
            check(retraced==original["trips"] and record["unresolved"]==original["unresolved"],"SL1 trace mismatch")
            check(stats["cost_fen"]==reference["score"]["charges"],"B pricing")
        traces[case]=(goods,record)
        save(private/(case+".json"),dict(goods=goods,trace=record,score=stats))
        result["cases"][case]=stats
        table.append(dict(情景=case,原票=662,按时=stats["timely"],超时=stats["late"],未发=stats["held"],
                          原受阻转按时=stats["original_timely"],原受阻转发出=stats["original_released"],
                          新受阻=stats["new_held"],车次含清场=stats["trips"],假设搬运件=sum(q["pieces"] for q in goods),
                          叠放票数=stats["stack_orders"],落地列数=stats["columns"],外扩地板平方米=f"{stats['area']/1e6:.3f}"))
        note(f"{case} timely={stats['timely']} late={stats['late']} held={stats['held']} trips={stats['trips']}")
    for a,b in [("B","D"),("B","L"),("D","D2"),("D2","D3"),("D2","M2"),("D2","S2"),("D2","T2")]:
        result["comparisons"][a+"_"+b]=compare(traces[a],traces[b])
    detail=[]
    for q in source:
        i=q["i"]
        if not q["unresolved"] and not any(arr[i]["blocks"] for arr,t in traces.values()):
            continue
        row=dict(样本内序号=i+1,品类=names[i],原件数=q["pieces"],原重量千克=q["grams"]/1000,原方数=q["declared"]/1e9,
                 每登记件平均千克=round(q["grams"]/q["pieces"]/1000,3),每登记件平均方数=round(q["declared"]/q["pieces"]/1e9,4))
        for c,(goods,rec) in traces.items():
            item=goods[i]
            row[c+"外廓毫米"]="×".join(map(str,item["mm"]))
            row[c+"搬运件"]=item["pieces"]
            row[c+"落地列"]=len(item["columns"])
            row[c+"结果"]={"held":"未发","timely":"按时","late":"超时"}[item["status"]]
            row[c+"限制"]="、".join({"lift":"单次举升","grid":"固定列位置","width":"门宽","height":"门高",
                "length":"长度","volume":"容积","weight":"总重","undecided":"试装未决"}[k] for k in item["blocks"])
        controlled.append(row)
        if q["unresolved"]:
            detail.append(row)
    check(len(detail)==13,"exception ledger")
    sheet(private/"原十三票逐项核对.csv",detail)
    sheet(private/"全部受阻并集.csv",controlled)
    sheet(out/"连续履约.csv",table)
    a,b,h=cfg["drum_mm"]
    result["cable_screen"]=dict(example_mm=cfg["drum_mm"],slots=(17250//(a+50))*(2350//(b+50)),
         exact_labels=sum(label==cfg["cable"] for label in names.values()),
         failed_n=sum(names[o["i"]]==cfg["cable"] and o["pieces"]>(17250//(a+50))*(2350//(b+50)) for o in source),
         large_envelope_mm3=max(o["pieces"]*a*b*h for o in source if names[o["i"]]==cfg["cable"]))
    result["all_timely_cases"]=[c for c,s in result["cases"].items() if s["on_time_all"]]
    result.update(optimization=False,operational_release=False)
    save(out/"summary.json",result)
