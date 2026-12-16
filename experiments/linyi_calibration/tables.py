"""Controlled, one-way projections of the D2 evidence. No row maps or raw identifiers."""
import csv
from math import prod
import re
import sys
from .archive import Run,check,dump,read
from .evidence import DATA

def sheet(path,header,records):
    path.parent.mkdir(parents=True,exist_ok=True)
    cols=header.split()
    check(len(cols)==len(set(cols)),"column collision")
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(cols)
        n=0
        for row in records:
            check(len(row)==len(cols) and all(not isinstance(v,str) or
                  not v.lstrip().startswith(("=","-","+","@","\t","\r")) for v in row),
                  "projection width or unsafe formula")
            w.writerow(row)
            n+=1
    with path.open(encoding="utf-8-sig",newline="") as f:
        it=csv.reader(f)
        check(next(it)==cols and sum(1 for _ in it)==n and n>0,"csv round trip")
    return n

def order_rows(bills,variants):
    for j,b in enumerate(bills):
        q=variants["square"][j]
        i=variants["restricted"][j]
        check(q["id"]==b["id"]==i["id"] and re.fullmatch(r"C[0-9]{4}",b["id"]) and
              re.fullmatch(r"L[0-9]+-P[0-9]+",b["stop"]) and b["stop"].startswith(b["lane"]+"-"),
              "masked code")
        p=b["recipe"] or {}
        has=bool(b["units"])
        yield [b["id"],b["lane"],b["stop"],b["pieces"],b["weightG"],b["declaredMm3"],
               b["freightFen"],b["netFreightFen"],int(b["checkUnsent"]),b["kind"],b["risk"],
               b["reason"],"|".join(b["formSignals"]),int(b["requiresDeclaration"]),b["channel"],
               int(b["auto"]),int(b["solo"]),int(q["bulk"]),int(i["bulk"]),len(b["units"]),
               b["packed"][0] if has else None,b["packed"][1] if has else None,
               b["packed"][1]-b["weightG"] if has else None,p.get("maxTopG"),p.get("orientation"),
               "UNKNOWN","UNKNOWN","NO"]

def units(rows):
    for b in rows:
        if b["units"]:
            check(sum(u["pieces"] for u in b["units"])==b["pieces"] and
               sum(u["netG"] for u in b["units"])==b["weightG"] and
               sum(u["declaredMm3"] for u in b["units"])==b["declaredMm3"],"unit balance")
        for u in b["units"]:
            yield [b["id"],u["id"],u["carrier"],u["first"],u["last"],u["pieces"],*u["mm"],
                   u["liftMm"],u["declaredMm3"],prod(u["mm"]),u["netG"],u["tareG"],u["grossG"],
                   u["proof"],"UNKNOWN"]

def ledger_rows(bills,orders,model,events,ledger):
    arm,=[s for s in model["scenarios"] if s["id"]=="ID"]
    seen=set()
    for index,(x,o,(at,j),ev) in enumerate(zip(ledger,orders,model["stream"],events,strict=True)):
        b=bills[j%len(bills)]
        plan=arm["plans"][j]
        ready,call,end,tr,slot,*starts=ev
        starts_in={op["op"]:t for op,t in zip(plan["jobs"],starts,strict=True)}
        key=(o["base"],o["day"])
        check(x["i"]==index and o["arrival_s"]==at and o["day"]==at//86400 and
              (key in seen)==(j>=len(bills)) and b["id"]==o["base"] and
              b["weightG"]==x["weightG"] and b["pieces"]==x["qty"] and
              b["declaredMm3"]==x["mm3"] and b["netFreightFen"]==x["net"] and
              x["scan"]==starts_in["SCAN"]+8 and
              (ready,call,end,tr,slot)==tuple(x[k] for k in ("ready","call","exit","trip","slot")) and
              at<=starts[0]<=x["scan"]<=ready<=call<=x["originRelease"]<slot<end<=x["proxy"] and
              x["releaseVerified"] is False and tr<0 and x["externalAccepted"] is None and
              x["receiptVerified"] is None and x["creditedOnVerifiedEvidenceFen"]==0,
              "ticket linkage")
        actualVol,actualMass,tickets=plan["book"]
        check(tickets==1 and actualMass==x["assignedG"],"accounting weight")
        yield [index,o["id"],b["id"],b["lane"],b["stop"],o["day"]+1,
               "ANCHOR" if not o["day"] else "RESAMPLED",int(key in seen),b["kind"],x["route"],
               int(plan["bulk"]),x["qty"],x["weightG"],x["mm3"],actualMass,actualVol,at,
               starts[0],x["scan"],ready,call,x["originRelease"],slot,end,x["scan"]+172800,
               end-x["scan"],end-at,x["proxy"],x["late"],max(0,end-x["scan"]-172800),x["gross"],x["net"],x["transport"],
               x["transfer"],x["pack"],x["freightWait"],x["paidS"],x["directCost"],
               x["netContribution"],"UNKNOWN","UNKNOWN","UNKNOWN"]
        seen.add(key)

def summary_rows(cases):
    for key,a in cases.items():
        v=a["account"]
        q=v["totals"]
        f=v["finances"]
        s=v["times"]
        yield [key,a["days"],a["n"],a["own"],a["bought"],a["scan48"],a["arrival48"],
               a["last"],q["departedInHorizon"],q["proxyInHorizon"],q["net"],f["purchaseFen"],
               q["pack"],q["transfer"],q["freightWait"],f["hiredPositions"],f["shifts"],
               f["rosterFen"],f["netDirectFen"],f["netRosterFen"],f["netFullRosterFen"],
               s["preScan"]["p95"],s["scanToExit"]["p95"],s["scanToExit"]["max"],
               a["gates"]["verdict"]]

def rates(cases):
    for key,a in cases.items():
        for z in a["account"]["prices"]:
            yield [key,z["group"],z["position"],z["mechanism"],z["level"],*z["rate"],
                   z["totalFen"],z["directBalanceFen"],z["rosterBalanceFen"]]

def pressure(summ):
    for key,t in summ.items():
        n=0
        for d in t["daily"]:
            n+=d["inflow"]-d["exits"]
            check(n==d["unshipped"]==d["beforeUnload"]+d["inWarehouse"]+d["pendingOffsite"],"day balance")
            yield [key,*[d[k] for k in ("day","inflow","started","scanned","exits","beforeUnload",
                     "inWarehouse","pendingOffsite","unshipped","waitForIntakeSeconds")]]

def margins(res):
    for key,c in res.items():
        for count,t in c["bounds"].items():
            for area,val in t.items():
                yield [key,c["templates"],c["hits"],c["scansByLane"],count,area,val["maxFen"],
                       val["lanesNotRuledOut"],val["eventsNotRuledOut"]]

def run(screen,confirm,press,roll,native):
    with Run("tables","tables "+" ".join((screen,confirm,press,roll,native)),["tables.py","evidence.py"],
             scope="LY-CAL D2 + D3",privacy="TEMPLATE AND RECORD LEVEL ONLY IN CONTROL") as r:
        _,v,_=r.source(screen,"screen",["profiles.json","variants.json","model.json"])
        p,w,_=r.source(confirm,"confirmation",["summary.json","30_ID.json"])
        z,_,_=r.source(press,"pressure",["pressure.json"])
        g,_,_=r.source(roll,"rolling",["rolling.json"])
        b,d,m=r.source(native,"corrected",["engine.json"])
        e=read(b/"engine.json")
        check(e["inputs"]==screen and e["days"]==30,"native input")
        s=e["run"]+"/result.json"
        result=read(r.pin("ple_ledger",d/s,m["private_hashes"][s]))
        base,source,_=r.anchor(DATA,["orders.json","lineage.json"])
        bills=read(v/"profiles.json")
        variants=read(v/"variants.json")
        model=read(v/"model.json")
        orders=read(source/"orders.json")
        cases=read(p/"summary.json")["cases"]
        ledger=read(w/"30_ID.json")["ledger"]
        check(len(bills)==1399 and sum(b["checkUnsent"] for b in bills)==940 and
              len(set(b["id"] for b in bills))==1399 and len(cases)==12 and
              cases["30_ID"]["native"]==native and
              len(set(x["id"] for x in orders))==len(orders)==41334 and
              all(re.fullmatch(r"[A-Z0-9-]+",x["id"]) for x in orders),"source ids")
        r.note("Controlled row projection and CSV readback")
        private={
        "01_首日全票.csv":sheet(r.private/"01_首日全票.csv",
          "模板 线路 点位 件数 登记克 登记立方毫米 合计分 净运费分 旧940 类别 名称触发 原因 货形提示 待补申报 通道 自动量检 原底单票试装 方底候选 严格候选 装具数 整备立方毫米 整备克 新增克 假设承压克 方向 实测承压 实测固定 现场放行证明",
          order_rows(bills,variants)),
        "02_原底装具.csv":sheet(r.private/"02_原底装具.csv",
          "模板 装具 形式 首件 末件 件数 长毫米 宽毫米 高毫米 抬升毫米 登记立方毫米 外廓立方毫米 净克 皮重克 总克 依据 现场核验",units(bills)),
        "03_30天主账.csv":sheet(r.private/"03_30天主账.csv",
          "顺序号 事件号 模板 线路 点位 到货日 需求来源 同日后续副本 类别 通道 预备整车 件数 登记克 登记立方毫米 计价克 计价立方毫米 到场秒 卸货开始秒 扫描完成秒 准备完成秒 呼叫秒 仓内释放秒 外购班窗秒 模拟发车秒 期限秒 扫描到发车秒 到场到发车秒 终点代理秒 超时标记 超时秒 合计分 净运费分 外购分 移交分 包装分 货等分 直接人秒 直接费用分 直接贡献分 真实签收 实收 罚款",
          ledger_rows(bills,orders,model,result["ID"]["events"],ledger))}
        r.note("Twelve summaries, tariff cases, daily movements and static ceilings")
        public={
        "04_全部情景.csv":sheet(r.out/"04_全部情景.csv",
          "情景 天数 票数 整车票 外购票 扫描48内 到场48内 最后发车秒 截止前离场 截止前终点代理 净运费分 采购分 包装分 移交分 货等分 班岗 班次 排班分 直接贡献分 排班结余分 全岗结余分 到场至扫描P95秒 扫描至发车P95秒 扫描至发车最大秒 判定",summary_rows(cases)),
        "05_价格情景.csv":sheet(r.out/"05_价格情景.csv","情景 来源组 立场 计费依据 水平 单价分子 单价分母 采购分 直接贡献分 排班结余分",rates(cases)),
        "06_逐日库存.csv":sheet(r.out/"06_逐日库存.csv","情景 日 到场 开始卸货 扫描完成 发车 日末等卸 日末仓内 日末场外 日末待发 当日到货等卸总秒",
                 pressure(read(z/"pressure.json")["cases"])),
        "07_跨日上界.csv":sheet(r.out/"07_跨日上界.csv","资格集合 模板数 命中票数 同线时刻数 副本政策 面积口径 上界分 未排除线路 未排除时刻",
                 margins(read(g/"rolling.json")["cases"]))}
        check(list(public.values())==[12,2304,156,36] and private["03_30天主账.csv"]==41334,
              "table totals")
        dump(r.out/"tables.json",dict(public=public,controlled=private,
             lineage=read(base/"lineage.json")["source_sha256"],noRawKeys=True,optimization=False))
if __name__=="__main__":
    run(*sys.argv[1:])
