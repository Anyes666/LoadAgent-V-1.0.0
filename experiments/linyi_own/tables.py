"""Exact denominator and fixed-cohort extracts. Identifiers stay in controlled storage."""
import csv
from .archive import HERE, Run, check, read, dump, digest, OUT
from .cohort import AUDITS,ARMS,SEALED,cohorts
from .register import DESIGN
from .web import DEPS,proof,TAGS,NAME

CASES={x["id"]:x["name"] for x in DESIGN["scenarios"]}
LOCK=read(HERE/"checked.json")
RUNS=LOCK["runs"]
EXTRACTS=DEPS+["controls.py","verify_cash.py","tables.py","checked.json"]
FEES=dict(price="委托采购",topup="委托补差",transfer="交接",packing="包装",preWait="入场等待",readyWait="备妥等待",
    postWait="移交或叫车后等待",salary="整班工资",fee="整车费",residual="原批隐含扣项",baseWait="基础货等待",
    vehicleWait="始发车等",unloadLabor="到站人工",stopWait="到站停时")
STRESS=dict(fee0="包价基线",fee100="车费上浮1%",fee500="车费上浮5%",fee1000="车费上浮10%",
    sales100="原批少结1%",sales500="原批少结5%",sales1000="原批少结10%",hiredPrice="外调价",
    priorUnloading="原货卸货另付",**{f"prior{h}h":f"原货多付等待{h}小时" for h in (1,2,4,8,28)})


def trusted(r):
    for k,h in LOCK["hashes"].items():
        check(digest(OUT/k/"manifest.json")==h,"validation drift")
    ui=read(r.get(RUNS["browser"],"browser.json","browser"))
    site=r.get(RUNS["site"],"交付/"+NAME,"site")
    checks=read(r.get(RUNS["controls"],"controls.json","controls"))
    check(digest(site)==ui["file"] and ui["errors"]==0 and checks["residual"]==0,"release check")
    return ui,checks


def yuan(x):
    if x is None:
        return ""
    check(type(x) is int,"amount scale")
    return f"{x/100:.2f}"


def output(folder,name,header,rows):
    path=folder/(name+".csv")
    path.parent.mkdir(parents=True,exist_ok=True)
    count=0
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(header)
        for row in rows:
            check(len(row)==len(header),"table width "+name)
            w.writerow(row)
            count+=1
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        check(sum(1 for _ in csv.reader(f))==count+1,"table count")
    return count


def run():
    with Run("tables","tables",EXTRACTS,windows=DESIGN["days"]) as r:
        compare,terms,levels=proof(r)
        trusted(r)
        sums,costs,pairs,allocation,control,exposure,service=[],[],[],[],[],[],[]
        fixed,opportunities,limits,issue,shift,roster=[],[],[],[],[],[]
        s=cohorts(r)
        for d,cases in s.items():
            tag=AUDITS[d]
            r.note(f"{d} d business tables")
            for k,a in cases.items():
                f=a["finance"]
                sup=a["supply"]
                sums.append([d,k,CASES[k],a["n"],a["prepared"],a["own"],a["back"],a["external"],a["trips"],
                    a["mixed"],a["baseTickets"],a["passes"] if a["trips"] else "",yuan(a["minB"]),a["late"],
                    sup["used"],sup["classShort"],yuan(f["revenue"]),yuan(f["cost"]),yuan(f["profit"])])
                costs.append([d,k,yuan(f["local"]["net"]),yuan(f["base"]["baseNet"]),*[yuan(f["costs"][z]) for z in FEES],
                    yuan(f["profit"]),yuan(f["directOnly"]),yuan(f["grossUpper"]),f["shifts"]])
                service_info=terms["windows"][str(d)]["cases"][k]["service"]
                service.append([d,k,a["n"],a["onTime"],a["arrivalLate"],service_info["unsettled"]["n"],
                    service_info["inTransit"]["n"],*[service_info["pointProxyWithinH"][str(h)] for h in (48,72,96,120)],
                    a["timing"]["scanExit"]["p95"],a["timing"]["scanExit"]["max"],sup["used"],sup["fixedShort"],
                    sup["fixedTickets"],sup["classShort"],sup["classTickets"],sup["needsPrior"],yuan(f["priorRequired"]),
                    yuan(f["ifZeroPrior"]),yuan(service_info["ifNewTruck"])])
                res=read(r.get(tag,f"usage/{k}.json"))
                for resource,y in res["roles"].items():
                    roster.append([d,k,resource,y["limit"],y["peak"],y["seconds"],res["peakTokens"]])
                if not a["trips"]:
                    continue
                trips=read(r.get(tag,f"own/{k}.json"))
                shocks=read(r.get(TAGS["terms"],f"exposure/{d}_{k}.json"))
                for j,(v,p) in enumerate(zip(trips,shocks,strict=True)):
                    g=p["geometry"]
                    idx=[d,k,j+1,v["day"]+1,v["ref"],v["stop"]]
                    control.append([*idx,len(v["ids"]),v["baseTickets"],v["mass"],v["cube"],v["call"],v["arrival"],
                        v["dock"],v["load"],v["exit"],v["eta"],v["complete"],v["free"],
                        *[yuan(v[m]) for m in ("baseNet","fee","A","residual","B","extra","ownB")],
                        yuan(p["remaining"]),g["usableTail"],g["addOnSpan"],g["headroomMm"],g["minFillBps"],
                        "未验证"])
                    for term,z in p["risk"].items():
                        exposure.append([*idx,STRESS[term],yuan(z["additional"]),yuan(z["ownB"]),int(z["passDual"])])
            for k,b in compare[str(d)]["pairs"].items():
                parts=b["components"]
                opt=b["fixed"]
                pairs.append([d,k,b["prior"],yuan(b["gain"]),*[yuan(parts[x]) for x in
                     ("ownShipment","trip","otherOrders","topup","salary")],
                     yuan(opt["noRebatch"]) if opt else "",yuan(opt["nonRefundable"]) if opt else "",
                     yuan(b["directLaborGain"]),int(b["conditional"]),"未核定"])
                allocation.append([d,k,b["prior"],*[yuan(b["items"][m]) for m in FEES],yuan(b["gain"])])
        anchors=read(r.sealed("data/anchors.json"))
        offers=read(r.get(SEALED["inputs"],"quotes.json"))
        for a in anchors:
            b=next(v for v in offers if v["ref"]==a["ref"])
            q=b["quote"]
            opportunities.append([a["ref"],a["stop"] or "未匹配",a["mm"],"是" if a["contract"] else "未确认",
                a["tickets"],a["pieces"],a["grams"],a["mm3"],yuan(a["net"]),yuan(a["fee"]),yuan(a["margin"]),
                "|".join(a["issues"]),yuan(q["residual"]),yuan(q["A"]),yuan(q["B"]),yuan(q["netB"]),
                "|".join(b["sections"]["basic"]["reasons"]) or "候选","未证实"])
        for k,raw in levels["capacity"].items():
            for size,v in raw["byVehicle"].items():
                limits.append([k,size,yuan(v["feeFen"]),yuan(v["thresholdFen"]),*[yuan(v["maxFen"][m]) for m in
                       ("net","unlimited","floor")],*[v["passingWindowCount"][m] for m in ("net","unlimited","floor")]])
            for z in read(r.private_file(AUDITS[30],f"necessary/{k}.json","audit"))["adjacentExceptions"]:
                issue.append([k,z["stop"],z["day0"]+1,z["day1"]+1,z["tickets"],z["pieces"],z["units"],
                    yuan(z["positiveNetFreightFen"]),z["weightG"],z["packedG"],z["packedMm3"],z["singleLaneMm"],
                    z["earliestExitS"],z["latestExitS"],int(z["commonWindow"]),yuan(z["fixedLaneFen"])])
        focus=read(r.get(TAGS["bridge"],"matches/30_WROOM.json"))
        for a,v in zip(focus["focus"],focus["visits"],strict=True):
            fixed.append([a["i"]+1,a["base"],a["point"],a["day"]+1,a["qty"],a["g"],yuan(a["net"]),
                a["arrival"],a["scan"],a["ready"],a["call"],a["loadStart"],a["loadEnd"],a["exit"],
                a["waitS"],a["shiftS"],*[yuan(v[k]) for k in ("onTicket","truckDelta","fixedRoster","direct")]])
        for d,v in focus["byArrivalDay"].items():
            shift.append([int(d)+1,v["count"],yuan(v["net"]),yuan(v.get("focus",0)),yuan(v.get("others",0)),yuan(v["signed"])])
        totals={}
        def emit(title,header,rows):
            totals[title]=output(r.private/"tables",title,header.split(),rows)
        emit("01_情景总账_元","天数 代码 情景 本仓总票 备货票 本仓随车票 回退票 本仓委托票 受控车 加装车 基础票 达标车 最低审查结余 本仓迟发票 委托班数 调剂后缺班 总收入 总成本 企业结余",sums)
        emit("02_成本逐项_元","天数 代码 本仓收入 原批收入 "+" ".join(FEES.values())+" 结余 人秒口径结余 总运费口径结余 班次数",costs)
        emit("03_同货源增量_元","天数 试验 对照 总差额 目标票 车辆成本 其他票 班次补差 工资 固定其他班次 不退原采购 人秒口径总差额 条件判定 实际经营",pairs)
        emit("04_成本节省_元","天数 试验 对照 "+" ".join(FEES.values())+" 净增量",allocation)
        emit("05_历史整批候选_元","机会号 目的点 原长mm 合同车 票 件 克 立方毫米 运费 原车费 登记毛利 原规格问题 原隐含扣项 新A 新B 审查结余 原截面未过原因 经营许可",opportunities)
        emit("06_逐车放行复核_元","天数 代码 车序 货源日 匿名批 目的点 补装票 基础票 总克 等效立方毫米 叫车秒 到门秒 靠台秒 装入耗秒 离场秒 估抵秒 卸完估计秒 可复用秒 基础运费 合同价 A 原扣项 B 额外支出 审查结余 距目标 可用车尾mm 补装占用mm 剩余mm 最低填充率万分位 实车安全",control)
        emit("07_固定车单压力_元","天数 代码 车序 货源日 匿名批 目的点 条件 额外扣减 压力后审查值 达标",exposure)
        emit("08_供给与时效","天数 代码 票 扫描48h发出 到场48h超 期末未发 预计在途 估48h到点 估72h到点 估96h到点 估120h到点 扫描至离场P95秒 最大秒 委托班数 固定缺班 固定缺票 调剂缺班 调剂缺票 需原客贡献班数 原客贡献需求元 原客净零我方兜底元 另购新车并兜底元",service)
        emit("09_同点48小时收入上界_元","扫描时钟 车型mm 整车费 所需收入 不限容量上界 仅限重方上界 单层上界 仅金额未排除窗数 限重方未排除窗数 单层未排除窗数",limits)
        emit("10_相邻到货日复核","扫描时钟 目的点 起日 止日 票 件 装具数 运费正部元 纯货克 含具克 立方毫米 单列毫米 末票扫描秒 共同截止秒 有时间交集 单列上界元",issue)
        emit("11_每周加装五票_元","行号 模板 目的点 到货日 件 纯货克 净运费 到货秒 扫描完成秒 备妥秒 叫车秒 开装秒 装完秒 离场秒 齐后等待秒 较委托晚秒 本票节约 车辆增量 局部贡献 人秒局部贡献",fixed)
        emit("12_每周组逐日订单费用差_元","到货日 票 当日到货对应净运费 加装票节约 其他订单节约 仅订单端节约",shift)
        emit("13_逐岗资源","天数 代码 资源 可用数 峰值数 占用合计秒 全车令牌峰值",roster)
        promises=read(r.get(AUDITS[30],"carrier/WROOM.json"))
        emit("14_每周组委托逐班责任_元","班序 合同池 截单秒 离场秒 票 购位款 增量费用 班次补差 原客贡献最低需求 固定缺班 调剂缺班",
             ([v["bus"]+1,v["poolKey"],v["cut"],v["departure"],len(v["ids"]),*[yuan(v[k]) for k in
               ("purchase","extra","topup","requiredPrior")],int(v["fixedConditional"]),int(v["classConditional"])] for v in promises))
        check((len(sums),len(pairs),len(control),len(fixed),len(shift))==(36,24,38,5,30),"unbalanced table")
        dump(r.out/"table_counts.json",totals)


if __name__=="__main__":
    run()
