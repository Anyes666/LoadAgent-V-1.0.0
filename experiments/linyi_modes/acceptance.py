"""End-to-end checks on a physical extraction. No new data, vehicles, simulation or optimization."""
from collections import Counter
from decimal import Decimal
from pathlib import PurePosixPath
from zipfile import ZipFile
import csv
import json
import os
import shutil
import subprocess
import sys

from .archive import Run,parent,check,dump,read,digest,DOC,walk
from .delivery import PAGE
from .quality import files,links

def extract(archive,folder,expected):
    folder.mkdir()
    with ZipFile(archive) as z:
        check(len(z.infolist())==len(expected) and set(z.namelist())==set(expected),"archive names")
        for item in z.infolist():
            key=item.filename
            check(PurePosixPath(key).as_posix()==key and not set(PurePosixPath(key).parts)&{"..","."}
                  and "\\" not in key and ":" not in key and not item.is_dir(),"nonportable name")
            target=(folder/key).resolve()
            check(target.is_relative_to(folder.resolve()),"unsafe member")
            target.parent.mkdir(parents=True,exist_ok=True)
            with z.open(item) as a,target.open("xb") as b:
                shutil.copyfileobj(a,b,1024**2)
            check(digest(target)==expected[key],"unpacked hash")
    return len(expected)

def templates(base):
    data=base/"data"
    profiles={p["id"]:p for p in read(data/"profiles.json")}
    stream=read(data/"orders.json")
    check(len(profiles)==1399 and len(stream)==len({v["id"] for v in stream})==41334,"profile counts")
    check(Counter(v["base"] for v in stream if v["day"]==0)==Counter(profiles.keys()),"first-day template identity")
    road=read(data/"road_posthoc.json")
    check((len(road),len({v["lane"] for v in profiles.values()}))==(24,12),"network")
    number=0
    inherited=0
    fields={"lane":"lane","point":"stop","channel":"channel","risk":"risk","kind":"kind","qty":"pieces",
        "grams":"weightG","cube":"declaredMm3","netInput":"netFreightFen","grossInput":"freightFen"}
    for days in (1,7,14,30):
        path=data/"upstream/D2"
        arms=read(path/str(days)/"result.json")
        for arm,modes in (("EXT",["R","D","A","M2","C4E"]),("ID",["M1","M3","C4I"])):
            old=read(path/f"{days}_{arm}.json")["ledger"]
            events=arms[arm]["events"]
            for mode in modes:
                rec=read(data/"orders"/f"{days}_{mode}.json")
                check(len(rec)==sum(x["day"]<days for x in stream),"prefix coverage")
                for i,(v,o,ref,ev) in enumerate(zip(rec,stream[:len(rec)],old,events,strict=True)):
                    p=profiles[o["base"]]
                    check(v["i"]==i and v["arrival"]==o["arrival_s"] and v["base"]==o["base"] and
                          v["order"]==o["id"] and v["day"]==o["day"] and all(v[k]==p[t] for k,t in fields.items()),"lineage")
                    check(v["scan"]==ref["scan"] and v["limit"]==v["scan"]+172800 and v["unload"]==ev[5]
                          and v["receipt"] is None and v["finalSafety"] is None,"scan and missingness")
                    if v["status"]==1:
                        check(v["exit"]-v["scan"]<=172800 and v["etaProxy"]==v["exit"]+road[v["point"]]["seconds"],"road")
                    number+=1
                    if mode in ("C4E","C4I"):
                        check(v["handover"]==ref["originRelease"] and v["exit"]==ref["exit"]
                              and v["cutoff"]==ref["slot"] and v["cutoff"]==(1+v["handover"]//14400)*14400,"appointment")
                        inherited+=1
    return dict(templates=len(profiles),series=len(stream),caseRows=number,appointments=inherited)

def csvrows(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        for row in csv.DictReader(f):
            check(None not in row and None not in row.values(),"column count")
            yield row

def cents(x):
    v=Decimal(x)*100
    check(v==int(v),"money precision")
    return int(v)

def csv_check(base):
    table=base/"tables"
    targets=read(base/"evidence/table_counts.json")
    targets.update({"11-额度范围":96,"12-逐车补足":48})
    counts={p.stem:sum(1 for _ in csvrows(p)) for p in table.glob("*.csv")}
    check(counts==targets,"table coverage")
    data=base/"data"
    ts=read(data/"orders/30_C4E.json")
    bv=read(data/"buses/30_C4E.json")
    flagged=read(data/"quota/30_C4E.json")["blocked"]
    reason={v["bus"]:{"day":"超当日额度","cut":"超单窗额度"}[v["reason"]] for v in flagged}
    miss={i for k in reason for i in bv[k]["ids"]}
    for v,t in zip(csvrows(table/"08-30天四小时逐票.csv"),ts,strict=True):
        check((int(v["零基行"]),v["仿真票"],v["模板"],int(v["到货日"])-1,v["线"],v["点"],v["渠道"],v["风险"])==
            tuple(t[k] for k in ("i","order","base","day","lane","point","channel","risk")),"CSV ticket")
        cols="件数 登记重g 登记方mm3 到场秒 卸货开始秒 入库扫描秒 备好秒 移交开始秒 移交完成秒 截单秒 开始装车秒 装完秒 离场秒 截止秒 代理到站秒 班序".split()
        keys="qty grams cube arrival unload scan ready call handover cutoff loadStart loadEnd exit limit etaProxy bus".split()
        check([int(v[q]) for q in cols]==[t[k] for k in keys] and
              [int(v["订位方mm3"]),int(v["订位重g"])]==t["book"][:2],"CSV weight and times")
        check([cents(v[q]) for q in "净运费元 合计运费元 移交元 等卸元 等移交元 等发车元 按量采购元".split()]==
              [t[k] for k in "net gross transfer preWait readyWait postWait price".split()],"CSV ticket bill")
        check(v["采购权"]==("需要通用权利" if t["i"] in miss else "固定额度内") and
              v["实车放行"]==v["实际签收"]==v["实收"]=="未核","CSV coverage")
    for v,b in zip(csvrows(table/"09-30天四小时逐班.csv"),bv,strict=True):
        check([int(v[k]) for k in "班序 截单秒 发车秒 池序 订位重g 订位方mm3 票数 装车秒 重限g 方限mm3 票限 工时限秒".split()]==
            [b["bus"],b["cut"],b["departure"],b["pool"],*b["load"][:4],*b["cap"][:4]] and v["池名"]==b["poolKey"],"CSV manifest")
        check([cents(v[k]) for k in "净运费元 按量采购元 两端人工和查验元 车等元 补差前新增贡献元 补差元".split()]==
             [b[k] for k in "net purchase labor vehicleWait inc topup".split()] and
              cents(v["至少需要原有贡献元"])==max(0,300000-max(0,b["inc"])) and
              v["额度状态"]==reason.get(b["bus"],"固定额度内") and v["真实合同"]==v["登记毛利"]=="未核","CSV bus bill")
    for v in csvrows(table/"10-固定额度缺口票.csv"):
        i=int(v["票行"])
        t=ts[i]
        miss.remove(i)
        check(v["仿真票号"]==t["order"] and int(v["班序"])==t["bus"] and v["交接点"]==t["point"] and
              v["风险"]==t["risk"] and int(v["原离场秒"])==t["exit"] and cents(v["净运费元"])==t["net"] and
              reason[t["bus"]]==v["缺口类型"],"CSV shortage")
    check(not miss,"missing rejected tickets")
    return counts

def run(tag):
    with Run("acceptance","acceptance "+tag,files(),package=tag,scope="unpacked local copy") as r:
        receipt=read(r.get(tag,"package.json","package"))
        root=parent(tag,mode="package",verify=True)[1]
        index=r.get(tag,"交付/sha256.json")
        archive=r.get(tag,receipt["zip"])
        check(digest(archive)==receipt["sha256"] and digest(index)==receipt["index"],"external signature")
        inside=read(index)|{"sha256.json":digest(index)}
        out=r.private/"解压复验"
        size=extract(archive,out,inside)
        check(size==receipt["files"] and digest(out/PAGE)==receipt["offline"]==read(out/"evidence/browser.json")["fileHash"],
              "offline payload")
        check(all(digest(out/f.relative_to(DOC))==digest(f) for f in DOC.rglob("*") if f.is_file()),"public copies")
        linked=links(out)
        r.note(f"Verified {size} extracted files. Checking independent joins and CSV")
        rows=templates(out)
        counts=csv_check(out)
        r.note("All joins matched. Running documented commands from the extraction")
        logs={}
        for program,opts,title in (("verify_delivery.py",["--files"],"files"),
                                   ("verify_contract.py",[],"contracts"),("verify_delivery.py",[],"full")):
            log=r.private/(title+".log")
            with log.open("xb") as f:
                subprocess.run([sys.executable,"-B",program,*opts],cwd=out,stdout=f,stderr=subprocess.STDOUT,
                               timeout=360,check=True,env=dict(os.environ,PYTHONUTF8="1"))
            logs[title]=log.read_text(encoding="utf-8").strip().splitlines()
        check(json.loads(logs["full"][-1])==receipt["checked"] and walk(out)==inside,"standalone computation or extraction drift")
        check(walk(root/"交付")==inside and rows["caseRows"]==receipt["checked"]["tickets"],"published files")
        dump(r.out/"acceptance.json",dict(technical="PASS",business="NO_GO",package=tag,sha256=digest(archive),
            files=size,links=linked,joins=rows,tables=counts,checks=logs,sourceHTML=digest(out/PAGE),
            optimization=False,production=False,holdout=False))
        r.note("Physical extraction and reconciliation complete")

if __name__=="__main__":
    run(sys.argv[1])
