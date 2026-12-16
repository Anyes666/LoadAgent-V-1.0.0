"""Aggregated study tables and a slim per-lot economic view. No private document identifiers."""
import csv
import io
from decimal import Decimal as D
from itertools import product
from .atoms import COSTS, need

COST_NAMES=("材料与装具","交接","逐票购位","到场等卸","备妥等候","交接后等离场","原班补差","排班工资")
TYPES={"ALL":"全体","LOOSE":"原箱逐件","BUNDLE":"组合包装","FRAME":"加强底座","SKID":"标准底托"}
LEVEL={"all":"全部样本","origin":"历史同部门","prior":"历史同部门同点","single":"单任务同部门同点",
       "contract":"单任务合同同部门同点","week":"H09 同部门同点"}
LABELS={"STRICT":"严格候选","PHYSICAL":"待实物声明","IDENTITY":"待身份声明","STANDARD":"待内容包装",
        "EXPERT":"专家处理","ISO":"隔离"}
STATE={"MASS":"重量超限","SPAN":"单列超长","CUBE":"容积超限","NOT_READY":"未齐",
       "LATE":"超时","ALREADY_STARTED":"已开始交接","GEOMETRY":"固定摆放失败","OK":"通过模型检查"}


def num(n,d=100,k=2):
    if n is None:
        return ""
    return f"{D(n)/d:.{k}f}"


def frac(q):
    return num(*q,6) if q is not None else ""


def compact(x):
    batches=[]
    for group in x["groups"]:
        a=group["lot"]
        b={k:v for k,v in a.items() if k not in ("ids","firstHandoff","afterReady")}
        batches.append(dict(**b,id=group["group"],states=[z["state"] for z in group["cases"]]))
    fleet=[]
    for f,r in zip(x["tariff"]["fleet"],x["lots"]["fleet"],strict=True):
        need(f["lengthMm"]==r["length"] and f["feeFen"]==r["fee"], "vehicle")
        fleet.append(dict(length=r["length"],fee=r["fee"],valid=r["valid"],best=r["best"]["group"],
                         threshold=frac(f["equalTariffQ"]),maxQ=frac(f["singleLayerQUpper"]),
                         upper=f["singleLayerPurchaseUpperFen"],kg=f["payloadG"]//1000,
                         volume=num(f["volumeMm3"],10**9,3)))
    return dict(version="LY-ECO-1.0",revision=1,release=False,book={k:x["bridge"][k] for k in
              ("ext","local","delta","strata","attribution")},source=x["source"],prep=x["costs"],
              point=x["point"],first=x["detail"]["first"],robust=x["robust"]["rows"],
              relief=x["relief"],batches=batches,fleet=fleet,refund=x["nonadditive"])


def policies(book):
    rows=[]
    for wage,after,vehicle in product(("salary","paidS"),("all","exclude","none"),("topup","topup60","topup0")):
        def cost(a):
            return (a["cost"]-a["salary"]+a[wage]-a["topup"]+a[vehicle]-
                   (a["postWait"] if after!="all" else 0)-
                   ((a["preWait"]+a["readyWait"]) if after=="none" else 0))
        ext=cost(book["ext"])
        local=cost(book["local"])
        net=book["ext"]["net"]
        rows.append([{"salary":"排班工资","paidS":"直接人秒"}[wage],
                     {"all":"三段","exclude":"不计交接后","none":"不计货等"}[after],
                     {"topup":120,"topup60":60,"topup0":0}[vehicle],num(net),num(ext),num(local),
                     num(net-ext),num(net-local),num(local-ext)])
    return rows


def tables(x):
    data={}
    def add(key,headers,rows):
        items=[headers.split(),*list(rows)]
        need(len(items)>1 and all(len(q)==len(items[0]) for q in items) and
             len(set(items[0]))==len(items[0]),"columns "+key)
        data[key+".csv"]=items
    src=x["source"]
    add("01_货源证据","档案范围 筛选层 票 件 登记吨 登记立方米 净运费元 外转正值票 外转缺失票 已证实可改配票 已证实禁止票 权限未知票",
        ([LEVEL[q["scope"]],"全部" if h=="total" else "严格候选",v["tickets"],v["pieces"],num(v["g"],10**6,3),
          num(v["v"],10**9,4),num(v["net"]),v["externalN"],v["externalBlank"],v["confirmed"],v["prohibited"],v["unknown"]]
         for q in src["ladder"] for h in ("total","strict") for v in [q[h]]))
    add("02_补证范围","互斥类别 票 件 登记吨 登记立方米 净运费元 合计运费元 结算干线元 外转正值票 外转缺失票 外转金额元 与购位待核交集上限元",
        ([LABELS[z["group"]],z["tickets"],z["pieces"],num(z["g"],10**6,3),num(z["v"],10**9,4),
         num(z["net"]),num(z["gross"]),num(z["line"]),z["externalN"],z["externalBlank"],num(z["external"]),
         num(z["overlap"])] for z in src["groups"]))
    add("03_目的点","点号 发货部门数 开发票 既往同部门同点票 合同同向票 严格候选票 严格且历史同向票 常规通道票 全部净额元 严格净额元",
        ([q[k] for k in ("stop","departments","tickets","match","contract","strict","strictMatch","standard")]+
         [num(q["net"]),num(q["strictNet"])] for q in src["points"]))
    add("04_装具与作业","装具 票 件 具 多件具 皮重公斤 体积增加立方米 净额元 材料元 共同人工元 移回元 复包元 绑扎元 两端装卸元 停时元 货等元 变动负担合计元 负担不低于净额票",
        ([TYPES[q["kind"]],q["tickets"],q["pieces"],q["units"],q["multi"],num(q["tare"],1000,3),num(q["extraV"],10**9,6)]+
         [num(q[k]) for k in ("net","packing","base","rejoin","repack","bind","both","vehicle","freight","total")]+[q["atRisk"]]
         for q in x["costs"]["categories"]))
    b=x["bridge"]
    add("05_两套全流账","科目 直接委托元 制备退回元 后者减前者元",
        ([label]+[num(b[k][t]) for k in ("ext","local","delta")] for t,label in
        [("net","净收入"),*zip(COSTS,COST_NAMES),("cost","总支出"),("profit","结余")]))
    add("06_会计口径","始发用工 货物等待 每班等车元 净额元 直接委托支出元 制备退回支出元 直接委托结余元 制备退回结余元 制备退回增支元",
        policies(b))
    add("07_费用分解","范围 票 装具 到场等卸差元 备妥等待差元 交接后差元 材料差元 购位差元 其中皮重元 其中体积元 更晚票 更早票 同时票 到场到离场总时长差秒",
        ([{"all":"全体","prepared":"已制备","others":"其余"}.get(k,TYPES.get(k)),z["tickets"],z["packCount"]]+
         [num(z[t]) for t in ("preWait","readyWait","postWait","packing","price")]+
         [num(z["grams2"],200,3),num(z["cube2"],200,3),z["slower"],z["faster"],z["same"],z["exitS"]]
         for k,z in b["strata"].items()))
    add("08_费用减免","范围 免除项 模板数 模板净额元 模板变动负担元 负担不低于净额票 制备次数 仅材料可减元 公司仍增支元 直接作业账仍增支元",
        ([z["group"],z["stages"],z["tickets"],num(z["grossNet"]),num(z["reduced"]),z["remaining"],z["count30"],
         num(z["companyMaterial"]),num(z["extraCompany"]),num(z["extraDirect"])] for z in x["relief"]["variants"]))
    add("09_运价分界","车长米 整车元 额载吨 名义方 仅运价等值计费吨 单层计费吨上限 单层购位上限元 购位缺口元 纯体积等值立方米",
        ([num(z["lengthMm"],1000,1),num(z["feeFen"]),num(z["payloadG"],10**6,3),num(z["volumeMm3"],10**9,3),
          frac(z["equalTariffQ"]),frac(z["singleLayerQUpper"]),num(z["singleLayerPurchaseUpperFen"]),
          num(z["singleLayerPurchaseGapToFeeFen"]),num(z["equalTariffPureVolumeMm3"][0],10**9*z["equalTariffPureVolumeMm3"][1],6)]
          for z in x["tariff"]["fleet"]))
    add("10_原批计费范围","原车长米 票 登记吨 登记方 原车费元 同长情景元 17.5米情景元 计费吨下界 计费吨上界 购位下界元 购位上界元",
        ([num(z["originalLengthMm"],1000,2),z["tickets"],num(z["weightG"],10**6,3),num(z["volumeMm3"],10**9,3)]+
         [num(z["feesFen"][k]) for k in ("originalHistory","sameLengthScenario","simulated17500")]+
         list(map(frac,z["billingQRange"]))+list(map(num,z["purchaseFenRange"])) for z in x["tariff"]["history"]))
    add("11_逐组改发","组 天 点 票 车长毫米 对照状态 收入元 整车费元 原班数 撤空班 购位元 最多退款元 改发较交回节省元 不退款节省元 省一分需退款元 持平车费元 毛利A元 作业后B零残差元",
        ([r["group"],q["day"],q["point"],q["tickets"],c["length"],STATE[c["state"]],num(q["net"]),num(c["fee"]),
          q["bills"],q["empty"],num(q["purchase"]),num(q["refunded"])]+
          [num(c.get(k)) for k in ("save","noRefund","minRefund","breakEven","marginA","marginStar")]
          for r in x["groups"] for q in [r["lot"]] for c in r["cases"]))
    add("12_乐观窗口","观察期 分组 累计至 车长毫米 候选票 窗口 初筛未排除 仅加最低时间 仅加含具重方 含具作业后 单层作业后 有限三层作业后",
        ([a[k] for k in ("period","group","scope","length","tickets","windows","jointPass")]+
          [b[k] for k in ("time","packed","worked","single","triple")] for a,b in
          zip(x["upper"]["results"],x["detail"]["results"],strict=True)))
    add("13_毛利定义","模板范围 分组 投影 车长毫米 窗口 A达标未排除 省钱未排除 A及省钱未排除 再要求作业后保本 再要求作业后留三千 逐窗A最高上界元 逐窗作业后最高上界元 逐窗节省最高上界元 保本待查点",
        ([z[k] for k in ("scope","group","shape","length","windows","net","cheaper","pre","floorZero","floorTarget")]+
         [num(z[k]) for k in ("bestA","bestStar","bestCash")]+["、".join(z["points"])] for z in x["robust"]["rows"]))
    add("14_单点复查","方向 分组 车长毫米 初筛窗口 含同日重复窗 仅每日首次仍未排除 加回单列仍未排除 同时仍未排除 所需净额元 仅每日首次净额上界元 固定单列净额上界元",
        ([x["point"]["stop"],z["group"],z["length"],z["windows"],z["withRepeat"],z["dailyCount"],
          z["lineCount"],z["both"],num(z["required"]),num(z["maxFirst"]),num(z["maxLine"])] for z in x["point"]["cases"]))
    add("15_旧作业费边界","扫描时钟 投影 车长毫米 车费元 作业前净额上界元 作业后车费前上界元 保本最低统一降幅 留三千最低统一降幅",
        ([z["clock"],z["side"],z["lengthMm"],num(z["feeFen"]),num(z["maxAFen"]),num(z["maxDirectFen"]),
          frac(z["breakEvenCut"]) or "全免仍不足",frac(z["targetCut"]) or "全免仍不足"] for z in x["tariff"]["burden"]))
    return data


def encoded(rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,lineterminator="\r\n")
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")
