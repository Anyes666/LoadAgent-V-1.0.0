"""Rejoin only the registered cohort, with an independent recount of F11 and all three clocks."""
import csv
from datetime import datetime
from decimal import Decimal
from collections import Counter, defaultdict
from contextlib import closing
import openpyxl
from experiments.linyi_cargo_fit import inputs, coding, physics, verify
from .batch import Trial, HERE, ROOT, FIT, FIT_PIN, read, check, dump
from .extract import csv_table
from .money import _fen


def crosscheck(source,stops,refs,cohort,prices,study):
    """Count every registered bill for the day; match by exact source row, never by nearest time."""
    rows=set()
    total=0
    columns={"合计运费":"freightFen","单票毛利":"reportedTicketFen","结算干线费":"settledLineFen","净运费":"netFreightFen"}
    with closing(openpyxl.load_workbook(source,read_only=True,data_only=True)) as wb:
        sheet=wb.worksheets[0]
        cells=sheet.values
        head=list(next(cells))
        keys=["运单号","开单时间","目的网点","件数","重量","体积",*columns]
        check(all(head.count(k)==1 for k in keys),"F11 field identity")
        indices={k:head.index(k) for k in keys}
        for row_i,row in enumerate(cells,2):
            raw={k:row[i] for k,i in indices.items()}
            if not str(raw["运单号"] or "").strip():
                continue
            stamp=datetime.fromisoformat(str(raw["开单时间"]))
            if stamp.date().isoformat()!=study:
                continue
            total+=1
            stop=stops.get(raw["目的网点"])
            if not stop:
                continue
            check(row_i in refs and refs[row_i]["sheet"]==sheet.title,"unmapped matching row")
            key=refs[row_i]["ticket"]
            b=cohort[key]
            check(b["stop"]==stop and row_i not in rows,"duplicate destination join")
            for field,rate,alias in (("件数",1,"pieces"),("重量",1000,"weightG"),("体积",10**9,"declaredMm3")):
                check(Decimal(str(raw[field]))*rate==b[alias],"F11 quantity to execution model "+field)
            for heading,name in columns.items():
                check(_fen(raw[heading],heading)==prices[key][name],"F11 money to shadow account "+heading)
            rows.add(row_i)
    check(rows==set(refs) and total>=len(rows),"filtered population")
    return dict(datedRows=total,matched=len(rows),outside=total-len(rows))


def check_units(b,c):
    check(b["pieces"]==c["pieces"] and b["weightG"]==c["weight_g"] and b["declaredMm3"]==c["declared_mm3"],
          "ticket and archived cargo totals")
    if b["kind"]=="HOLD":
        check(not b["units"] and b["reason"],"placeholder execution")
        return
    check(not b["flags"] and b["units"],"flagged or missing cargo")
    pos=1
    for i,u in enumerate(b["units"],1):
        check(u["id"]==b["id"]+"."+str(i) and u["first"]==pos and u["last"]+1-pos==u["pieces"]>0,"piece sequence")
        for code,source in (("netG","weightG"),("declaredMm3","declaredMm3")):
            check(u[code]==physics.quantity(b[source],b["pieces"],pos-1,u["last"]),"piece share "+code)
        check(u["grossG"]==u["netG"]+u["tareG"],"tare")
        pos=u["last"]+1
    check(pos==b["pieces"]+1,"last piece")


def run(t,refs):
    t.m["stage"]="read-only source and code verification"
    frozen=read(t.pin("fit_manifest",FIT/"manifest.json",FIT_PIN,"cohort manifest"))
    vault=ROOT.parent/frozen["private_output"]
    _,p,pm=t.upstream(refs["prepared"],["payload.json","money.json"])
    payload=read(p/"payload.json")
    fees=read(p/"money.json")
    by_id=inputs.unique(payload["tickets"])
    tickets,links=[],[]
    for name,out in (("tickets.jsonl",tickets),("row_index.jsonl",links)):
        out.extend(inputs.lines(t.pin(name,vault/name,frozen["private_hashes"][name])))
    links=inputs.unique(links,"ticket")
    verify.audit_index(links)
    registered=inputs.unique(tickets,"ticket")
    pinned={}
    source=inputs.acquire(pinned)
    for k,(path,h) in pinned.items():
        check(frozen["data_hash"].get(k)==h,"unfrozen parent "+k)
        t.pin("source_"+k,path,h)
    check(set(by_id)==set(fees)==set(registered)==set(links)==set(source["alias"].values()),"source sets")
    with pinned["stop_mapping"][0].open(encoding="utf-8-sig",newline="") as f:
        mapping={r["到达部门原标签"]:r["研究点号"] for r in csv.DictReader(f)}
    check(len(mapping)==25 and set(mapping.values())==set(payload["params"]["stopLanes"]),"frozen network")
    t.m["stage"]="recount and rejoin"
    stats=crosscheck(pinned["F11"][0],mapping,inputs.unique(links.values(),"row"),by_id,fees,payload["day"])
    samples=defaultdict(dict)
    for r in inputs.lines(pinned["clock_2026"][0]):
        k=source["alias"][r["id"]]
        check(r["seed"] not in samples[k],"duplicate clock")
        samples[k][r["seed"]]=r["scan_estimate"]
    fields=[]
    verdicts=Counter()
    start=datetime.fromisoformat(payload["day"])
    for key,name in sorted(source["alias"].items()):
        record=registered[name]
        origin=source["orders"][key]
        cargo=source["shapes"]["base"][key]
        b=by_id[name]
        price=fees[name]
        ev=coding.code(origin["name_for_rules"],cargo)
        tests,_=physics.assess(cargo,source["equipment"],source["vehicles"],source["scene"]["geom"]["slotLimit"])
        check(b["flags"]==ev["flags"] and ev["hint"]==b["hint"] and b["route"]==coding.route(ev,cargo,tests),
              "raw name to flags and base routing")
        check(links[name]==dict(source["refs"][key],ticket=name) and origin["candidate_stop_id"]==b["stop"] and
              b["lane"]==origin["lane_id"],"source identity")
        check_units(b,cargo)
        opened=datetime.fromisoformat(record["opened"])
        check(opened==datetime.fromisoformat(origin["opened"]) and all(v is None for v in record["actual"].values()),
              "missing operational evidence")
        times=[samples[name][seed] for seed in (101,202,303)]
        check(len(samples[name])==3 and times==record["estimated_times"] and
              all(datetime.fromisoformat(x)>=opened for x in times) and
              [(datetime.fromisoformat(x)-start).total_seconds() for x in times]==b["scans"],"estimated clock changed")
        verdicts[b["kind"]]+=1
        parts=b["units"]
        fields.append([name,"F11",links[name]["row"],record["opened"],b["lane"],b["stop"],record["same_department"],
                      b["pieces"],b["weightG"],b["declaredMm3"],price["freightFen"],price["settledLineFen"],
                      price["netFreightFen"],price["reportedTicketFen"],None,*times,b["hint"],b["flags"],b["route"],
                      b["kind"],b["reason"],b.get("issues"),len(parts),parts[0]["carrier"] if parts else None,
                      sum(u["tareG"] for u in parts) if parts else None,[u["id"] for u in parts] if parts else None,
                      None,None,None,None,None,None])
    inputs.verify_unchanged(pinned)
    count=csv_table(t.private/"企业记录与派生字段.csv",
        "模拟票号 源表 原表行 开单登记 研究线 研究点 同名部门标记 件数 票重克假设 申报立方毫米假设 合计运费分 结算干线分 净运费分 单票毛利分 真实入仓扫描 估计101 估计202 估计303 形态线索 风险标记 原始筛查路径 标准情景分流 留置原因 专具问题 已建执行单元数 假设载具 假设包装载具克 执行单元 实测逐件外形 实测重心 现场允许夹持 实测离场 实测签收 真实安全放行",fields)
    check(count==stats["matched"]==1399 and stats["datedRows"]==3210,"study denominator")
    dump(t.out/"lineage.json",dict(status="PASS",rawSha256=frozen["data_hash"]["F11"],
         **stats,sourcePins=len(pinned),originalFields=["date","point","pieces","weight","volume","4 monetary fields"],
         clockRecords=count*3,measurementColumnsFilled=0,rawIdentifiersPublished=False,group=verdicts,
         scope="F11 dated waybill rows with a nonempty waybill; match by candidate destination only",
         riskFlags=Counter(flag for v in by_id.values() for flag in v["flags"]),
         ticketsWithRiskFlags=sum(bool(v["flags"]) for v in by_id.values()),
         routesRebuilt=count,units=sum(len(v["units"]) for v in by_id.values()),
         keysFrozen=True,prepared=pm["run_id"],release=False))
    print(stats,count,"routes",count*3,"clocks",flush=True)


if __name__=="__main__":
    config=read(HERE/"selection.json")
    files=[HERE/k for k in ("selection.json","extract.py","money.py","lineage.py")]
    files+=[HERE.parent/d/f for d,f in (("linyi_v21","cargo.py"),("linyi_v21","resources.py"),
           ("linyi_mech","supply.py"),("linyi_cargo_fit","contract.json"))]
    with Trial("lineage","lineage",dict(source="F11",prepared=config["prepared"],seeds=[101,202,303]),files) as task:
        run(task,config)
