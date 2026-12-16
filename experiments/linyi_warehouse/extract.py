"""Derive reversible CSV views from private sealed ledgers. No personal or customer fields."""
import csv
import json
from .batch import check

STEPS=dict(zip(
    "SCAN REVIEW ADMIT DWS FEED CELL SUPPLY ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER BOOK INBOUND CHECKIN BACK PREPARE POSITION PRESENT LOAD FORM_PRESENT FORM_LOAD SECURE EXIT".split(),
    "入仓扫描 货性复核 上料 量方称重 分拣输送 工位对接 补充空托 分离供托 吸取码托 空盘回收 缠膜贴标 辊筒接驳 潜伏搬运 龙门落位 空车回位 专具就位 逐件取放 约束固定 整具移载 外调确认 车辆来仓 门岗检查 倒车靠台 月台准备 叉具定位 龙门交托 叉装入厢 专具交接 整具进厢 固定复核 驶离仓门".split(),strict=True))
STAFF=("REVIEW","TECH","INSPECTOR")
PHASE={"timely":"按时","atWave":"关单已赶不上","laterOffer":"推迟取得车源后赶不上","afterCall":"取得车源后发生额外等待"}


def safe(v):
    if v is None:
        return ""
    if isinstance(v,str):
        check(not v.lstrip().startswith(("=","-","+","@")),"unsafe CSV text")
    if isinstance(v,(list,dict,tuple)):
        return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return str(v)


def csv_table(path,headers,rows):
    headers=headers.split()
    path.parent.mkdir(exist_ok=True,parents=True)
    values=[[safe(z) for z in x] for x in rows]
    check(len(headers)==len(set(headers)) and all(len(x)==len(headers) for x in values),"CSV shape "+path.stem)
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f,quoting=csv.QUOTE_ALL)
        w.writerow(headers)
        w.writerows(values)
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        r=csv.reader(f)
        check(next(r)==headers and list(r)==values,"CSV readback")
    return len(values)


def detailed(folder,source,row,book,access,windows):
    totals={}
    def make(name,headers,rows):
        totals[name]=csv_table(folder/(name+".csv"),headers,rows)
    p=source["params"]
    orders={b["id"]:b for b in row["orders"]}
    units={u["id"]:u for b in source["tickets"] for u in b["units"]}
    by_id={b["id"]:b for b in source["tickets"]}
    by_trip={t["id"]:t for t in row["trips"]}
    make("分流与时间节点","模拟票号 线路 研究点 分流 留置原因 留置位置 入仓估计秒 扫描完秒 分流秒 整票预留秒 整票就绪秒 留置秒 车次 离场秒 48小时界线秒",
         ([k,by_id[k]["lane"],by_id[k]["stop"],*[r[f] for f in ("kind","reason","holdArea","scan","screen","decision",
             "reserved","ready","hold","trip","exit")],r["scan"]+p["deadlineS"]] for k,r in orders.items()))
    jobs=sorted(row["ops"],key=lambda x:(x[3],x[4],x[0]))
    make("逐项作业","主体 作业代码 工序 入队秒 开始秒 完成秒 等待秒 服务秒 同时占用的资源 直接人工秒",
          ([who,code,STEPS[code],q,a,b,a-q,b-a," | ".join(r),(b-a)*sum(x.split(".")[0] in STAFF for x in r)]
           for who,code,q,a,b,r in jobs))
    make("资源持有","主体 实例 持有起点秒 释放秒 占用秒",
         ([who,device,a,b,b-a] for who,device,a,b in sorted(row["locks"],key=lambda v:(v[1],v[2]))))
    make("载具库存","仿真秒 载具 变动数 余额 主体",row["stock"])
    make("逐位装卸","车次 单元 载具 装序 逆序卸序 入厢起秒 入厢止秒 沿车长近门端毫米 沿车长深端毫米 外廓长宽高毫米 单侧最小毫米 上方最小毫米 沿前进方向余量毫米 与已装单元间隔毫米 卸出时与留车单元间隔毫米 净克 载具包装克 合计克 登记体积立方毫米 件数 第一件 末件 等效单件长宽高毫米",
        ([a["trip"],a["unit"],a["carrier"],a["loadRank"],a["unloadRank"],*a["loadIntervalS"],a["x"],a["far"],
          a["envelopeMm"],*[a["marginsMm"][key] for key in ("sideEach","liftPlusTop","forward")],
          a["loadGapsMm"],a["unloadGapsMm"],*[units[a["unit"]][key] for key in
          ("netG","tareG","grossG","declaredMm3","pieces","first","last","articleMm")]] for a in access))
    make("迟发分解","车次 模拟票号 本票48小时界线秒 同车最早界线秒 关单秒 实际取得供给秒 离场秒 取得供给后的必经服务秒 车次最迟取得供给秒 最迟可用波次秒 取得供给后额外等待秒 票级判断 车级判断",
        ([trip,b,orders[b]["scan"]+p["deadlineS"],*[w[k] for k in
          ("firstDueS","closeS","callS","exitS","minimumS","latestCallS","lastWaveS","nonServiceS")],
          PHASE[f],PHASE[w["phase"]]] for trip,w in windows.items() for b,f in w["perTicket"].items()))
    make("车次费用与交接","车次 研究点 全部票 票侧登记运费分 历史单票毛利合计分 历史缺单票毛利数 历史结算干线分 非负车费仍可能达标 最高容许车费分 实际车费分 实际差额分 上报单车毛利分 实际利润分 车到门至离场秒 车等货秒 齐货等门检秒 货等车到门秒 月台占用秒 固定复核人工秒 登记路时样本数 登记时差最小秒 登记时差中位秒 登记时差最大秒 无排队卸车假设秒 无排队交接估计秒 承诺到达秒 真实到达秒 真实签收秒 真实送达准时",
        ([k,by_trip[k]["stop"]," | ".join(by_trip[k]["orders"]),*[r[f] for f in
            ("freightFen","sourceTicketGrossFen","missingTicketGross","sourceSettledLineFen","nonnegativeQuoteCouldMeet",
             "maxQuoteFen","vehicleQuoteFen","grossProxyFen","reportedVehicleGrossFen","actualProfitFen","totalGateS",
             "truckWaitS","cargoWaitS","cargoWaitBeforeArrivalS","loadingDockS","sharedOperatorS","historicalN")],
          *[r[f]-by_trip[k]["exit"] for f in ("proxyMin","proxyArrival","proxyMax")],
          *[r[f] for f in ("unloadServiceS","proxyReceiptNoQueue","promisedArrival","actualArrival","actualReceipt","onTimeDelivery")]]
         for k,r in book["trips"].items()))
    make("资源用量","资源类型 容量 作业次数 活动秒 持有秒 前72小时活动秒 前72小时持有秒 前72小时供给秒",
        ([k,*[r[f] for f in ("capacity","operations","activeS","occupiedS","activeCutS","occupiedCutS","capacityS")]]
        for k,r in book["resources"]["byRole"].items()))
    summary=book["summary"]
    check(totals["分流与时间节点"]==len(orders)==summary["orders"] and
          totals["逐位装卸"]==summary["handledUnits"] and totals["迟发分解"]==summary["shipping"]["n"]
          and totals["车次费用与交接"]==len(by_trip)==summary["trips"],"private table denominators")
    check(sum((b-a)*sum(x.split(".")[0] in STAFF for x in r) for _,_,_,a,b,r in jobs)==summary["humanS"],
          "staff hours")
    return totals


def screens(folder,profiles,tickets):
    return csv_table(folder/"专具形态核验.csv",
        "模拟票号 名称线索 形态 形成单元 研究车通过 单元数 等效单件毫米 方案筛查问题 研究车筛查问题 净克 载具包装克 合计克 真实适用性",
        ([k,tickets[k]["hint"],profile,a["built"],record["eligible96"],a["unit_count"],a.get("article_mm"),
          a["issues"],(a["vehicle_reasons"] or {}).get("9.6米"),a["net_g"],a["tare_g"],a["gross_g"],a["actual_suitability"]]
         for k,v in profiles.items() for profile,record in v.items() for a in [record["screen"]]))
