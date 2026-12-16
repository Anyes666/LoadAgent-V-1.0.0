"""Deterministic, local, UTF-8 exports. No waybill identifiers in these tables."""
from io import StringIO
from decimal import Decimal,ROUND_HALF_UP
import csv
from .archive import check
from .mechanics import CHARGE,TARGET

POOLS=dict(MATCH1="登记线索首份",S1="严格首份",S="严格全副本",B1="常规首份补证",B="常规全副本补证")
CLOCK=dict(FLEX="灵活提前预留",CANCEL="灵活原班前改配",RESERVE="04时提前预留",HANDOFF="04时原班前改配")
MODE=dict(P="固定方向",TURN="整批平转",EITHER="逐具可平转")
BASIS=dict(SHARED="后续班余量",SOLO="单独计保底")
HOPE=dict(N0="仅底货",N2_0="加装成功不退",N2_100="加装成功全退",**BASIS)


def fmt(x,divide=1,precision=2):
    if x is None:
        return ""
    if isinstance(x,(list,tuple)):
        x,den=x
        divide*=den
    check(divide>0 and type(x) is int and type(divide) is int,"number type")
    return str((Decimal(x)/Decimal(divide)).quantize(Decimal(1).scaleb(-precision),rounding=ROUND_HALF_UP))


def yuan(x):
    return fmt(x,100)


def flag(x):
    return "未知" if x is None else ("是" if x else "否")


def create(name,header,records):
    buf=StringIO(newline="")
    writer=csv.writer(buf,lineterminator="\r\n")
    columns=header.split()
    check(len(columns)==len(set(columns)),name+" duplicate header")
    writer.writerow(columns)
    count=0
    for record in records:
        check(len(record)==len(columns),name+" field count "+str((len(record),len(columns))))
        check(not any(str(v).startswith(("=","+","@","\t","\n")) or
                      (str(v).startswith("-") and not str(v)[1:].replace(".","",1).isdigit())
                      for v in record),name+" unsafe cell")
        writer.writerow(record)
        count+=1
    check(count>0,name+" rows")
    return name+".csv","\ufeff"+buf.getvalue()


def rows_for_tables(d):
    z=d["census"]
    mat=z["matrix"]
    areas=z["locations"]
    names={x["code"]:x["name"] for x in d["network"]}
    def label(key):
        return names[key[:3]]
    def ref(row):
        return [label(row["location"]),row["location"],row["pool"],fmt(row["length"],1000,1)]
    def money(z,keys):
        return [yuan(z[k]) for k in keys.split()]
    w=d["screens"]["rows"]
    fin=d["finance"]
    cert=d["integral"]
    p=d["reserved"]
    s=d["ledger"]
    parity=d["parity"]
    check(cert["wholeRemaining"]==0 and all(not x["notExcluded"] for x in d["cuts"]),"closure")
    def headline():
        for t in areas[:12]:
            key=t["location"]
            a=t["S1"]
            x,=[r for r in mat if r["location"]==key and r["pool"]=="S1" and r["length"]==17500]
            y,=[r for r in d["capacity"]["rows"] if r["location"]==key and r["pool"]=="S"
                and r["length"]==17500 and r["mode"]=="P"]
            g=[r for r in w if r["pool"]=="S1" and r["level"]=="stop" and
               r["location"].startswith(key+"-") and r["clock"]=="FLEX" and r["length"]==17500]
            cap=cert["focus"]["upper"]-y["fee"] if key=="L11" else y["A"]
            yield [label(key),key,t["samples"],a["initial"],t["MATCH1"]["initial"],a["flow"],
               fmt(a["flow"],30),fmt(a["net"],3000),fmt(a["totalG"],30000000,3),
               fmt(a["totalV"],30*10**9,3),x["mix"]["meanRounded"],
               fmt(x["cadence"][1]["needAverageOrders"]),yuan(max(r["supplyMax"] for r in g)),
               yuan(cap),yuan(fin["byLane"][key]["contribution"]),s["lane"][key]["fixedTickets"]]
    yield create("01_逐线经营总览",
        "专线 编号 开发日全票 严格模板 登记线索且严格 30日严格首份 日均严格首份票 日均严格净额元 日均含具吨 日均含具方 "
        "17.5米同构每日一班票数下界 17.5米同构隔日班日均票数 同点扫描窗口最高可见净额元 17.5米固定方向严格任意复制A上界元 "
        "全货委托工资前贡献元 固定配额缺口涉及票",headline())
    def origins():
        for t in areas:
            for k,title in POOLS.items():
                x=t[k]
                yield [label(t["location"]),t["location"],k,title,t["samples"],t["firstRegistered"],t["events"],
                    x["initial"],yuan(x["initialNet"]),x["flow"],x["active"],x["min"],x["p10"],x["p50"],
                    x["p90"],x["max"],fmt(x["flow"],30),fmt(x["net"],3000),yuan(x["maxRevenue"]),
                    fmt(x["totalQ"],30*CHARGE,4),"未确认"]
    yield create("02_来源与日波动",
        "专线 区域 货源 货源说明 首日全票 同源登记线索首日 30日全票 模板数 模板净额元 30日情景票 有货天数 日最低票 "
        "日P10票 日P50票 日P90票 日最高票 日均票 日均净额元 单日最高净额元 日均原计费吨 真实改配权",origins())
    yield create("03_按到货日盘点","专线 区域 日序 总票 总净额元 "+" ".join(
        k+"票 "+k+"净额元 "+k+"含具吨 "+k+"含具方 "+k+"原计费吨" for k in POOLS),
        ([label(r["location"]),r["location"],r["day"],r["all"],yuan(r["net"]),
          *[v for k in POOLS for v in (r[k],yuan(r[k+"Net"]),fmt(r[k+"G"],10**6,4),
                                    fmt(r[k+"V"],10**9,4),fmt(r[k+"Q"],CHARGE,4))]] for r in d["daily"]))
    def mixes():
        for z0 in mat:
            r=z0["mix"]
            a=z0["capacity"]
            yield [*ref(z0),yuan(z0["fee"]),yuan(z0["fee"]+TARGET),r["count"],
                  fmt(r["meanNeed"],1,4),r["meanRounded"],fmt(r["needGross"],10**6,4),fmt(r["needCube"],10**9,4),
                  fmt(r["needArea"],10**6,4),fmt(r["needCharge"],CHARGE,4),fmt(r["slotParityCount"],1,4),
                  fmt(r["needNonnegativeWork"],1,4),fmt(r["needPost"],1,4),yuan(r["netCapacity"]),
                  flag(r["netCapacityPass"]),fmt(r["minRevenueMultiplier"],1,4),
                  a["minOrders"],fmt(a["minMassG"],10**6,6),fmt(a["minVolume"],10**9,6),
                  fmt(a["minArea"],10**6,6),fmt(a["minRawCharge"],CHARGE,6)]
    yield create("04_货谱与必要货量",
        "专线 区域 货源 车长米 车价元 A目标所需净额元 模板数 同构连续票当量 同构向上取整票 同构含具吨 同构含具方 "
        "同构净空平方米 同构原计费吨 购位明细等车价票当量 作业保本必要票当量 作业三千必要票当量 同构资源净额上界元 "
        "仅重方面积工时未排除 同构净额必要倍数 任意复制独立票数下界 独立含具吨下界 独立含具方下界 独立面积下界 独立计费吨下界",mixes())
    yield create("05_班距和车辆周转",
        "专线 区域 货源 车长米 班距天 稳态日均净额要求元 稳态日均同构票要求 稳态所需日净额占样本倍数 "
        "稳态总量未排除 观察期班位 观察期总量未排除 最短占车秒 持续最低车辆数 两台车可覆盖班位上界",
        ([*ref(x),c["days"],yuan(c["needAverageNet"]),fmt(c["needAverageOrders"],1,4),
          fmt(c["shareOfDevNet"],1,4),flag(c["devSufficient"]),c["observationSlots"],flag(c["observationEnough"]),
          c["holdSec"],c["fleetMinimum"],c["maxWithTwo"]] for x in mat for c in x["cadence"]))
    yield create("06_合同车及明细价分界",
        "车长米 内宽毫米 内高毫米 门宽毫米 门高毫米 额载吨 容积方 全网台数 车费元 逐车A净额门槛元 仅明细打平计费吨 "
        "满载重所需净额元每吨 满容积所需净额元每方 满地板所需净额元每平方米",
        ([fmt(x["length"],1000,1),*v["mm"][1:],*v["door_mm"],fmt(v["payload_g"],10**6),
          fmt(v["limit_mm3"],10**9,3),v["quantity"],yuan(x["fee"]),yuan(x["threshold"]),fmt(x["qParity"],1,5),
          *money(x,"minNetPerT minNetPerM3 minNetPerM2")] for x,v in zip(z["tariffs"],d["vehicles"],strict=True)))
    def upper():
        for r in d["capacity"]["rows"]:
            special=r["pool"]=="S" and r["mode"]=="P" and r["length"]==17500 and r["location"] in ("L11","L11-P02")
            yield [*ref(r),MODE[r["mode"]],r["templates"],r["fit"],yuan(r["fee"]),r["bind"]["a"],
                 *(money(r,"earlyBound net A") if r["fit"] else ("","","")),
                 yuan(cert["focus"]["upper"]-r["fee"]) if special else "",
                 *[yuan(r[k]-r["fee"]) if r["fit"] else "" for k in ("preWork","preGain","noRefund")],
                 yuan(r["joint"]) if r["fit"] else "",yuan(r["strong"]) if r["fit"] else ""]
    yield create("07_任意复制容量上界",
        "专线 区域 货源 车长米 朝向 模板数 单票未排除 车费元 净额证书 单轴净额上界元 双轴净额上界元 双轴A上界元 "
        "追加整票A上界元 作业后上界元 公司增量上界元 零退公司增量上界元 联合车价上界元 作业三千联合车价上界元",upper())
    yield create("08_同点及同线时钟筛查",
        "专线 区域 货源 车长米 时钟 事件数 起点数 可见最高净额元 仅供货过线起点 最少票下界 A未排除 公司未排除 "
        "联合初筛未排除 时间和装入复查后 双轴重方复查后 整票复查前 整票最终未排除 初筛联合车价上界元 零退初筛联合车价上界元 "
        "七折初筛 八五折初筛 原价初筛 上浮15初筛 上浮30初筛",
        ([*ref(r),CLOCK[r["clock"]],r["tickets"],r["windows"],yuan(r["supplyMax"]),r["stockHits"],
          r["stockNeed"],r["netHits"],r["cashHits"],r["preliminary"],r["timingOnly"],r["projected"],r["remaining"],
          cert["wholeRemaining"] if r["remaining"] else 0,yuan(r["feeUpper"]),yuan(r["zeroFeeUpper"]),
          *r["percentages"]] for r in w))
    yield create("09_长春末轮整票核验",
        "点位 车长米 时钟 模拟秒 窗口票 高净额类别数 整数计数情形 直接超限 净额上界元 所需净额元 最小缺口元",
        (["L04-P01","17.5",CLOCK[r["clock"]],r["time"],r["tickets"],len(r["classes"]),
          r["cases"],r["tooBig"],*money(r,"netCap threshold gap")] for r in d["cuts"]))

    def accounts():
        series=[("TOTAL",s["totals"]),*s["lane"].items(),*s["stop"].items()]
        for code,row in series:
            yield [code,row["localTickets"],row["buses"],*money(row,"revenueFen slotFen topupFen transferFen "
                    "preWaitFen readyWaitFen postWaitFen preSalaryContributionFen salaryFen"),
                    yuan(row.get("profitFen")),row["fixedShort"],row["fixedTickets"],row["classShort"],
                    row["classTickets"],row["timing"]["scanLate"],yuan(row["externalOverlapUpperFen"]),
                    yuan(row["maxAdditionalPerTicketFen"])]
    yield create("10_购位经营账",
        "区域 票数 班数 净额元 明细元 补差元 交接元 入场等待元 齐备等待元 交接后等待元 工资前贡献元 全网工资元 全网余额元 "
        "固定缺班 固定缺票 同类调剂缺班 同类调剂缺票 扫描超时票 外转费交集上限元 可承受统一增费元每票",accounts())
    yield create("11_逐线收支临界值",
        "专线 代码 票数 净额元 付明细后元 再补差后元 再扣交接后元 再扣等待后元 免保底元 免交接后等待元 免全等待元 "
        "免交接费元 若交集全回冲元 交接费不亏上限元每票 缺口均摊至少元每票 工资前最高费率元每计费吨 该价结余元 下一分结余元",
        ([label(k),k,r["tickets"],*money(r,"net afterList afterBuy afterTransfer contribution noMinimum "
          "noPost noWait noTransfer afterOverlapIfAll breakEvenTransfer equivalentMissingPerTicket quote balance "
          "nextBalance")] for k,r in fin["byLane"].items()))
    yield create("12_分渠道贡献",
        "专线 代码 渠道 票数 班数 计费吨 净额元 购位明细元 补差元 交接元 等待元 工资前贡献元",
        ([label(r["lane"]),r["lane"],r["channel"],r["count"],r["buses"],fmt(r["charge"],CHARGE,6),
          *money(r,"net detail floor transfer wait contribution")] for r in fin["byChannel"]))
    quote=s["totals"]["quote"]
    yield create("13_全网无调度变价",
        "情景 每计费吨元 购位实付元 全网余额元",
        [[str(r["percent"])+"%",fmt([d["rate"][0]*r["percent"],d["rate"][1]],10000,6),
          *money(r,"slotPaidFen profitFen")] for r in s["sensitivity"]]+
        [[name,yuan(quote[key]),yuan(quote["slotBudgetFen"]-quote[profit]),yuan(quote[profit])]
         for name,key,profit in (("不亏最高整分","maximumRateFenPerBillableTonne","netAtMaximumFen"),
                                 ("再涨一分","nextRateFenPerBillableTonne","netAtNextFen"))])
    yield create("14_底货逐车",
        "情景 叫车日序 占用秒 每日需车 每两日需车 每七日需车 30个班位两台覆盖上界 A元 B代理元 扣作业元 作业三千余量元 "
        "作业三千允许车费元 当前车费元",
        ([r["mode"],r["callDay"],r["holdS"],*r["truckCounts"],r["dailyCap30"],
          *money(r,"A Bproxy work workHeadroom feeCeiling slotCost")] for r in p["turnaround"]))
    yield create("15_同责采购分界",
        "处理 每批价外另留元 五次本地增量元 五批外包合计打平元 单批等价打平元 期间自运占优最低单批报价元 "
        "每次自运占优最低单批报价元 买方留三千报价上限元",
        ([HOPE[r["policy"]],*money(r,"retained localGain equalSum"),fmt(r["rateAtParity"],100,3),
          *money(r,"firstStrict everyStrict cash3000AtBuyer")] for r in parity["quotes"]))
    yield create("16_加装与补购",
        "备用支付 退费百分比 加装双端各增秒 失败通知滞后小时 五次成功增量元 五次失败增量元 合计期望正收益最低成功率百分比 "
        "逐次期望均正最低成功率百分比 恰一次失败最低元 恰一次失败最高元 失败超时票 失败缺班票",
        ([BASIS[r["mode"]],r["refundPct"],r["extraEachEndS"],r["noticeLagS"]//3600,
          *money(r,"successFen failureFen strictBps"),yuan(q["allPositiveBps"]),
          *money(r,"oneWorstFen oneBestFen"),r["late"],r["missing"]]
         for r,q in zip(p["grid"],fin["patterns"],strict=True)))
    yield create("17_补购全失败账",
        "备用支付 退费百分比 通知滞后小时 已退元 保包装明细元 班次补差变化元 补购实付元 已耗包装元 等待增加元 五次增量元 "
        "原班表非缺口标记数 调剂条件班数 新账单数 迟发票 缺班票 最少时限余量秒",
        ([BASIS[r["mode"]],r["refundPct"],r["noticeLagS"]//3600,
          *money(r,"refundFen buyFen topupChangeFen rebookFen packingFen waitChangeFen gainFen"),
          r["originalStatic"],r["conditionalStatic"],r["newBill"],r["late"],r["missing"],r["minSlackS"]]
         for r in p["failure"]))
    yield create("18_加装逐次时序",
        "到货日序 到货秒 原扫描秒 原交接开始秒 原截班秒 原离场秒 留货扫描秒 留货齐备秒 叫车秒 底货单发秒 加装离场秒 "
        "加装本地票截止秒 叫车较原离场晚小时 原班实付元 撤后实付元 可退上限元 留货包材元",
        ([r["day"],*[r[k] for k in ("arrivalS","extScanS","extCallS","extCutS","extExitS","scanS","readyS",
           "callS","baseExitS","exitS","limitS")],fmt(r["callS"]-r["extExitS"],3600),
           *money(r,"originalFen residualFen maxRefundFen packingFen")] for r in d["visits"]["visits"]))
    yield create("19_补购逐次时序",
        "日序 支付 退费百分比 通知滞后小时 通知秒 交接开始秒 交接结束秒 截班秒 装车开始秒 装车结束秒 离场秒 余量秒 "
        "状态 依赖调剂标记 已退元 补购实付元 包装元 等待增加元 同责增量元",
        ([r["day"],BASIS[r["mode"]],r["refundPct"],r["noticeLagS"]//3600,
          *[r.get(k) for k in ("noticeS","handoffStartS","handoverS","cutS","loadStartS","loadEndS","exitS","slackS")],
          r["status"],flag(r.get("conditionalPurchase")),*[yuan(r.get(k)) for k in
            ("refundFen","rebookFen","packingFen","waitChangeFen","gainFen")]] for r in d["visits"]["failure"]))
    yield create("20_五次机会分布",
        "支付 退费百分比 加装双端各增秒 失败通知滞后小时 失败次数 组合数 正增量组合数 最低增量元 最高增量元",
        ([BASIS[r["mode"]],r["refundPct"],r["extraEachEndS"],r["noticeLagS"]//3600,
          x["failures"],x["count"],x["positive"],yuan(x["min"]),yuan(x["max"])]
         for r in fin["patterns"] if r["patterns"] for x in r["patterns"]))
    yield create("21_底货证据",
        "历史批次 票数 历史车长米 历史净额元 历史车费元 历史A元 登记B元 隐扣元 换车A元 换车B代理元 换车扣作业元 "
        "模型额载缺口吨 模型容积缺口方 模型底货准入 实际改配权",
        ([r["batch"],r["tickets"],fmt(r["originalLengthMm"],1000,2),
          *money(r,"netFen originalFeeFen originalAFen originalBFen residualFen AFen BFen afterWorkFen"),
          fmt(r["massGapG"],10**6,4),fmt(r["cubeGapMm3"],10**9,4),flag(r["admitted"]),flag(r["dispatchAuthority"])]
         for r in fin["anchorCases"]))
    yield create("22_剩余报价风险",
        "情景 每批新增等待小时 38票新增等待元 最低作业后余额元 作业三千通过数 统一车费上限元 独立计时的额外等待秒上限",
        ([r["mode"],r["hours"],*money(r,"debit balanceMin"),r["passCount"],yuan(r["commonFeeCap"]),
          r["maxMoreSeconds"]] for r in fin["baseExposure"]))
    yield create("23_相同总量计费分歧",
        "价外保留元 每票另收交接元 其他成本下界元 买方支出下界元 自运节省下界元 原价充分条件计费吨严格高于 "
        "自运充分条件费率元每计费吨 构造甲买方支出元 构造甲自运节省元 构造乙买方支出元 构造乙自运节省元",
        ([*money(r,"retained transferPerBill other minExpense lowerSavings"),
          fmt(r["sufficientIfQAbove"],1,6),yuan(r["sufficientRateFen"]),
          *[x for a in r["artificial"] for x in money(a,"buy selfSaving")]] for r in parity["charging"]))
    yield create("24_未通过的整车替代",
        "车长米 原加装机会 替代现金增量元 不退现金增量元 直接人工替代元 最好A元 增益数",
        ([fmt(r["mm"],1000,1),r["eligible"],*money(r,"full zero direct maxA"),r["improved"]]
         for r in p["prior"]["extraTrucks"]))
