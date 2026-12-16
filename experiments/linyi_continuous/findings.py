"""Finite-window pressure tests and comparisons on already completed PLE output."""
from collections import Counter
from fractions import Fraction
from math import ceil,prod
import csv
import sys
from .archive import DESIGN, Run, ROOT, UI, OUT, RECEIPT, parent, read, check, dump, digest, HERE
from . import scale

DAY=86400


def csv_out(path, headers, rows):
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def demand_load(data, templates, path, days):
    used=Counter()
    volume=Counter()
    bills=[]
    for o in path:
        if o["day"]>=days:
            break
        b=templates[o["base"]]
        for block in b["steps"]:
            for step in block:
                for k in step["resources"]:
                    used[k]+=step["seconds"]
        if b["send"]:
            bills.append(b)
            for k in ("weightG","mass","declaredMm3","cube","area","netFreightFen","freightFen"):
                volume[k]+=b[k]
            volume["padded"]+=sum((u["mm"][0]+50)*(u["mm"][1]+50) for u in b["units"])
    # Independent lower bounds before queue / time / point restrictions.
    bounds={}
    for field in ("weightG","mass","declaredMm3","cube","area","padded"):
        quotes=[]
        for v in data["fleet"]:
            x=v["mm"][0]-300
            y=v["door_mm"][0]-100
            fee=v["slot_cost_fen"] if v["source"]=="SLOT" else v["cost_fen"]
            cap=(v["payload_g"] if field in ("weightG","mass") else
                 v["limit_mm3"] if field in ("declaredMm3","cube") else x*y if field=="area" else (x+50)*(y+50))
            quotes.append(Fraction(fee,cap))
        bounds[field]=ceil(volume[field]*min(quotes))
    direct={k:total/(days*DAY*data["pools"][k]) for k,total in used.items()}
    return dict(days=days,sent=len(bills),amounts=volume,bounds_fen=bounds,direct=direct,
                source_orders_over_tare=sum(2*b["weightG"]<b["mass"] for b in bills))


def compare(r, public, first, windows):
    current=read(public/"summary.json")["cases"]
    old=read(first/"summary.json")["cases"]
    diffs=[]
    for orig,replayed in zip(read(first/"summary.json")["experiments"],windows,strict=True):
        runs=[]
        for a in (orig,replayed):
            e=read(OUT/a/"engine.json")
            pub,priv,m=parent(a,"native")
            runs.append(read(priv/e["run"]/"result.json"))
        for arm in runs[0]:
            key=str(e["days"])+"_"+arm
            a,b=[z[arm] for z in runs]
            off=lambda t:{k:v for k,v in t.items() if k!="why"}
            if arm=="B3":
                check(b["tickets"]==runs[1]["B2"]["tickets"] and
                      [off(t) for t in b["trips"]]==[off(t) for t in runs[1]["B2"]["trips"]],
                      "different B2 and B3 actions")
            delta=sum(u!=w for u,w in zip(a["tickets"],b["tickets"],strict=True))
            net=lambda s:s[key]["sums"]["contribution_fen"]
            diffs.append([key,delta,len(a["trips"]),len(b["trips"]),a["punctual"],b["punctual"],a["last"],b["last"],
                          net(old),net(current),read(public/(key+".json"))["capacity"]["peaks"]["stock"]["TOTE"]])
        del runs
    csv_out(r.out/"计量校正.csv",["组","状态或时钟有差异票","旧趟","新趟","旧准时票","新准时票","旧清场秒","新清场秒",
              "旧贡献分","新贡献分","新每8小时领箱峰值"],diffs)
    book=[]
    for x in current.values():
        s=x["sums"]
        c=x["cut"]
        t=x["tripStats"]
        e=s["penalty_sensitivity"]
        book.append([x["days"],x["arm"],x["total"],c["outside"],c["inside"],c["scanned"],c["departed"],c["handed"],
                     x["sent"],x["handed"],x["punctual"],x["arrival48"],x["trips"],t["operated"],t["target"],
                     t["targetDeclared"],t["slot"],t["positiveSlots"],t["joint"],x["last"],
                     *[round(t[k],8) for k in ("floorFill","cubeFill","weightFill")],
                     s["net_freight_proxy_fen"],s["declared_total_proxy_fen"],s["listed_cost_fen"],
                     s["contribution_fen"],s["declared_contribution_fen"],e["p_coefficient"],e["u_coefficient"],
                     *s["costs_fen"].values()])
    csv_out(r.out/"基准结果.csv",["需求天数","规则","到货","停收场外","停收在仓","停收已扫","停收发运","停收移交",
        "最终发运","最终移交","扫描后48h内","到场后48h内","车次","整车","整车达标净","整车达标合计","购位","买方正余额",
        "整车同时满足准时毛利和贡献","终时秒","地板比","外廓体积比","含具载荷比","净运费分","合计运费分","列支分",
        "贡献净分","贡献合计分","迟发票","移交时已超时票",*[k+"_fen" for k in s["costs_fen"]]],book)
    rows=[]
    for key,x in current.items():
        w=x["times"]
        for timer,val in w.items():
            rows.append([key,timer,val["n"],val.get("median"),val.get("p95"),val.get("max"),val.get("total")])
    csv_out(r.out/"时钟明细.csv",["组","指标","样本数","中位","P95","最大","合计"],rows)
    return dict(scenarioRows=sum(x["total"] for x in current.values()),trips=sum(x["trips"] for x in current.values()),
                operated=sum(x["tripStats"]["operated"] for x in current.values()),
                slots=sum(x["tripStats"]["slot"] for x in current.values()),
                B2_B3_identical_except_reason=True,
                failureAll=all(x["disposition"]=="BUSINESS_REJECTED" for x in current.values()),
                grossTargets=sum(x["tripStats"]["target"]+x["tripStats"]["targetDeclared"] for x in current.values()))

def evaluate(package,original):
    evidence=[*HERE.glob("*.py"),*HERE.glob("*.txt"),*HERE.glob("*.mjs"),*UI.glob("*.*"),
              *ROOT.glob("tests/test_linyi_continuous_*.py")]
    with Run("findings",f"findings {package} {original}",evidence,package=package,old=original) as r:
        package_public,v,_=r.source(package,"package",["receipt.json"])
        summary=read(package_public/"receipt.json")
        r.note("Verify corrected and superseded evidence without modifying either")
        first=parent(original,"review",True)[0]
        verify,private,_=parent(summary["review"],"review",True)
        inputs,secret,_=parent(summary["inputs"],"inputs",True)
        tests=r.pin("tests",RECEIPT/"check/regression01.txt")
        types=r.pin("typescript",RECEIPT/"check/types01.txt")
        check("728 passed" in tests.read_text() and types.read_text().strip()=="TypeScript-PASS","suite")
        history={}
        for root in sorted(OUT.glob("RUN_*")):
            if root.name==r.out.name:
                continue
            m=read(r.pin(root.name+"/metadata",root/"manifest.json"))
            if m["status"]=="SUCCESS":
                parent(root.name,verify=True)
            else:
                check(m["exit_code"]!=0 and m["status"]=="FAILED","failure record")
            history[root.name]=dict(status=m["status"],seconds=m["elapsedSeconds"],command=m["command"],
                                    sha256=digest(root/"manifest.json"))
        r.note("Recompute direct service pressure and independent price floors")
        data=read(secret/"model.json")
        t={b["id"]:b for b in read(secret/"templates.json")}
        path=read(secret/"orders.json")
        support={}
        for days in [1,*DESIGN["days"]]:
            info=demand_load(data,t,path,days)
            if days>1:
                bound=read(verify/f"pressure_{days}.json")
                check(info["bounds_fen"]["padded"]==bound["minimumPriceFen"] and
                      info["amounts"]["padded"]==bound["padded_mm2"] and info["sent"]==bound["direct"],
                      "independent floor proof")
            support[days]=info
        dump(r.out/"quantities.json",support)
        r.note("Validate paired decisions and preserve superseded outcomes")
        result=compare(r,verify,first,summary["native"])
        check(result["failureAll"] and not result["grossTargets"],"unexpected acceptance status")
        dump(r.out/"diagnosis.json",result)
        dump(r.out/"archive.json",history)
        print(result,flush=True)


if __name__=="__main__":
    evaluate(*sys.argv[1:])
