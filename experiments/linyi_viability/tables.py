"""Units made explicit at the display boundary. UTF-8 with BOM for Excel."""
from decimal import Decimal
import csv
from .archive import Run,read,dump,check,digest,VERSION
from .proof import INDEX,MECH,SEAL,SCOPE,SPEC
from .inputs import SRC,bind

CONTROL="RUN_20261216_003442_certify"
CONTROL_SHA="5b7b7f64137b2ba1a34e7734fe21aca828ec0629cd11d843fd0f9d5b5aeb2603"
DEPS=SCOPE+["tables.py"]
SIDES=dict(ONE="单层", PAIR60="同票两层 60 kg",PAIR120="同票两层 120 kg",TRIPLE120="同票三层 120 kg",
            IDEAL2="理想两层",IDEAL3="理想三层",FREE="含具仅重方",BARE="只核登记重方")


def source(r):
    bind(r)
    for key,h in {**INDEX["hashes"],MECH:SEAL,CONTROL:CONTROL_SHA}.items():
        r.seal(key,h)
    def load(tag,k):
        return read(r.get(tag,k+".json"))
    checks=load(CONTROL,"comparison")
    rights=load(MECH,"rights")
    sensitive=load(MECH,"sensitivity")["periods"]
    stats=load(INDEX["screens"],"ceilings")
    facts=load(INDEX["screens"],"geometry")
    records={d:load(ref,"summary") for d,ref in INDEX["audit"].items()}
    evidence=read(r.old("data/CONT_vehicles.json"))["evidence"]
    for d,rec in records.items():
        for k,x in rec["pairs"].items():
            prev=rec["cases"][x["prior"]]
            curr=rec["cases"][k]
            test=sensitive[d]["arms"][k]
            check(prev["finance"]["cost"]-curr["finance"]["cost"]==x["gain"] and
                  curr["finance"]["profit"]-prev["finance"]["profit"]==x["gain"]
                  and len(test["events"])==curr["trips"] and
                  sum(x["components"].values())==x["gain"],"comparison")
            if x["conditional"]:
                check(x["gain"]>0 and test["feeCap"]*curr["own"]<x["gain"]<=
                    (1+test["feeCap"])*curr["own"] and curr["passes"]==curr["trips"],"strict positive")
    check(checks["rows"]==len(stats["results"]) and
          evidence["actual_quote"] is None and not rights["summary"]["dispatchRightsVerified"],"coverage")
    return dict(version=VERSION,revision=1,arms=[dict(id=k,title=title,at=t,mode=mode) for k,title,t,mode in SPEC["arms"]],
             release=False,checks=checks,rights=rights,sensitive=sensitive,windows=records,sideNames=SIDES,
             stats=stats["results"],coverage=load(SRC,"coverage"),geometry=facts,
             transport={k:evidence[k] for k in ("anchor","anchor_rule","curve_rule","fleet_rule","limits","actual_quote")})


def money(n):
    return "" if n is None else f"{Decimal(n)/100:.2f}"


def line(prefix,values):
    return [*prefix,*[money(v) for v in values]]


def tables(f):
    def receipt(d):
        return f["windows"][d]
    def scenario(d,k):
        return f["sensitive"][d]["arms"][k]
    arms=[a["id"] for a in f["arms"]]
    summary=[]
    cash=[]
    terms=[]
    event=[]
    delta=[]
    weeks=[]
    for d in ("1","30"):
        for k in arms:
            s=receipt(d)["cases"][k]
            sco=scenario(d,k)
            t=s["timing"]
            y=s["finance"]
            v=s["supply"]
            p=receipt(d)["pairs"].get(k)
            summary.append(line([d,k,s["n"],s["prepared"],s["own"],s["back"],s["external"],
                s["trips"],s["baseTickets"],s["passes"],s["late"],s["baseLate"],s["n"]-s["beforeEnd"],
                t["scanExit"]["p95"],t["scanExit"]["max"],t["arrivalExit"]["max"],t["ownWait"]["total"],
                t["truckWaitForGoods"]["total"],t["gateToDock"]["total"],sco["proxyWithin"]["48"],
                s["n"]-sco["proxyWithin"]["48"],sco["signedReceipts"],v["used"],v["needsPrior"],v["fixedShort"],
                v["fixedTickets"],v["classShort"]],[s["minB"],y["revenue"],y["cost"],y["profit"],
                p["gain"] if p else None,y["priorRequired"],y["ifZeroPrior"]]))
            for name,amount in y["costs"].items():
                cash.append(line([d,k,name],[amount,p["items"][name] if p else None]))
            for e in sco["events"]:
                event.append(line([d,k,e["day"],e["cause"],e.get("arrived"),e.get("scan"),e.get("ready"),
                       e["at"],e.get("lead"),e["arrival"],e["exit"],e.get("release"),e.get("shift"),e.get("scanExit"),
                       e["load"],e["fill"],e["spare"],e["maxPriorWaitS"]],[e["A"],e["B"],e["Bdirect"],e["ifMidnight"],
                       e["ifOneHour"],e["ifTwoHours"],e.get("net"),e.get("packing"),e.get("freed"),e.get("frozen"),
                       e.get("direct"),e.get("frozenNonrefundable")]))
            if not p:
                continue
            c=p["components"]
            fixed=p["fixed"] or {}
            delta.append(line([d,k,p["prior"],s["own"],p["distinctTemplates"],p["changed"]["shiftedScans"],
                     p["changed"]["shiftedOthers"],p["conditional"]],[c["ownShipment"],c["otherOrders"],c["trip"],
                     c["topup"],c["salary"],p["gain"],p["directLaborGain"],fixed.get("noRebatch"),fixed.get("nonRefundable"),
                     fixed.get("perSecond"),fixed.get("rebatchAndQueues")]))
            terms.append(line([d,k,sco["priorPasses"],sco["onePasses"],sco["twoPasses"],sco["minPriorSeconds"],
                     sco["minRoom"],sco["maxFill"],sco.get("later"),sco.get("earlier"),sco.get("timeShift"),
                     sco.get("recordedOnwardCount")],[sco.get(key) for key in
                     ("netOnBoard","recordedLine","saved","minimumRefund","feeCap","feeCapFrozen",
                      "feeCapFrozenDirect","feeCapEachVisit","scoreHeadroom","fullNoTransfer","unchangedNoTransfer")]))
            for a in sco["periods"]:
                weeks.append(line([d,k,a["block"],a["n"],a["attached"],a["deltaBuses"]],
                    [a[q] for q in ("local","truck","topup","signed")]))
    yield "01_经营总账","到货天数 组 本仓票数 预备票 加装票 退回委托票 委托票 自组车 原批票 逐车通过数 本仓迟发 原货迟发代理 期末待离场 扫描至离场P95秒 最大扫描至离场秒 最大到场至离场秒 加装货等车合计秒 车等货合计秒 门岗合计秒 扫描至到点48小时内代理票 到点超48小时代理票 实际签收凭证 委托班 需既有贡献班 固定配额缺班 固定配额涉票 同类调剂缺班 最低B星元 净收入元 总支出元 结余元 对单发增益元 委托需原贡献元 无贡献且我方补足后元",summary
    yield "02_成本明细","到货天数 组 费用键 该组支出元 对单发节省元",cash
    yield "03_配对归因","到货天数 组 同条件单发 加装票 原始模板 扫描改变票 其余离场改变票 条件样例通过 加装票元 其他票元 整车元 委托补差元 工资元 合计元 全仓按人秒元 固定其他班元 固定班且不退费元 固定班按人秒元 其他订单排队及重排净额元",delta
    yield "04_逐次交接","到货天数 组 机会日 状态 到仓秒 扫描秒 备妥秒 叫车秒 提前备妥秒 到车秒 原货离场秒 本仓票离场秒 比单发离场变化秒 本票扫描至离场秒 新增加装秒 最低截面利用基点 余长毫米 原货最长额外等待秒 A元 B元 B星元 原货零时计等候后元 多等1小时后元 多等2小时后元 加装票净收入元 包装元 可退支出元 固定其他班元 固定班按人秒元 固定班不退费元",event
    yield "05_盈亏断点","到货天数 组 零时计等候达标车 加1小时达标车 加2小时达标车 原货最严额外等待秒 最小余长毫米 最严截面利用基点 加装较晚票 加装较早票 离场变化合计秒 结算外转费有值票 加装票净收入元 登记干线费元 可退支出元 固定班至少需退元 全仓每票费用上限元 固定班每票费用上限元 固定班按人秒每票上限元 固定班逐次为正每票上限元 加装车最小毛利余量元 不省交接费全仓元 不省交接费固定班元",terms
    yield "06_分段核账","到货天数 组 七日段 本仓票 加装票 委托班变化 本仓票节省元 整车节省元 补差节省元 不含排班工资差合计元",weeks
    result=[]
    for x in f["stats"]:
        head=[x.get(z) for z in ("clock","scope","length","side","tickets","windows","cover","target","stops",
                 "coverDirect","targetDirect","positive","jointA","jointDirect")]
        b=x["maxDirect"]
        result.append(line(head,[x["fee"],x["fee"]+300000,x["maxA"],x["maxA"]-x["fee"],b,
                       None if b is None else b-x["fee"],None if b is None else b-300000,
                       x.get("gainMax"),x.get("gainAtA")]))
    yield "07_单车上界","时钟 样本 车长毫米 层数口径 票数 窗口 A保本未排除窗 A达标未排除窗 涉及点 B星保本未排除窗 B星达标未排除窗 节省未排除窗 同窗A与节省未排除 同窗B星与节省未排除 车费元 含目标门槛元 可归入净收入上界元 A上界元 扣作业余款上界元 B星上界元 B星达标最高车费必要界元 相对委托增益上界元 A未排除窗相对委托增益上界元",result
    yield "08_叠放投影","净高毫米 层数口径 减少投影模板数 减少投影票数 模板面积平方毫米乘六 连续票面积平方毫米乘六",[
        [r[k] for k in ("clearance","side","reduced","instances","area6","observedArea6")] for r in f["geometry"]["layers"]]
    singles=[]
    models=[]
    for z in f["rights"]["contracts"]:
        c=z["caps"]
        room=z["room"]
        singles.append(line([z["batch"],z["mm"],z["tickets"],z["pieces"],z["mass"],z["cube"],room["cubeShortfallMm3"],
               room["capacityAndTargetNotExcluded"]],[z["net"],z["ticketsFee"],z["balance"],z["adjustment"],
               z["direct"]["A"],z["direct"]["B"],z["direct"]["B*"]]+[c[q][u] if c else None for q in
               ("keepResidual","inclusive") for u in ("breakEven","target")]))
        for a in z["catalogue"]:
            models.append(line([z["batch"],a["length"],a["massShortfallG"],a["cubeShortfallMm3"],
                a["capacityAndTargetNotExcluded"]],[a["costFen"],a["minExtraFen"],a["marginsFen"]["A"],
                a["marginsFen"]["B"],a["marginsFen"]["B*"],a["targetShortfallFen"]]))
    yield "09_原批责任","批 登记车长毫米 票 件 克 立方毫米 宽截面超出立方毫米 宽截面且达标未排除 原批净款元 登记车费元 登记毛利元 原扣项元 A元 B元 B星元 保留扣项保本包价上限元 保留扣项留三千上限元 全包保本上限元 全包留三千上限元",singles
    yield "10_逐批五车","批 车长毫米 超载克 超容立方毫米 名义容量达标未排除 车费元 原批最小作业元 A元 B元 B星元 毛利缺口元",models


def run():
    with Run("tables","tables",DEPS,study=CONTROL) as r:
        f=source(r)
        dump(r.private/"feed.json",f,True)
        meta={}
        for key,head,rows in tables(f):
            headers=head.split()
            path=r.private/"表格"/(key+".csv")
            path.parent.mkdir(parents=True,exist_ok=True)
            check(rows and len(headers)==len(set(headers)) and all(len(row)==len(headers) for row in rows),key)
            with path.open("x",newline="",encoding="utf-8-sig") as stream:
                writer=csv.writer(stream)
                writer.writerow(headers)
                writer.writerows(rows)
            with path.open(encoding="utf-8-sig",newline="") as stream:
                saved=list(csv.reader(stream))
            check(saved==[headers]+[["" if x is None else str(x) for x in row] for row in rows],"roundtrip")
            meta[path.name]=dict(rows=len(rows),fields=len(headers),sha=digest(path))
        dump(r.out/"tablebook.json",dict(files=meta,receipt=digest(r.private/"feed.json"),revision=1))


if __name__=="__main__":
    run()
