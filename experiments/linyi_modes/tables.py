"""Human-readable study tables. Per-order and per-call records only under private storage."""
import csv
from .data import S,D,LABELS,DAYS,SHORT,rows,resources
from .archive import Run,HERE,read,dump,check,parent

EXTRA=read(HERE/"diagnosis.json")
OUT=read(HERE/"outputs.json")
PRICES={"single.q25":"单任务低四分位","single.q50":"单任务中位","single.q75":"单任务高四分位",
        "legacy.q50":"旧表中位","all.q50":"近期全样本中位","single.carrier.q50":"含目标压力价","special25":"专项与隔离加价25%"}
DEPS=[*D,"tables.py","diagnosis.json","outputs.json"]

def money(v):
    return "" if v is None else ("-" if v<0 else "")+f"{abs(v)//100}.{abs(v)%100:02}"

def csvfile(path,headers,records):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",newline="",encoding="utf-8-sig") as f:
        writer=csv.writer(f)
        headers=headers.split()
        writer.writerow(headers)
        count=0
        for row in records:
            check(len(row)==len(headers) and all(not isinstance(v,str) or not v.startswith(("=","@","+")) for v in row),"bad columns")
            writer.writerow(row)
            count+=1
    with path.open(encoding="utf-8-sig",newline="") as f:
        data=csv.reader(f)
        check(next(data)==headers and sum(1 for row in data if len(row)==len(headers))==count,"output drift")
    return count

def byorder(tickets,short):
    for t in tickets:
        yield [t["i"],t["order"],t["base"],t["day"]+1,t["lane"],t["point"],t["channel"],t["risk"],t["qty"],
               t["grams"],t["cube"],*t["book"][:2],t["arrival"],t["unload"],t["scan"],t["ready"],t["call"],
               t["handover"],t["cutoff"],t["loadStart"],t["loadEnd"],t["exit"],t["limit"],t["etaProxy"],t["bus"],
               *[money(t[k]) for k in ("net","gross","transfer","preWait","readyWait","postWait","price")],
               "需要通用权利" if t["bus"] in short else "固定额度内","未核","未核","未核"]

def vehicles(buses,short):
    for b in buses:
        yield [b["bus"],b["cut"],b["departure"],b["pool"],b["poolKey"],*b["load"][:4],*b["cap"][:4],
               *[money(b[k]) for k in ("net","purchase","labor","vehicleWait","inc","topup")],
               money(max(0,300000-max(0,b["inc"]))),short.get(b["bus"],"固定额度内"),"未核","未核"]

def run():
    with Run("tables","tables",DEPS,evidence=S,more=EXTRA,outputs=OUT) as r:
        cases,sup,risk,spec=resources(r)
        rights=read(r.get(EXTRA["rights"],"rights.json","rights"))
        exposure=read(r.get(EXTRA["exposure"],"exposure.json","exposure"))
        stamp=read(r.get(OUT["cutoff"],"asof.json","cutoff"))
        pub=r.out/"tables"
        restricted=r.private/"tables"
        receipt={}
        def save(path,filename,head,values):
            receipt[filename]=csvfile(path/(filename+".csv"),head,values)
        whole=[];price=[];capacity=[];boundary=[];connections=[]
        for label in LABELS:
            d,k=label.split("_")
            a=cases[label]
            bill=a["account"] or {}
            riskSet=risk["terms"].get(label,{})
            cap=sup["capacity"].get(label)
            count=rights.get(label,{})
            whole.append([d,k,SHORT[k],"事后核对" if k.startswith("C4") else "预先登记",a["n"],a["sent"],a["left"],
                a["used"],a["scan48"],a["proxy48"],a["timing"].get("outbound",{}).get("p95"),a["loadTeams"],
                "不适用" if not cap else "通过" if cap["capacityPass"] else "超限",
                count.get("combinedShort"),count.get("affectedTickets"),
                *[money(a["total"][f]) for f in ("net","price")],
                money(a["pay"]["topup"]),money(bill.get("net")),money(bill.get("netProtected")),
                money(riskSet.get("terms",{}).get("fullStaff")),money(riskSet.get("terms",{}).get("grossAfterMinimum")),
                money(riskSet.get("terms",{}).get("requiredPreexisting")),"未核","未核","未通过"])
            if cap:
                outside=cap["outside"]
                capacity.append([d,k,*outside["peak"],*outside["limit"],outside["overSeconds"],*cap["bookedCuts"]["peak"],
                                *cap["bookedCuts"]["limit"],a["loadTeams"],cap["lowerLoadingTeams"],a["blocks"]])
            for key,z in riskSet.get("prices",{}).items():
                price.append([d,k,PRICES[key],*z["rate"],f"{z['rate'][0]/z['rate'][1]/100:.8f}",
                         *[money(z[f]) for f in ("charge","shortFen","buyer","protected","fullStaff")],z["short"]])
            if count:
                x=exposure[label]
                connections.append([d,k,count["used"],x["activeDates"],x["maxDaily"],sup["contract"][label]["maxCut"],
                      count["slotShort"],count["dailyShort"],count["combinedShort"],count["affectedTickets"],
                      money(count["affectedNet"]),count["dayEnvelope"],count["slotEnvelope"],count["requiresExternalCustomers"]])
            if label in risk["quotes"]:
                q=risk["quotes"][label]
                floor=riskSet["fixedMinimum"]
                boundary.append([d,k,money(q["alreadyMeets"]["buyer_max_rate_fen"]),
                    money(q["alreadyMeets"]["seller_min_rate_fen"]),money((q["protectedGrid"] or {}).get("maxRate")),
                    money(floor["sellerMinimum"]),money(floor["buyerMaximum"]),"有" if floor["intersects"] else "无"])
        save(pub,"01-全部窗口","收货天数 代码 情景 阶段 全票次 模拟发车票次 未发票次 使用班次 扫描48小时离场 代理48小时到站 离场P95秒 最高同时装车组 原容量 固定分池缺班 相应票次 已发净运费元 按量采购元 补差元 补差前余额元 补差后余额元 全岗并补差元 票面上限并补差元 逐班所需原客户贡献元 实际利润 实车安全 经营验收",whole)
        save(pub,"02-价格压力","收货天数 代码 价格情景 分价分子 分价分母 元每计费吨未加价 采购元 补差元 补差前元 补差后元 全岗并补差元 补差班次",price)
        save(pub,"03-原容量","收货天数 代码 外部峰方mm3 外部峰重g 外部峰票 外部方限mm3 外部重限g 外部票限 超限并集秒 截单峰方mm3 截单峰重g 截单峰票 单窗方限mm3 单窗重限g 单窗票限 同时装车组峰 工时组数下界 触发封班次数",capacity)
        save(pub,"04-承运需求","收货天数 代码 使用班次 有调用自然日 峰日调用 峰窗调用 窗口缺班 日缺班 联合缺班 受影响票次 受影响净运费元 池日峰合计 池窗峰合计 仍需原客户贡献的班次",connections)
        save(pub,"05-结算边界","收货天数 代码 纯吨买方最高价元 纯吨承运商最低价元 逐班补差最高吨价元 原价承运商最低起收元 原价买方最高起收元 起收有无交集",boundary)
        save(pub,"06-期末截面","收货天数 代码 观察秒 全票次 截止已发 截止预计到站 截止待发 截止预计在途 48小时预计到站 72小时预计到站 96小时预计到站 120小时预计到站 期末预计到站净运费元 已发全程净运费元 实际签收",
             ([*k.split("_"),v["t"],v["n"],v["departed"],v["proxyArrived"],v["awaitingDeparture"],v["notArrived"],
                *[v["proxyWithin"][str(h)] for h in (48,72,96,120)],money(v["netAlreadyAtProxy"]),money(v["netAllIssued"]),"未核"]
              for k,v in stamp["cases"].items()))
        save(pub,"07-必要条件","收货天数 代码 限制 分组数 班数下界 不相交票数 车费下界元 含目标下界元 免等待预算元 车费缺口下界元 含目标缺口下界元",
             ([*k.split("_"),scope,v["groups"],v["trips"],v["independent"],money(v["fee"]),money(v["withGoal"]),
               money(item["freeWaitBudget"]),money(v["unmet"]),money(v["unmetGoal"])]
              for k,item in sup["necessary"].items() for scope,v in item["groups"].items()))
        tickets,buses=rows(r,"30_C4E")
        short={x["bus"]:{"cut":"超单窗额度","day":"超当日额度"}[x["reason"]]
               for x in read(r.get(EXTRA["rights"],"quota/30_C4E.json"))["blocked"]}
        save(restricted,"08-30天四小时逐票","零基行 仿真票 模板 到货日 线 点 渠道 风险 件数 登记重g 登记方mm3 订位方mm3 订位重g 到场秒 卸货开始秒 入库扫描秒 备好秒 移交开始秒 移交完成秒 截单秒 开始装车秒 装完秒 离场秒 截止秒 代理到站秒 班序 净运费元 合计运费元 移交元 等卸元 等移交元 等发车元 按量采购元 采购权 实车放行 实际签收 实收",byorder(tickets,short))
        save(restricted,"09-30天四小时逐班","班序 截单秒 发车秒 池序 池名 订位重g 订位方mm3 票数 装车秒 重限g 方限mm3 票限 工时限秒 净运费元 按量采购元 两端人工和查验元 车等元 补差前新增贡献元 补差元 至少需要原有贡献元 额度状态 真实合同 登记毛利",vehicles(buses,short))
        save(restricted,"10-固定额度缺口票","班序 票行 仿真票号 交接点 风险 原离场秒 净运费元 缺口类型",
             ([i,j,tickets[j]["order"],tickets[j]["point"],tickets[j]["risk"],tickets[j]["exit"],money(tickets[j]["net"]),why]
              for i,why in short.items() for j in buses[i]["ids"]))
        check(list(receipt.values())==[32,196,28,8,8,12,16,41334,10932,697],"table topology")
        dump(r.out/"table_counts.json",receipt)
if __name__=="__main__":
    run()
