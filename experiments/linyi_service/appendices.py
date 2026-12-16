"""Tabular supplements contain aggregate results only."""
import csv
from .archive import check,digest
from .charts import BASES,NAMES
from .margin_reference import WINDOWS,SUBSETS,LABELS as REFERENCE

SUPPLEMENTS=('01-scenarios','02-work','03-resources','04-clocks','05-settlement','06-purchase','07-scale','08-bounds','09-price-reference')
LABELS=('情景总表','工序时长','资源占用','双时钟截面','逐情景经营核算','外购舱位','历史规模对照','数量与收入边界','经营参照与车费替代误差')
MONEY={'netFreightFen':'净运费代理','freightFen':'合计运费代理','settledLineFen':'结算干线费规模参照'}
STEPS={
'UNLOAD':'收货卸车','SCAN':'入库扫描','REVIEW':'初审','PUT':'送复核区域','EXAM':'复核','REPACK':'复量重组',
'FEEDIN':'直接交料','REJOIN':'复核回线','HANDOFF':'责任移交','ADMIT':'输送接料','DWS':'称重测量扫码','FEED':'输送',
'CELL':'工位接料','SUPPLY':'补空托料仓','ISSUE':'出空托','ASSEMBLE':'机械码托','RECYCLE':'托盘工序回收',
'FILM':'缠膜','RELEASE':'移交接驳台','CART':'自动导引车搬运','TRANSFER':'龙门交接','RETURN':'导引车空返',
'FORM_SETUP':'专具准备','FORM_PICK':'专具取放','FORM_FIX':'专具固定','FORM_TRANSFER':'专具穿梭',
'GAUGE':'复尺','BUILD':'归组','BIND':'闭盖或固定','DOLLY':'接驳转运','BOOK':'接单响应','INBOUND':'进场行驶',
'CHECKIN':'门检','BACK':'倒车靠台','PREPARE':'开厢准备','ACCEPT':'双方共验','POSITION':'对位','PRESENT':'交接承托',
'LOAD':'进厢落位及返回','SECURE':'固定复核','EXIT':'仓门离场'}
ROLES=dict(RFID='入库扫码',REVIEW='初审岗',STAGE='线边位',BELT='输送线',DWS='量检设备',CELL='码托工位',
    MAG='空托料仓',ARM='机械臂',LIFT='升降机',WRAP='缠膜机',PAD='接驳台',AGV='自动导引车',GANTRY='龙门机',
    TABLE='专具台',TECH='专具岗',RIG='吊具',SHUTTLE='穿梭车',DOCK='装车口',YARD='场内通道',PARK='候位',
    GATE='门岗通道',FORK='进厢搬运设备',INSPECTOR='验车岗',RECV='收货口',PORTER='收货搬运岗',MOVER='搬运机',
    EXPERT='复核岗',ISOTECH='隔离岗',ISOMOVER='隔离搬运机',RETURNBAY='移交口',BENCH='复尺台',GAUGE='量具',
    HAND='复尺岗',PACKBOT='重组设备',LID='闭盖设备',CARTON='箱件工位',DOLLY='接驳车',HOIST='组托吊具',
    CARRIER='货源共验岗')


def table(folder,i,header,rows):
    fields=header.split()
    check(len(fields)==len(set(fields)),'duplicated header')
    path=folder/(SUPPLEMENTS[i-1]+'.csv')
    data=[]
    for r in rows:
        check(len(r)==len(fields) and not any(isinstance(x,str) and x.lstrip().startswith(('@','+','-','=')) for x in r),
              'invalid columns '+path.name)
        data.append(['' if x is None else str(x) for x in r])
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(fields);w.writerows(data)
    with path.open(encoding='utf-8-sig',newline='') as f:
        check(data and list(csv.reader(f))==[fields,*data],'table readback')
    return dict(rows=len(data),columns=len(fields),name=path.name,sha256=digest(path))


def measures(d):
    for k,r in d['reports'].items():
        b=r['base'];q=r['finance']['netFreightFen']['A']['mid'];m=d['metrics'][k]
        yield [k,NAMES[k],d['matched'][k]['vs'],b['n'],b['shipped'],b['newN'],b['transferred'],b['onTimeS'],
          b['onTimeA'],b['trips'],b['mixed'],b['centered'],b['allOnTime'],q['eligibleBills'],q['jointBills'],
          b['staffS'],b['unshippedS'],q['partialOperatingFen'],b['leadMedianS'],b['leadP95S'],m['lastS'],
          *[round(m['ratios'][field],8) for field in ('netMass','payload','declared','envelope','areaUsedInBody','areaOfAdmission')],
          *[m['waits'][field]['total'] for field in ('cargoWaitS','truckWaitS','gateQueueS','dockQueueS','loadingS')]]


def work(d):
    for k,ops in d['work'].items():
        check(all(op in STEPS for op in ops),'unknown operation')
        for op,label in STEPS.items():
            if op in ops:
                r=ops[op]
                yield [k,op,label,r['n'],r['min'],r['max'],r['total'],r['queues'],' / '.join(r['resources'])]


def equipment(d):
    for k,r in d['checks'].items():
        last=d['metrics'][k]['lastS']
        for asset,c in r['leases']['roles'].items():
            yield [k,asset,ROLES[asset],c['capacity'],c['serviceS'],c['lockedS'],c['lockedIdleS'],c['peakService'],
                   c['peakLocked'],c['personS'],last,round(c['lockedS']/(last*c['capacity']),8)]


def clocks(d):
    for k,values in d['snap'].items():
        for h,r in values['cuts'].items():
            count=r['counts']; work=r['work']
            yield [k,h,r['cutS'],*[count[f] for f in ('notArrived','outsideAwaitingAdmission','insidePending',
                   'normallyExited','externalHandoff','scanStarted','staged')],
                   *[r['clocks'][z][p][f] for z in ('estimatedArrival','simulatedScanStart')
                     for p in ('denominator','overdue') for f in ('pending','normallyExited','externalHandoff')],
                   work['directPersonS'],work['forkEffectiveS']]


def settlement(d):
    for k,r in d['reports'].items():
        for field,parties in r['finance'].items():
            for role,fees in parties.items():
                for q,z in fees.items():
                    yield [k,MONEY[field],role,q,*[z[g] for g in ('chargeFen','vehicleCostFen','mixed','positiveTrips',
                       'grossTargetTrips','financeTrips','financeBills','eligibleTrips','eligibleBills','jointTrips',
                       'jointBills','arriveJointBills','unshippedCostFen','partialOperatingFen','minimumNewRevenueFen',
                       'bestCeilingFen')]]


def purchased(d):
    for k,fields in d['purchase'].items():
        for field,prices in fields.items():
            for q,v in prices.items():
                for basis,m in v['bases'].items():
                    yield [k,MONEY[field],q,d['quotes'][q],BASES[basis],v['buyerHasFunds'],m['positive'],m['bills'],
                         m['positiveAfterScreen'],m['billsAfterScreen'],m['originalArrivalAlso'],m['totalChargeFen'],
                         m['totalBuyerFen'],v['sumMaximumBidFen'],v['sumMinimumOtherRevenueFen'],None,None]


def history(d):
    source=d['scales']['history']
    for k,v in [('CHECK',d['scales']['check']),*[(k,v) for k,v in source.items() if 'prior_priced' in k]]:
        for f,x in v['typical'].items():
            yield [k,v['n'],v.get('registered_17_5'),v.get('three_pass'),v.get('multi_task_batches'),
                  f,x['n'],x['unknown'],x['median']]


def proof(d):
    for label,levels in [('scheduled',d['relaxed']['frontiers']['sent']),('all',d['relaxed']['frontiers']['all']),
                         ('mixed',{k:{'kept':p} for k,p in d['cert']['mixed'].items()})]:
        for level,tests in levels.items():
            for test,fields in tests.items():
                for f,total in fields.items():
                    for tier,row in total['quotes'].items():
                        yield [label,level,test,MONEY[f],tier,d['quotes'][tier],total['groups'],total['bills'],
                           total['revenueFen'],total['requiredVehicles'],total['highestGroupFen'],*[row[k] for k in
                           ('fundableVehicles','requiredFen','globalGapFen','sumGroupGapFen','groupsShort',
                            'billsInShortGroups','groupsNoVehicle','billsNoVehicle','possibleBillsUpper','excludedAtLeast')]]


def price_reference(d):
    for w in WINDOWS:
        window=d['reference']['windows'][w]
        for s in SUBSETS:
            p=window[s]
            q=p['actualFeeVsFixed']
            r=p['residual']
            yield [REFERENCE[w],REFERENCE[s],window['n'],window['unpriced'],p['n'],p['triple'],
                   p['scalePass']['n'],p['documentedSameLength'],p['tripleWithinSameLength'],
                   p['priceMedianFen'],p['medianAbsoluteErrorFen'],d['reference']['priceFen'],
                   *[q[k] for k in ('original','replaced','both','neither','lost','gained','flipped')],
                   p['reportedVsActualFee']['flipped'],p['reportedVsFixed']['flipped'],r['equal'],r['medianFen'],
                   *[p['scalePass']['typical'][k] for k in ('tickets','kg','m3','车费合计','运费','单车毛利')]]


def write(folder,d):
    folder.mkdir(parents=True)
    return [table(folder,i,h,fn(d)) for i,(fn,h) in enumerate([
      (measures,'情景 名称 对照 全票 发运 原未解析发运 移交 扫描准时票 到场准时票 车次 混合车 投影通过车 扫描全车及时车 整车初筛票 联合通过票 直接人秒 移交人秒 已列余额分 扫描中位秒 扫描P95秒 结束秒 登记重率 含具重率 登记方率 外廓方率 厢内地板率 净地板率 货等车总秒 车等货总秒 门检排队总秒 等台总秒 装车口总秒'),
      (work,'情景 工序 含义 发生数 最短秒 最长秒 服务秒合计 排队秒合计 资源组合'),
      (equipment,'情景 资源 含义 数量 作业秒 持有秒 持有等待秒 作业峰值 持有峰值 直接人秒 观察窗秒 持有率'),
      (clocks,'情景 截面 截面秒 未到 场外 在仓 离场 已移交 已开扫 备货占位 到场钟待办分母 到场钟离场分母 到场钟移交分母 到场钟待办超时 到场钟离场超时 到场钟移交超时 扫描钟待办分母 扫描钟离场分母 扫描钟移交分母 扫描钟待办超时 扫描钟离场超时 扫描钟移交超时 直接人秒 叉装设备作业秒'),
      (settlement,'情景 代理口径 混合车经营方 档位 每车分 车费总分 拼车数 合并贡献为正车次 合并收入减车费达标车次 满足经营车次 满足经营票数 整车初筛车次 整车初筛票数 联合车次 联合票 到场联合票 移交人时费分 已列余额分 追加收入下限分 最佳车费上限分'),
      (purchased,'情景 代理口径 价格档 每车分 计价基准 有买方支付额度车次 买方正车次 买方正票数 叠加扫描和投影车次 叠加扫描和投影票数 到场也通过票数 购位支出合计分 买方余额合计分 买方支付上限总分 其他收入至少总分 外部利润核实 余舱核实'),
      (history,'分组 样本数 明确17点5米批次 三项达标 多批任务所涉批次 字段 有值数 未知数 中位数'),
      (proof,'范围 分组 约束 代理或规模参照 价格档 车费分 组数 票数 合计分 最少车辆 最高组金额分 可负担车次上界 所需分 总额缺口分 逐组缺口合计分 不足整组数 不足组内票数 一车也不够组数 一车也不够组票数 覆盖票数上界 至少遗漏票数'),
      (price_reference,'发车时间窗 分类 该时窗总批数 该时窗缺价 本组有价 三项均过 三项均过且重方符合模拟量级 登记17点5米 三项及重方且登记17点5米 车费中位分 替代绝对误差中位分 固定车费分 原达标 固定价达标 均达标 均未达标 原过改未过 原未过改过 价差改判 仅改毛利口径改判 同改价格和口径改判 原差额等于登记毛利 原差额减登记毛利中位分 三项及重方中位票数 中位千克 中位方 中位车费分 中位运费分 中位登记毛利分')
    ],1)]
