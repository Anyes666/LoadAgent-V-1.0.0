"""Rebuild small, shareable evidence tables from frozen results without replaying dispatch."""
import argparse
import re
from collections import Counter
from pathlib import Path
from .batch import ROOT, HERE, CONTROL, BASE, VERSION, parent, check, digest, dump, read
from .extract import csv_table
from . import figures

TARGET="临沂零担整仓仿真与设备交接验收"
REPORT=ROOT/"docs/research/临沂整仓仿真_LY-WH-1.0"
ACCEPT=ROOT/"acceptance/临沂整仓仿真_20261215_080500"
SELECTION=HERE/"release_inputs.json"
REFERENCE=ACCEPT/"验收包"
COPIES={
    "gauge":("comparison.json",),"cap":("summary.json",),"relay":("summary.json",),"proof":("summary.json",),
    "prepared":("summary.json",),"dock":("summary.json",),"whole":("engine.json","native.json"),
    "verified":("verification.json","summary.json","resources.json"),
    "teaching":("app/teaching-checks.json",),"exposure":("access.json","exposure.json"),
    "browser":("browser.json","motion.json"),"offline":("build.json",),"lineage":("lineage.json",),
    "bounds":("bounds.json",),"plates":("plates.json",),
}


def copy_checked(source,dst,expected=None):
    data=source.read_bytes()
    check(expected is None or digest(source)==expected,"wrong input "+source.name)
    dst.parent.mkdir(exist_ok=True,parents=True)
    with dst.open("xb") as f:
        f.write(data)
    check(digest(source)==digest(dst),"copy changed")
    return dst


def attest(path):
    m=read(path)
    name=m["run_id"]
    check(path.parent.name==name and m["algorithm_version"]==VERSION and m["production"] is False
          and m["optimization"] is False,"batch scope")
    private=ROOT.parent/m["private_output"]
    check(private.resolve()==(CONTROL/name).resolve(),"invalid private root")
    for root,hashes in ((path.parent,m["outputs"]),(private,m["private_hashes"])):
        for rel,h in hashes.items():
            entry=(root/rel).resolve()
            check(entry.is_relative_to(root.resolve()) and digest(entry)==h,"archive changed "+name)
    check(all(m["outputs"]["source/"+k]==h for k,h in m["source_hashes"].items()),"snapshot incomplete")
    # The PLE teaching runner hashes the actual embedded scene; its launcher config is separately archived.
    key="source/experiments/linyi_automation/scene.json" if m["mode"]=="audit" else "config.json"
    check(m["config_hash"]==m["outputs"][key] and (m["status"]=="SUCCESS")==(
          m["exit_code"]==0),"incomplete seal")
    return [name,m["mode"],m["status"],m["exit_code"],m["stage"],len(m["source_hashes"]),len(m["data_hash"]),
            len(m["outputs"]),len(m["private_hashes"]),digest(path)]


def inventory(refs,other=()):
    # Only the current study's original batches, intermediate attempts and named follow-up proofs.
    paths=sorted(p for p in BASE.glob("RUN_20261215_*/manifest.json") if
                 p.parent.name <= max(refs.values()) or p.parent.name in other)
    rows=[attest(p) for p in paths]
    names={r[0] for r in rows}
    check(set(refs.values())|set(other)<=names,"missing batch")
    passed={r[0] for r in rows if r[2]=="SUCCESS"}
    check((set(refs.values())-{refs["failed"]}|set(other))<=passed,"missing successful parent")
    return rows


def trend(baseline):
    # Discrete snapshots without ticket-level releases. A lock is half-open [start,end).
    locks=baseline["locks"]
    jobs=baseline["ops"]
    orders=baseline["orders"]
    for h in range(0,baseline["last"]//3600+1,2):
        t=h*3600
        count=lambda field:sum(a[field] is not None and a[field]<=t for a in orders)
        reserved=sum(unit.startswith("STAGE.") and l<=t<r for _,unit,l,r in locks)
        review=sum(a[1]=="REVIEW" and a[2]<=t<a[3] for a in jobs)
        arrived,held,left=count("scan"),count("hold"),count("exit")
        queued=arrived-held-left
        yield {"小时":h,"估计入仓":arrived,"已留置":held,"未离场且未留置":queued,
               "已离场":left,"复核排队票":review,"已占暂存位":reserved}


def tables(folder,raw,detail):
    out=folder/"tables"
    stats=raw["verified_summary"]["scenarios"]
    base=stats["BASE"]
    report=raw["exposure_exposure"]["scenarios"]["BASE"]
    deadline=raw["bounds_bounds"]["scenarios"]
    lineage=raw["lineage_lineage"]
    check(lineage["matched"]==base["orders"]==1399,"scope of report")
    cards=raw["verified_resources"]
    def table(name,headers,rows):
        return csv_table(out/(name+".csv"),headers,rows)
    table("scenarios","情景 票数 离场 留置 按时离场 迟发离场 已离场中迟发比例 全体按时占比 车次 单票车次 第72小时离场 第72小时超时暴露 在仓中位秒 在仓P95秒 岗位活动秒 平均外廓容积率 平均载重率 平均占长率 非负车费下仍可能达标车次",
          ([k,v["orders"],v["shipping"]["n"],v["held"]["n"],v["timely"],v["late"],v["lateEligibleShare"],
           v["timelyAllShare"],v["trips"],v["singleBillTrips"],v["cuts"][2]["exited"],v["cuts"][2]["lateExposure"],
           v["ticketMetrics"]["dwellS"]["p50"],v["ticketMetrics"]["dwellS"]["p95"],v["humanS"],
           *[v["truckMetrics"][w]["mean"] for w in ("volumeRate","payloadRate","lengthRate")],
           v["positiveGateBound"]] for k,v in stats.items()))
    table("horizons","情景 自零时秒 估计入仓 留置 在途作业与待作业 已离场 按时离场 迟发离场 超时未闭合 含留置的超时暴露票 累计超时暴露秒",
          ([k,c["at"],c["registered"],c["held"],c["queued"],c["exited"],c["timely"],c["late"],c["lateOpen"],
            c["lateExposure"],c["exposureS"]] for k,v in stats.items() for c in v["cuts"]))
    table("fleet","情景 车次 至少一票迟发的车次 前缀缺车下界 关单即赶不上票 等后续供给后赶不上票 叫车后出现额外等待而迟发票 按时票 必经服务最少秒 必经服务最多秒",
          ([k,v["fixedTrips"],v["vehiclesWithLate"],v["minLateTrucks"],
            *[v["ordersByPhase"].get(f,0) for f in ("atWave","laterOffer","afterCall","timely")],
            *v["minimumTailRangeS"]] for k,v in deadline.items()))
    table("profiles","形态 版本 票数 具备构造条件 任一车型必要条件通过 研究车必要条件通过",
         ([kind,s,r["tickets"],r["built"],r["pass_any"],r["pass_96"]] for kind,q in
           raw["prepared_summary"]["fixture_profiles"].items() for s,r in q.items()))
    table("footprint","载具 票 单元数 件 车次 迟发 票重克 载具包装克 申报立方毫米 外廓立方毫米 皮重大于票货重单元",
        ([k,*[v[f] for f in ("tickets","units","pieces","trips","late","netG","tareG","declaredMm3","outerMm3",
                               "tareOverCargo")]] for k,v in report["consumption"]["byKind"].items()))
    table("duration","情景 离场票 时段 累计票秒 非零票 占离场总票秒比例",
        ([s,r["orders"],k,v["seconds"],v["positive"],v["seconds"]/r["durationS"]]
        for s,m in raw["exposure_exposure"]["scenarios"].items() for r in [m["times"]["allDepartures"]]
        for k,v in r["parts"].items()))
    table("assets","情景 资源 容量 次数 活动秒 占用秒 前72小时活动秒 前72小时占用秒 前72小时供给秒 前72小时占用率",
         ([s,k,*[v[f] for f in ("capacity","operations","activeS","occupiedS","activeCutS","occupiedCutS",
              "capacityS","occupiedShareCut")]] for s,m in cards.items() for k,v in m["byRole"].items()))
    series=list(trend(detail["BASE"]))
    table("timeline"," ".join(series[0]),(list(v.values()) for v in series))
    for h in (24,48,72):
        sample=series[h//2]
        r=base["cuts"][h//24-1]
        check([sample[k] for k in ("已离场","已留置","未离场且未留置")]==[r[k] for k in
                 ("exited","held","queued")],"chart versus ledger cut")
    figures.make(folder/"figures",stats,report,deadline["BASE"],series)


def build(folder):
    refs=read(SELECTION)
    sources=inventory(refs)
    print("sealed",len(sources),Counter(r[2] for r in sources),flush=True)
    folder=folder.resolve()
    check(folder.is_relative_to(ACCEPT.resolve()),"require a fresh local acceptance directory")
    folder.mkdir(parents=True,exist_ok=False)
    for name in ("raw","logs","tables","inputs","figures","report"):
        (folder/name).mkdir()
    csv_table(folder/"tables/batches.csv","批次 阶段 状态 退出码 最后节点 源文件数 登记输入数 工作区文件数 受控文件数 批次清单SHA256",sources)
    for f in ("release_inputs.json","selection.json","parents.json","carriers.json","scenario.json","contract.md"):
        copy_checked(HERE/f,folder/"inputs"/f)
    summaries={}
    for tag,files in COPIES.items():
        src,_,m=parent(refs[tag])
        for f in files:
            name=tag+"_"+Path(f).stem
            path=copy_checked(src/f,folder/"raw"/(name+".json"),m["outputs"][f])
            check(not re.search(r"\bC\d{4}\b",path.read_text(encoding="utf8")),"private alias in summary")
            summaries[name]=read(path)
    pub,priv,m=parent(refs["whole"])
    check(summaries["browser_browser"]["native"]["result"]==summaries["whole_engine"]["result_sha256"]==
          m["private_hashes"][m["native"]+"/result.json"],"model hash mismatch")
    tables(folder,summaries,read(priv/m["native"]/"result.json"))
    plates,_,pm=parent(refs["plates"])
    for n,v in summaries["plates_plates"]["frames"].items():
        src=plates/"figures"/(n+".png")
        copy_checked(src,folder/"figures"/src.name,v["sha256"])
    checks=ACCEPT/"check/teaching_browser01"
    check(read(checks/"浏览器核验.json")["file_sha256"]==parent(refs["teaching"])[2]["outputs"]["app/设备交接三维联调.html"],
          "synthetic gallery")
    for fn in ("08_吸盘码托.png","12_贴标特写.png","15_龙门接货.png","34_全仓.png"):
        copy_checked(checks/"截图"/fn,folder/"figures"/fn)
    copy_checked(checks/"浏览器核验.json",folder/"logs/teaching_browser.json")
    dump(folder/"logs/readback.json",dict(sourceManifests=len(sources),failedKept=sum(r[2]=="FAILED" for r in sources),
         publicFilesChecked=sum(r[7] for r in sources),controlledFilesChecked=sum(r[8] for r in sources),
         checkedSha256=True,network=False,physicalValidation=False))
    print("summary receipt and figures read back",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    build(p.parse_args().folder)
