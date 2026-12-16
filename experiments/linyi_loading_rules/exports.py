"""CSV audit series and the exact data used by the offline figure."""
import csv
import io
from itertools import groupby
from .physical import prepare,need,risks
from .layouts import lines_for


def money(n):
    if n is None: return ""
    return ("-" if n<0 else "")+f"{abs(n)//100}.{abs(n)%100:02d}"


def encode(rows):
    s=io.StringIO(newline="")
    w=csv.writer(s,lineterminator="\r\n")
    n=None
    for row in rows:
        if n is None: n=len(row)
        need(n==len(row) and all(not isinstance(v,str) or not v.startswith(("=","+","@","\t","\r"))
                                 for v in row),"csv row")
        w.writerow(row)
    return s.getvalue().encode("utf-8-sig")


def vals(obj,s):
    return [obj[k] for k in s.split()]


def column_records(x,prepared):
    """One row for each pillar. Embedded layers have the original position, mass and time."""
    log=x["positions"]
    if not log:
        return []
    need(len(log)==len(prepared),"pillar units")
    pillars=[]
    pressures=[0]*8
    rank={}
    for (xx,yy),items in groupby(zip(log,prepared),lambda pair:tuple(pair[0][2:4])):
        layers=[]
        parts=[]
        z=0
        for row,u in items:
            i,j,_,_,h,l,w,d,g,index=row
            need(z==h and (i,j,l,w,d,g)==(u["order"],u["seq"],*u["mm"],u["g"]),"layer replay")
            rank.setdefault(i,len(rank)+1)
            layers.append([j+1,h,d,g,u["work"]])
            parts.append(u)
            z+=d
        need(len({u["order"] for u in parts})==1,"mixed vertical")
        score=risks([dict(items=parts,mm=[l,w,z])])
        for k,v in enumerate(score):
            pressures[k]=pressures[k]+v if k<5 else max(pressures[k],v)
        pillars.append([xx,yy,l,w,index+1,rank[i],layers,score[1],score[2],*score[5:]])
    need(pressures==x["geom"]["pressure"] and len(rank)==x["tickets"] and
         len(pillars)==x["geom"]["columns"],"pressure log")
    return pillars


def scene_set(mode,rows,ps,model,records,lots):
    data=[]
    packed=[]
    for x in rows:
        if x["mm"]==4200:
            lot=lots[x["group"]-1]["lot"]
            packed=prepare(lines_for(lot["ids"],ps,model,records),mode)
        p=x["geom"]
        cash=x["money"]
        data.append(dict(state=x["state"],geom=p["code"],row=p["rows"],depth=p["depth"],n=p["units"],
            columns=p["columns"],stacked=p["stacked"],mass=p["mass"],cube=p["cube"],pressure=p["pressure"],
            floor=x["floorBps"],weight=x["massBps"],volume=x["volumeBps"],slack=x["slack"],cg=p["cg"],
            save=cash["save"] if cash else None,noRefund=cash["noRefund"] if cash else None,
            worked=cash["marginStar"] if cash else None,plan=column_records(x,packed)))
    return data


def lot_rows(rows):
    for code,allrows in rows.items():
        for row in allrows:
            geom=row["geom"]
            m=row["money"]
            a=geom["pressure"] or [None]*8
            yield [code,*vals(row,"group day stop tickets pieces mm state clock"),geom["code"],
                   *vals(geom,"depth rows units columns stacked mass cube seconds"),
                   *vals(row,"slack massBps volumeBps floorBps"),*a,
                   money(row["net"]),money(row["fee"]),
                   *([money(v) for v in vals(m,"marginA marginB marginStar save noRefund breakEven")] if m else [""]*6),
                   "未知","否"]


GATES={"L1":"单件原箱候选","LM":"散件原组合","B1":"单件组包候选","BM":"多件组合",
       "K":"保留底托","F":"保留专架","PHYSICAL":"物性待核","IDENTITY":"身份待核","STANDARD":"内容与包装待核",
       "EXPERT":"专项复核","ISO":"隔离"}


def tables(f,ps,records,drivers,scenes,detail,opportunities):
    csvs={}
    def put(name,head,rows):
        csvs[name+".csv"]=[head.split(),*rows]

    put("01_模板处置","序号 类型 处置 说明 件 登记克 登记mm3 净额元 见托盘字样 见箱类字样 易碎提示 装具数 皮重克 增量mm3 材料元 允许原箱实证 必须打托实证 实测承压 实际固定",
        ([r["j"]+1,r["gate"],GATES[r["gate"]],r["plan"],r["pieces"],r["weightG"],r["declaredMm3"],money(r["netFen"]),
          *(int(v) for v in vals(r["clues"],"palletHint caseHint fragileHint")),r["units"],r["tareG"],r["addMm3"],
          money(r["modelPackFen"]),*(["未知"]*4)] for r in records))
    put("02_包装分账","代号 涉及模板 涉及流票 减重克 减体积mm3 材料少支元 释放人秒 购位明细下降元 补差增加元 采购少支元 整班工资元 较原包装少支元 结余元 较直接委托元",
        ([*vals(r,"box templates changed grossRemovedG cubeRemovedMm3"),money(r["materialSaving"]),r["jobSeconds"],
          *(money(v) for v in vals(r,"priceDrop floorRise cashOnSlot payroll gain profit againstExt"))] for r in f["books"].values()))
    put("03_摆法对比","代码 比较基准 车长mm零为合并 总数 装入及原时钟通过 不重复货组 新增 退步 共同通过 使用叠放 倾覆超界 仅临界 具间提示 全退省钱 毛利三千 最小时间余量秒",
        ([r["code"],r["versus"] or "基线",*vals(r,"mm total eligible uniqueLots new lost common appliedStack uprightAlert criticalOnly higherAlert saved target tightestSlackS")]
         for s in f["layouts"].values() for r in [s,*s["fleet"]]))
    put("04_逐组核查","代码 货组 日 网点 票 件 车长mm 结果 时钟 空间 所需长度mm 排 具 柱 叠放上具 克 外廓mm3 装具作业秒 时效余量秒 载重万分比 容积万分比 底面万分比 界面 超界 临界 底面提示 具间提示 前向02最大N 前向04最大N 前向06最大N 净额元 车价元 A元 B元 作业后元 全退增益元 零退增益元 增益打平运价元 绑定凭据 放行",lot_rows(scenes))
    put("05_共同组合","代码 基准 同时通过 较前缩短 较前延长 占地变小 占地变大 新出现倾覆提示 消除提示 两者均提示 向前剩余需求增加04 向前剩余需求降低04 新增组合有提示 现金改善 现金变差 现金不变",
        (vals(r,"code old common lessDepth moreDepth lessArea moreArea raised removed bothAlert moreDemand lessDemand addedAlert moreMoney lessMoney sameMoney")
         for r in f["common"].values()))
    put("06_跨日必要条件","范围 代码 车长mm 票 扫描起点 A三千 省钱 两者联合 再限作业保本 再限作业三千 余下网点 车费元 A上界元 公司增量上界元 作业后上界元 必要车费上限元 压力车费上限元",
        ([*vals(r,"scope mode length tickets windows net cheaper pre floorZero floorTarget"),"、".join(r["points"]),
          *(money(v) for v in vals(r,"fee bestA bestCash bestStar jointFee targetFee"))] for r in f["bounds"]["rows"]))
    put("07_同点复核","代码 车长mm 剩余重叠行 含日内重复 同模板只计一次过A 每日首票 原班通知锁定 原班离场锁定 去掉前三 去掉第一 去掉第二 去掉第三 原向离散宽度 转向离散宽度",
        (vals(s,"mode mm opportunities repeat onceA first_base call_base exit_base without3_base without1Only_base without2Only_base without3Only_base window_fixed window_rotated")
         for s in f["follow"]["rows"]))
    put("08_底货逐次","日 加装净额元 原班可退元 票级省支元 原货多等元 到站多等元 目的站加支元 全退增量元 零退增量元 保证正增量最少退元 车A元 车B代理元 扣作业后元 本地余秒 底货代理余秒",
        ([v["day"],*(money(x) for x in vals(v,"net refund ticket")+vals(v["extra"],"baseWait stopWait unloadLabor")+
                 vals(v,"combined combinedZero minimumRefund truckA truckBProxy workProxy")),*vals(v,"localSlack baseSlack")]
        for v in f["purchase"]["visits"]))
    put("09_底货填充","日 代码 填充百分比 单纯长度至少万分比 底货占长mm 新货占长mm 余长mm 结果 倾覆提示 全退增量元",
        ([*vals(r,"day mode fill minimumBps"),r["preload"]["mm"][0],r["geom"]["depth"],r["spareMm"],r["geom"]["code"],
            sum(r["geom"]["pressure"][1:3]) if r["positions"] else "",money(r["frozen"])] for r in detail["fill"]))
    put("10_另叫整车","日 车长mm 空间 车费元 门岗元 到站停时元 到站人工元 全退增量元 零退增量元 该新车A元 该新车B元 作业后元",
        ([x["day"],v["mm"],v["geom"]["code"],*([money(n) for n in vals(v["finance"],"fee gate stop destinationLabor full noRefund AFen BFen afterWorkFen")] if v["finance"] else [""]*9)]
            for x in detail["separate"] for v in x["fleet"]))
    put("11_撤回与额外耗时","阶段 每端多用秒 每票退费百分比 原发车时限内 交接延迟秒 五次新增支出元 五次实际退款元 五次增量元 按秒用工增量元 有正增量次数 最低单次增量元 逐车最低作业后元",
        ([r["stage"],*vals(r,"seconds refundPct"),"是" if r["timely"] else "否",r["closingDelay"],
            *(money(v) for v in vals(r,"charged refund allFull allDirect")),r["positive"],money(r["minFull"]),money(r["lowest"])]
           for r in f["delay"]["grid"]))
    put("12_经营责任","情景 本地票 原货票 加装票 仍委托票 原货净额元 本地净额元 公司总收入元 公司总成本元 公司结余元 固定车短缺 合并车型短缺 真实供应",
        ([k,*vals(s,"localTickets baseTickets own external"),*(money(v) for v in vals(s,"baseNetFen localNetFen revenueFen costFen profitFen")),
          *vals(s,"fixedShort classShort"),"未知"] for k,s in [("EXT",f["anchors"]["ext"]),("LOCAL",f["anchors"]["ext"]["localAttempt"]),*f["anchors"]["cases"].items()]))
    put("13_合同规格","代号 厢长mm 内宽mm 内高mm 门宽mm 门高mm 载重克 模型单程元 响应秒 配置台数 真实性",
        ([v["code"],*v["mm"],*v["door_mm"],v["payload_g"],money(v["cost_fen"]),v["response_s"],v["quantity"],"假设"] for v in drivers))
    put("14_跨日重叠行","范围 代码 车长mm 网点 窗口始秒 实含末秒 票 净额上界元 免支上界元 作业后车费前上界元 联合上界元 必要车费上限元 压力车费上限元",
        ([*r[:7],*(money(v) for v in r[7:])] for r in opportunities))
    put("15_原批责任","原批 原票 原车长mm 记录异常 净额元 运输费元 A元 B元 隐含扣项元 假设大车A元 B代理元 扣作业后元 超重克 超容mm3 是否进入底货 候选权责",
        ([*vals(r,"batch tickets originalLengthMm"),"、".join(r["historicalIssues"]),
          *(money(v) for v in vals(r,"netFen originalFeeFen originalAFen originalBFen residualFen AFen BFen afterWorkFen")),
           r["massGapG"],r["cubeGapMm3"],"是" if r["admitted"] else "否","未核"] for r in f["anchors"]["contracts"]))
    put("16_原班补差","场景 原班序号 原账单元 新账单元 明细下降元 被补差吸收元 实省元",
        ([k,b["bus"]+1,money(b["old"]),money(b["new"]),money(b["priceDrop"]),money(b["priceDrop"]-b["netDrop"]),
          money(b["netDrop"])] for k,q in f["paired"].items() for b in q["bills"]))
    put("17_候选货箱","模板序号 处置 装具序号 件数 外长mm 外宽mm 外高mm 内件估长mm 内件估宽mm 内件估高mm 货重克 皮重克 举升mm 定位秒 提供秒 装车秒 禁压 假设允许原箱 实测",
        ([r["j"]+1,r["gate"],k+1,u["pieces"],*u["mm"],*u["articleMm"],u["netG"],u["tareG"],u["liftMm"],
          *vals(u["times"],"POSITION PRESENT LOAD"),int(r["topProhibited"]),"C36/C65" if r["gate"]=="L1" else "C65" if r["gate"]=="B1" else "否","未知"]
         for p,r in zip(ps,records,strict=True) if r["cohort"]=="STRICT" for k,u in enumerate(p["units"])))
    return csvs


def payload(f,spec,ps,model,records,drivers,scenes,lots,visits,table):
    layout={m["code"]:scene_set(m,scenes[m["code"]],ps,model,records,lots) for m in spec["scenarios"]}
    batches=[dict(id=r["group"],**{k:r[k] for k in ("day","stop","tickets","pieces","net")},
                  work=r["geom"]["seconds"]+415) for r in scenes["S"][::5]]
    exports={k:encode(v).decode("utf-8-sig") for k,v in table.items()
             if k[:2] in ("02","03","05","06","07","08","09","10","11","12","13")}
    return dict(version=spec["version"],revision=1,release=False,modes=spec["scenarios"],trucks=drivers,
                batches=batches,layout=layout,labels=GATES,byGate=f["census"]["byGate"],sales=f["anchors"]["ext"],
                records=f["layouts"],books=f["books"],common=f["common"],fees=f["anchors"]["feeLimits"],
                buy=f["purchase"],costs=f["delay"],limits=f["bounds"]["rows"],focus=f["follow"],
                fill=visits["fill"],exports=exports)
