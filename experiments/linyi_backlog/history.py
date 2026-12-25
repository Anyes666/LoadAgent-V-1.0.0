"""Reopen the original workbooks. Never emit original identifiers or free-text remarks."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import pairwise
import re

import openpyxl
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, scaled, sha, table
from experiments.linyi_single_lane.analysis import sheet


EPOCH = datetime(2025,7,1)


def clock(s):
    return (EPOCH+timedelta(seconds=s)).isoformat(" ")


def seconds(value):
    return int((datetime.fromisoformat(str(value))-EPOCH).total_seconds())


def extract_note(text):
    """Keep exactly two whitelisted fields, with evidence type 'remark'."""
    hit = re.match(r"^(13(?:[.]75)?)米(合同车|外调车)",str(text or "").strip())
    if not hit:
        return None
    return (13000 if hit[1]=="13" else 13750,hit[2])


def original(rows, data):
    inventory = ROOT/"research/r32_real_data_audit/manifests/inventory.json"
    check(sha(inventory)==data["inventory"]["sha256"],"workbook list")
    target = {q["ref"]:q for q in rows}
    relation, headers, all_keys = {}, {}, set()
    for e in read(inventory)[:8]:
        k = e["source"]
        wanted = set(relation.values()) if k=="F08" else set()
        path = PRIVATE/e["file"]
        check(sha(path)==data[k]["sha256"]==e["sha256"],"raw file")
        book = openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            it = book.worksheets[0].values
            head = next(it)
            n = 0
            for j,line in enumerate(it,2):
                if j in e["nonrecord_rows"] or not any(v is not None for v in line):
                    continue
                ref = f"{k}:{j}"
                n += 1
                if k!="F08" and ref not in target:
                    continue
                r = dict(zip(head,line))
                if k=="F08":
                    key = str(r["发车批次"]).strip()
                    check(key and key not in all_keys,"ambiguous batch")
                    all_keys.add(key)
                    if key not in wanted:
                        continue
                    headers[key] = dict(ref=ref,dep=seconds(r["发车时间"]),count=int(r["总单数"]),
                                        source=extract_note(r["备注"]),status=r["批次状态"],
                                        vehicle=r["车牌号"],model_present=bool(r["需求车型"]),
                                        kg=scaled(r["装车重量"],1000),cube=scaled(r["装车体积"],10**9),
                                        pieces=int(r["装车件数"]),cost=scaled(r["运输费合计"],100))
                    continue
                q = target[ref]
                check((q["source_n"],q["grams"],q["declared"],q["freight"],q["scan"])==
                      (int(r["件数"]),scaled(r["重量(KG)"],1000),scaled(r["体积"],10**9),
                       scaled(r["合计运费"],100),seconds(r["入库时间"])),"raw quantities")
                check(q["i"] not in relation and r["运单状态"]=="已签收","raw order status")
                relation[q["i"]] = str(r["干线批次"]).strip()
            check(n==e["valid"],"worksheet count")
        finally:
            book.close()
        check(sha(path)==e["sha256"],"raw file changed")
    check(len(relation)==662 and len(all_keys)==2407 and len(headers)==23,"coverage")
    return relation,headers


def join(rows, data):
    relation,headers = original(rows,data)
    paths = {k:ROOT.parent/data[k]["reference"] for k in ("orders","batches")}
    check(all(sha(v)==data[k]["sha256"] for k,v in paths.items()),"R32 files")
    lookup = {q["ref"]:q for q in rows}
    groups = defaultdict(list)
    r32 = {h["trip_id"]:h for h in table(paths["batches"]) if h["ref"].startswith("F08:")}
    check(len(r32)==2407,"direct keys")
    seen,links = set(),{}
    for r in table(paths["orders"]):
        if r["ref"] not in lookup:
            continue
        q = lookup[r["ref"]]
        i = q["i"]
        check(i not in seen and r["status"]=="已签收","ticket mismatch")
        seen.add(i)
        hdr = headers.get(relation[i])
        h = r32.get(r["line_batch"])
        check(bool(hdr)==bool(h)==q["matched"],"direct link")
        if not h:
            continue
        check(hdr["ref"]==h["ref"] and hdr["status"]==h["status"]=="已卸车" and
              hdr["dep"]==seconds(h["departure"]) and hdr["count"]==int(h["tickets"]) and
              hdr["cost"]==scaled(h["transport_fee"],100) and hdr["source"] and hdr["vehicle"] and
              h["origin"]==r["origin"] and h["destination"]==r["destination"],"header mismatch")
        groups[hdr["ref"]].append(q)
        links[i]=hdr
    check(len(seen)==662 and len(links)==659 and len(groups)==23,"partial links")
    linktime = [h["dep"]-rows[i]["scan"] for i,h in links.items()]
    plates = defaultdict(list)
    stat = Counter()
    out = []
    for serial,group in enumerate(sorted(groups.values(),key=lambda g:links[g[0]["i"]]["dep"]),1):
        head = links[group[0]["i"]]
        length,source = head["source"]
        size = len(group)
        check(all(x<y for x,y in zip([size]+[sum(q[k] for q in group) for k in ("source_n","grams","declared")],
                                     [head[k] for k in ("count","pieces","kg","cube")],strict=True)),
              "check history unit undercoverage")
        plates[head["vehicle"]].append(head["dep"])
        stat["header_n"]+=head["count"]
        stat["remark_"+str(length)]+=1
        stat["contract" if source=="合同车" else "outside"]+=1
        stat["model_present"]+=head["model_present"]
        stat["header_above_nominal_box"]+=head["cube"]>length*2450*3000
        out.append(dict(no=serial,length=length,remark=source,partial=size,count=head["count"],
                        ids=sorted(q["i"] for q in group),departure=head["dep"]))
    gaps = [b-a for t in plates.values() for a,b in pairwise(sorted(t))]
    desc = dict(signed=len(rows),matched=len(links),batches=len(groups),unloaded=len(groups),
                before_in=sum(d<0 for d in linktime),within=sum(0<=d<=172800 for d in linktime),
                after=sum(d>172800 for d in linktime),distinct_plates=len(plates),
                repeat_gaps=len(gaps),min_repeat_gap=min(gaps),max_repeat_gap=max(gaps),
                lowest_fee=min(h["cost"] for h in links.values()),highest_fee=max(h["cost"] for h in links.values()),
                **stat)
    return desc,out,links


def floor_audit(grouping, scenarios, private):
    metrics,details = {},[]
    for key,x in scenarios.items():
        floors = []
        for group in grouping:
            active = [x["goods"][i] for i in group["ids"] if not x["goods"][i]["blocks"]]
            ground = sum(q["mm"][0]*q["mm"][1]*len(q["columns"]) for q in active)
            adjusted = sum(q["area"] for q in active)
            observed_proxy = group["length"]*2450
            # Margin-free check uses the entire floor, keeping the fixed vertical grouping.
            entry=dict(case=key,batch=group["no"],seen=group["partial"],header=group["count"],
                       evaluated=len(active),floor=adjusted,plain=ground,
                       nominal_plain=observed_proxy,over=adjusted>40537500,
                       over_plain=ground>42875000,over_remark=ground>observed_proxy,
                       min_big_trips=(adjusted+40537500-1)//40537500)
            details.append(entry)
            floors.append(entry)
        metrics[key] = {z:sum(q[z] for q in floors) for z in ("evaluated","floor","plain","nominal_plain",
                                                            "over","over_plain","over_remark","min_big_trips")}
    sheet(private/"历史同批占地.csv",details)
    return metrics


def special(rows, scenarios, names, links, private):
    common = set.intersection(*(set(v["trace"]["unresolved"]) for v in scenarios.values()))
    all_held = [r["i"] for r in rows if r["blocks"]]
    check(len(common)==6 and len(all_held)==8 and common.issubset(all_held), "coverage across scenarios")
    details = []
    for i in all_held:
        q = rows[i]
        h = links[i]
        n = q["source_n"]
        a,b,_ = q["mm"]
        cap = (17250//(a+50))*(2350//(b+50))
        age = h["dep"]-q["scan"]
        details.append(dict(样本内序号=i+1,品类=names[i],八组共同受阻="是" if i in common else "否",
                    原登记件=n,原重量千克=q["grams"]/1000,原体积方=q["declared"]/1e9,原合计运费元=q["freight"]/100,
                    原单状态="已签收",关联批次状态=h["status"],备注名义车长米=h["source"][0]/1000,
                    备注车源=h["source"][1],登记至关联发车秒=age,登记至关联发车小时=round(age/3600,3),
                    入库登记=clock(q["scan"]),模拟齐备=clock(q["scan"]+1800),模拟最晚离场=clock(q["scan"]+172800),
                    计算每登记件平均千克=round(q["grams"]/(n*1000),3),按两吨至少独立搬运次=(q["grams"]+1999999)//2000000,
                    D2所需列=len(q["columns"]),模型长车同向同底最多列=cap,D2冲突="、".join(
                        {"grid":"位置","lift":"举升"}[v] for v in q["blocks"]),
                    模拟责任="保留原票，未安排承运",专门承运与交接费用="未知",实际净收入="未知"))
    sheet(private/"特殊票责任核对.csv",details)
    def subtotal(ii):
        return dict(n=len(ii),pieces=sum(rows[i]["source_n"] for i in ii),grams=sum(rows[i]["grams"] for i in ii),
                    cube=sum(rows[i]["declared"] for i in ii),freight=sum(rows[i]["freight"] for i in ii),
                    linked=sum(i in links for i in ii),
                    contract=sum(links[i]["source"][1]=="合同车" for i in ii),
                    registered_within=sum(0<=links[i]["dep"]-rows[i]["scan"]<=172800 for i in ii))
    return dict(all_held=subtotal(all_held), common=subtotal(common),
                additional=subtotal(sorted(set(all_held)-common)), unknowns=dict(cost=None,net=None,release=None))
