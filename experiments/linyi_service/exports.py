"""Controlled CSV details for the research handover. No raw customer values or business keys."""
from collections import Counter
import csv
from hashlib import sha256
import json
from .archive import check,digest,CONTROL,dump
from .box_cycles import apportion

MONEY={'netFreightFen':'净运费代理','freightFen':'合计运费代理'}
CARRIERS={'LOOSE':'原封散件','SKID':'复核组托','TOTE':'周转箱','PALLET':'自动组托','BAG':'袋装笼',
           'COIL':'卷材托架','DRUM':'桶架','PANEL':'板材架','LONG':'长件架','ODD':'异形专具'}
WHY={'ISOLATE':'风险隔离','GENERIC':'宽泛货名','SHAPE':'专门货形待核','AMBIGUOUS':'语义歧义',
     'OTHER_BAG':'包袋额外复核','PALLET_WORD':'有托字线索','CASE_WORD':'有箱字线索',
     'DENSITY':'密度区间外','OVERSIZE':'尺寸超限','HEAVY':'单件质量超限','STOCK':'单批库存不足',
     'WHOLE':'整票未通过固定装车规则','NO_CUE':'缺指定干货线索','UNRESOLVED':'未解析',
     'REFERENCE':'历史参照条件未满足','FORM_LIMIT':'专具规则未通过','PACKAGING':'包装待核',
     'FILM':'缠膜未通过','GROUP':'分组未通过','HANDLING':'搬运待核'}


def text(value):
    if value is None:
        return ''
    if type(value) is bool:
        return '是' if value else '否'
    if isinstance(value,(tuple,list)):
        return '|'.join(text(v) for v in value)
    if isinstance(value,str):
        check(not value.lstrip().startswith(('=','+','-','@')) and '\n' not in value and '\r' not in value,'unsafe cell')
        return value
    check(type(value) in (int,float),'unexpected field')
    return str(value)


def encode(row):
    return json.dumps(row,ensure_ascii=False,separators=(',',':')).encode()+b'\n'


def table(folder,title,header,rows,expected=None):
    check(folder.resolve().is_relative_to(CONTROL.resolve()),'restricted output')
    folder.mkdir(exist_ok=True,parents=True)
    fields=header.split()
    check(len(fields)==len(set(fields)),'duplicate fields')
    path=folder/(title+'.csv')
    checksum=sha256();n=0
    with path.open('x',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(fields)
        for values in rows:
            row=list(map(text,values))
            check(len(row)==len(fields),title+' field count')
            writer.writerow(row)
            checksum.update(encode(row))
            n+=1
    reread=sha256();nr=0
    with path.open(encoding='utf-8-sig',newline='') as stream:
        src=csv.reader(stream)
        check(next(src)==fields,'readback columns')
        for row in src:
            reread.update(encode(row));nr+=1
    check(n>0 and nr==n and reread.digest()==checksum.digest() and (expected is None or n==expected),title+' readback')
    return dict(name=path.name,n=n,columns=len(fields),rowHash=checksum.hexdigest(),sha256=digest(path))


def branch(unit,arm):
    if not unit['trip']:
        return WHY.get(unit['reason'],unit['reason'])
    kinds={arm['units'][u]['carrier'] for u in unit['unitIds']}
    check(len(kinds)==1,'one family per ticket')
    return CARRIERS[next(iter(kinds))]


def unresolved(book,profiles):
    main=book['arms']['CHECK']
    selections=['BRIDGE','TRACE','CHECK','GENERIC','STRETCH']
    indexes={k:{r['id']:r for r in book['arms'][k]['orders']} for k in selections}
    for o in main['orders']:
        key=o['id'];tag=book['items'][key]
        if tag['oldReason']!='UNRESOLVED':
            continue
        profile=profiles['check'].get(key) or {}
        yield [key,o['lane'],o['stop'],o['side'],o['pieces'],o['weightG'],o['declaredMm3'],tag['group'],
           tag['hard'],tag['redFlags'],tag['generic'],tag['hint'],tag['ref'],profile.get('articleMm'),
           profile.get('maxPieceG'),profile.get('projectedFamily'),profile.get('columnCap'),profile.get('groupN'),
           *[branch(indexes[k][key],book['arms'][k]) for k in selections],o['reason'],o['zone'],o['handed'],
           o['trip'],o['timeS'],o['timeA'],len(o['unitIds']),o['tareG'],False]


FIELDS='scan inAt scanStart screen decision zoneAt hold assessed confirm handed inOut zoneOut queueAt reserved ready floorOut exit receiptProxy leadS leadA'.split()
PERIODS='outside receipt screen review reserve make collect supply approach gate dock load reviewWait put exam window transfer'.split()


def orders(book):
    for key,arm in book['arms'].items():
        for o in arm['orders']:
            yield [key,o['id'],o['lane'],o['stop'],o['side'],o['kind'],branch(o,arm),o['reason'],o['hard'],
               o['pieces'],o['weightG'],o['declaredMm3'],o['freightFen'],o['netFreightFen'],
               o['tareG'],o['zone'],o['trip'],o['unitIds'],*[o[k] for k in FIELDS],o['timeS'],o['timeA'],
               o['staffS'],*[o['segments'].get(k) for k in PERIODS],
               *[(o['shortage'] or {}).get(k) for k in ('STOCK','STAGE','STOCK+STAGE')],
               o['actualDelivery'],o['confirmedPenaltyFen'],o['released']]


def vehicles(book):
    for k,a in book['arms'].items():
        for v in a['trips']:
            f=v['account']
            yield [k,v['id'],v['stop'],v['bay'],v['mixed'],v['orders'],len(v['units']),v['slot'],
                *[v[s] for s in ('close','call','arrive','check','ready','back','exit','cargoWaitS','truckWaitS',
                    'gateQueueS','dockQueueS','loadingS','roadPairs','roadProxyS','arrivalProxy','unloadProxyS',
                    'earlyProxy','receiptProxy','lateProxy','grossG','tareG','declaredMm3','outerMm3','depthMm','areaMm2',
                    'timeS','timeA','tardyS')],
                *[v['projection'][s] for s in ('xMm','yMm','dxMm','dyMm','centered')],
                f['staffS'],f['commonS'],
                *[(f[s] or {}).get(x) for s in ('A','B') for x in ('n','freightFen','netFreightFen','staffS','allocatedS','costFen')],
                v['actualArrival'],v['promisedArrival'],v['actualVehicleProfit'],v['reportedVehicleMargin'],v['actualSafety'],v['release']]


def units(book):
    for k,a in book['arms'].items():
        for v in a['trips']:
            for j,(uid,x,y,z) in enumerate(v['placements'],1):
                u=a['units'][uid]
                yield [k,v['id'],j,uid.split('.')[0],uid,CARRIERS[u['carrier']],u['carrier'],
                   u['first'],u['last'],u['pieces'],u['netG'],u['tareG'],u['grossG'],u['declaredMm3'],
                   x,y,z,*u['mm'],u['liftMm'],u.get('articleMm'),u.get('grid'),u.get('fixture'),u.get('proof'),
                   u['pieces'] if u['carrier']=='LOOSE' else 1]


def cycles(book,trace):
    for k,a in book['arms'].items():
        bills={o['id']:o for o in a['orders']}
        for v in a['trips']:
            prev=v['back']
            for slot,(uid,x,y,z) in enumerate(v['placements'],1):
                o=bills[uid.split('.')[0]];u=a['units'][uid]
                roll=trace[k][uid];count=0
                for r in roll:
                    steps=[a['ops'][i] for i in r['opRows']]
                    check([op[1] for op in steps]==['POSITION','PRESENT','LOAD'] and all(op[0]==v['id'] for op in steps)
                          and prev<=steps[0][3]<steps[-1][4]<v['exit'],'cycle assignment')
                    prev=steps[-1][4]
                    check(r['first']==u['first']+count and r['last']>=r['first'],'carton sequence')
                    count+=r['last']-r['first']+1
                    net=apportion(o['weightG'],o['pieces'],r['first'],r['last']) if u['carrier']=='LOOSE' else u['netG']
                    yield [k,v['id'],slot,o['id'],uid,u['carrier'],r['cycle'],len(roll),r['first'],r['last'],
                        net,x,y,r['z'],r['top'],u['liftMm'],*[i+1 for i in r['opRows']],
                        *[q for step in steps for q in step[2:]],o['floorOut'],v['exit']]
                check(count==u['pieces'],'carton conservation')

def finance(book,reviews):
    for k,a in book['arms'].items():
        for mode,operators in reviews[k]['quotes'].items():
            for role,prices in operators.items():
                for q,cells in prices.items():
                    for v in a['trips']:
                        cell=cells[v['id']]
                        charge=book['quotes'][q]
                        income=sum(v['account'][s][mode] for s in ('A','B') if v['account'][s] is not None)
                        check(income-charge==cell['freightProxyFen'] and
                              income-charge-v['account']['staffS']==cell['combinedFen'],'revenue versus contribution')
                        ok=v['timeS'] and v['projection']['centered']
                        yield [k,v['id'],MONEY[mode],role,cell['owner'],q,charge,cell['shared'],income,
                            *[cell[f] for f in ('targetFen','freightProxyFen','pMinFen','pMaxFen','feasible','maxCFen',
                                'additionalFen','combinedFen')],v['timeS'],v['projection']['centered'],ok and cell['feasible'],
                                cell['actualDirectPass'],cell['reportedVehiclePass'],False]


def buyers(book,purchases):
    for k,a in book['arms'].items():
        for v in a['trips']:
            info=purchases[k][v['id']]
            for mode,quotes in info['cases'].items():
                for q,g in quotes.items():
                    for basis,b in g['bases'].items():
                        yield [k,v['id'],MONEY[mode],q,book['quotes'][q],basis,*info['shares'][basis],g['incomeFen'],
                            g['maximumBidFen'],g['sellerRevenueNeededFen'],g['outsideRequirementFen'],b['chargeFen'],b['buyerFen'],b['buyerPositive'],
                            b['remainingRevenueFen'],v['timeS'],v['projection']['centered'],g['sellerProfit'],g['availableSpace'],
                            g['buyerAndSellerVerified'],False]


def serial(book,field):
    for k,a in book['arms'].items():
        for j,row in enumerate(a[field],1):
            yield [k,j,*row]


def generate(out,book,profiles,trace,reviews,purchases):
    r=book['receipt'];arms=book['arms']
    folder=out/'数据表'
    n=sum(len(a['trips']) for a in arms.values())
    b=sum(len(a['orders']) for a in arms.values())
    u=sum(len(a['units']) for a in arms.values())
    stock=sum(len(a['stock']) for a in arms.values())
    def make(*args):
        return table(folder,*args)
    files=[
        make('01_原未解析817票去向',
             '研究票 线 点 货源 件 登记克 登记立方毫米 线索组 旧拦截 风险码 宽泛名 提示 历史参照 假设件尺寸毫米 假设最大件克 预判类型 每组上限 预判组数 BRIDGE TRACE CHECK GENERIC STRETCH 主情景未发原因 主情景复核区域 主情景移交秒 主情景车次 扫描准时 到场准时 生成货位数 新增皮重克 真实放行',
             unresolved(book,profiles),817),
        make('02_全队列票账',
             '情景 研究票 线 点 货源 处理类型 处置 原因码 风险阻断 件 登记克 登记立方毫米 合计运费分 净运费分 新增皮重克 复核区域 车次 货位清单 '
             '估计到场秒 收货区准入秒 模拟扫描开始秒 扫描结束秒 初审决策秒 复核区占位秒 送核完成秒 复核完成秒 移交窗口秒 移交完成秒 收货区释放秒 复核区释放秒 申请预留秒 整票预留秒 齐货秒 备货场释放秒 离场秒 参考交接秒 扫描至离场秒 到场至离场秒 '
             '按扫描准时 按到场准时 直接人秒 场外等待秒 收货至扫描秒 扫描至初审秒 回线前复核秒 预留等待秒 制备秒 集货秒 取号秒 叫车至抵门秒 抵门至门检秒 门检至倒车秒 倒车至离场秒 待核区排队秒 移交路径送核秒 移交路径复核秒 等移交窗口秒 移交处理秒 仅库存不足秒 仅工位不足秒 两者同时不足秒 实际交付秒 已知罚款分 真实放行',
             orders(book),b),
        make('03_逐车清单和交接',
             '情景 车次 点 月台 双方拼车 票清单 货位数 供号 关单秒 叫车秒 抵门秒 门检完成秒 全车齐货秒 倒车开始秒 离场秒 货等车秒 车等货秒 门检排队秒 等台秒 靠台作业秒 '
             '道路参考样本数 参考运输秒 参考到站秒 目的站作业秒 最早参考交接秒 中位参考交接秒 最晚参考交接秒 含具克 新增皮重克 登记立方毫米 外廓立方毫米 纵深毫米 占地平方毫米 全车扫描准时 全车到场准时 扫描迟票数 '
             '质心X毫米 质心Y毫米 纵偏毫米 横偏毫米 通过投影筛查 总人秒 共同人秒 A票数 A合计分 A净分 A直接人秒 A分摊人秒 A人时费分 B票数 B合计分 B净分 B直接人秒 B分摊人秒 B人时费分 实际到站秒 承诺到站秒 实际单车利润分 报表单车毛利分 实际安全 真实放行',
             vehicles(book),n),
        make('04_货位与装具',
             '情景 车次 位次 研究票 单元 类型 类型码 始件 末件 件数 净克 皮克 含具克 登记立方毫米 X毫米 Y毫米 Z毫米 长毫米 宽毫米 高毫米 举升毫米 假设单件毫米 码放网格 假设专具 证据类型 进厢次数',
             units(book),u),
        make('05_逐箱与逐具进厢',
             '情景 车次 位次 研究票 单元 类型码 循环序号 本位总循环数 始件 末件 本次货物净克 货位X毫米 货位Y毫米 承托Z毫米 顶Z毫米 举升毫米 对位工序号 交接工序号 进厢工序号 '
             '对位申请秒 对位开始秒 对位完成秒 对位设备 交接申请秒 交接开始秒 交接完成秒 交接设备 进厢申请秒 进厢开始秒 进厢完成秒 进厢设备 整票释放秒 离场秒',
             cycles(book,trace),r['totalCycles']),
        make('06_逐车经营结算',
             '情景 车次 代理口径 混合车指定经营方 本车经营方 车费档 车费分 是否混装 合计代理收入分 目标分 合并收入减车费分 支付下限分 支付上限分 经营条件可成立 最高车费分 最小额外收入分 两方合并贡献分 全车扫描准时 通过投影筛查 联合条件通过 实测直接利润达标 登记毛利达标 真实放行',
             finance(book,reviews),n*2*2*4),
        make('07_向外部采购舱位',
             '情景 车次 代理口径 车费档 车费分 计价依据 占比分子 占比分母 代理收入分 最大支付分 经营人所需整车收入分 按买方上限支付仍需收入分 示例支付分 买方贡献分 买方贡献为正 按示例支付仍需收入分 全车扫描准时 通过投影筛查 卖方真实利润分 可用余舱 双方均已验证 真实放行',
             buyers(book,purchases),n*2*4*6),
        make('08_原生工序','情景 工序号 作业主体 工序 申请时点秒 开始时点秒 结束时点秒 设备与岗位',
             serial(book,'ops'),r['totalOps']),
        make('09_资源占用','情景 记录号 持有者 设备或岗位 获取秒 释放秒',serial(book,'locks'),r['totalLocks']),
        make('10_装具库存','情景 记录号 时点秒 装具 变动量 余额 研究票或补给',serial(book,'stock'),stock)]
    dump(out/'数据表校验.json',files)
    return files
