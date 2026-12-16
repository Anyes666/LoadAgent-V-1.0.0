"""Machine-readable delivery, one alias namespace per simulation arm. No external publication."""
from collections import Counter,defaultdict
from csv import writer,reader
from datetime import datetime,timedelta
from pathlib import Path
import re
from .archive import check, digest, DESIGN, CONTROL, read

ORIGIN=datetime.fromisoformat(DESIGN['day'])
SEGMENTS={
 'upstream':'入口外待卸','unloadQueue':'卸货与候扫','screen':'扫描','review':'初审','zoneQueue':'等分区额度',
 'put':'移入复核区','examine':'专项复核','repack':'复量重组','awaitReceiver':'等接收确认','handoff':'异常交接',
 'reservation':'等载具与暂存位','rejoin':'回线交料','feed':'转入作业线','workcell':'组具与转运','collect':'同车集齐',
 'waitVehicle':'货等车','waitBay':'等月台','dock':'靠台与装车'}
CARRIERS={'BAG':'袋装笼','DRUM':'桶架','COIL':'卷材托架','PALLET':'普通托','LONG':'长材架','PANEL':'板材架','ODD':'异形架'}
OPERATIONS={'SCAN':'入库扫描','REVIEW':'准入初审','UNLOAD':'接货卸车','PUT':'移入复核区','EXAM':'专项复核','REPACK':'复量重组',
 'FEEDIN':'交给作业线','REJOIN':'回线交料','HANDOFF':'异常责任移交','ADMIT':'输送线接件','DWS':'量方称重',
 'FEED':'供件','CELL':'定位','ISSUE':'供托','SUPPLY':'补空托','ASSEMBLE':'抓取码托','RECYCLE':'回收',
 'FILM':'缠膜','RELEASE':'接驳','CART':'小车接托','TRANSFER':'转入暂存','RETURN':'小车空返',
 'FORM_SETUP':'准备专具','FORM_PICK':'逐件装具','FORM_FIX':'固定复核','FORM_TRANSFER':'专具入位',
 'BOOK':'预约响应','INBOUND':'车辆进场','CHECKIN':'门检','BACK':'倒车靠台','PREPARE':'装车准备','POSITION':'叉车定位',
 'PRESENT':'龙门交托','FORM_PRESENT':'穿梭交具','LOAD':'普通托进厢','FORM_LOAD':'专具进厢','SECURE':'固定复核',
 'EXIT':'驶离仓门','PARTITION':'安装隔板','BEAM':'安装层梁'}
ROLES={'RFID':'入库扫描位','REVIEW':'初审员','STAGE':'暂存位','BELT':'输送线','DWS':'量方台','CELL':'组托单元',
 'MAG':'托盘库','ARM':'机械臂','LIFT':'升降机','WRAP':'缠膜机','PAD':'接驳台','AGV':'搬运车','GANTRY':'龙门架',
 'TABLE':'专具台','TECH':'专具技工','RIG':'装具机','SHUTTLE':'穿梭车','DOCK':'月台','YARD':'场内通道',
 'PARK':'候车位','GATE':'门岗','FORK':'叉装车','INSPECTOR':'固定检查员','RECV':'收货位','PORTER':'搬运员',
 'MOVER':'搬运设备','EXPERT':'复核员','ISOTECH':'隔离员','ISOMOVER':'隔离搬运设备','RETURNBAY':'退接口'}


def at(v):
    return (ORIGIN+timedelta(seconds=v)).strftime('%Y-%m-%d %H:%M:%S') if v is not None else None


def write_table(path,header,rows):
    """Header plus positional check, no calculated spreadsheet formulas."""
    path.parent.mkdir(parents=True,exist_ok=True)
    columns=header.split() if isinstance(header,str) else header
    check(len(columns)==len(set(columns)),'ambiguous column')
    def safe(val):
        if type(val) is str:
            check(not val.lstrip().startswith(('=','-','+','@')) and '\n' not in val and '\r' not in val,'invalid field')
        if type(val) is bool:
            return '是' if val else '否'
        return val
    count=0
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        sink=writer(f)
        sink.writerow(columns)
        for row in rows:
            check(len(row)==len(columns),'columns '+path.name)
            sink.writerow([safe(x) for x in row])
            count+=1
    with path.open(encoding='utf-8-sig',newline='') as r:
        got=reader(r)
        check(next(got)==columns and sum(len(row)==len(columns) for row in got)==count,'row count or header')
    return dict(rows=count,sha256=digest(path),columns=len(columns))


def export_public(folder,summaries,costs,diagnostics,pairs):
    tables={}
    def table(name,columns,values):
        tables[name]=write_table(folder/(name+'.csv'),columns,values)
    table('01_全样本','情景 名称 对照 总票 正常离场 退接 旧版留置 其中回线 自动 专具 单元数 车次 单票车 到场48h内 扫描48h内 扫描迟发 全样本扫描按时率 72h离场 末车离场 末次移交 装载外廓比 申报容积比 总载重比 登记货重公斤 载具公斤 车内辅件公斤 皮重高于货重票 离场票登记运费元 离场票登记净运费元 零报价达标车次 真实毛利覆盖车次 现场放行',
          ([k,s['name'],s['control'],s['n'],s['shipped'],s['transferred'],s['uncredited'] if k=='BASE' else None,s['reentry'],
            s['automatic'],s['assisted'],s['units'],s['trips'],s['vehicles']['single'],s['deadline']['A']['onTime'],
            s['deadline']['S']['onTime'],s['deadline']['S']['late'],s['deadline']['S']['pAll'],s['snapshots'][2]['shipped'],
            at(s['lastExit']),at(s['lastTransfer']),s['measures']['outerShare'],s['measures']['declaredShare'],s['measures']['grossShare'],
            *[s['measures'][a]/1000 for a in ('netG','tareG','mountG')],s['aboveNet'],
            s['commercial']['attached']['freightFen']/100,s['commercial']['attached']['netFreightFen']/100,
            s['commercial']['grossZeroQuoteCount'],s['commercial']['actualMarginCoverage'],False] for k,s in summaries.items()))
    table('02_时效截面','情景 小时 起算锚点 正常离场 异常移交 旧版留置 在处理 按时离场 已经迟发 逾期仍处理 逾期外部移交未报运输 逾期旧版留置 未到期且未发 尚未起钟 逾期暴露票数 暴露票秒',
          ([k,t['at']//3600,label,*[t[f] for f in ('shipped','external','legacy','inProcess')],
               *[t[a+f] for f in ('OnTime','Late','OpenOver','ExternalOver','LegacyOver','Pending','NotStarted','Exposure','ExcessS')]]
           for k,x in summaries.items() for t in x['snapshots'] for a,label in [('A','估计到场'),('S','模拟入库扫描')]))
    table('03_岗位设备','情景 观察窗 截止秒 岗位 角色 人工 数量 总可用秒 服务秒 占用秒 占用未服务秒 占用峰值 占用比例 人秒',
          ([k,label,w['toS'],role,ROLES[role],v['human'],*[v[f] for f in
            ('capacity','capacityS','serviceS','lockedS','lockedIdleS','peakLocked','lockedShare','personS')]]
           for k,d in costs.items() for label,w in [('72小时',d['fixed72h']),('至作业结束',d['fullOperations'])]
           for role,v in w['byRole'].items()))
    table('04_收入边界','情景 分组 票面字段 组数 槽位车次下界 零车费仅总额上界 再加票数约束上界 收入缺口下界元 最大组登记额元',
          ([k,method,field,r['groupCount'],r['minVehicles'],r[b]['maxAtZero'],r[b]['ticketCountBound'],r[b]['deficitFen']/100,
            r[b]['maxGroupFen']/100] for k,w in diagnostics.items() for method,r in w['bounds'].items()
           for b,field in [('freightFen','合计运费'),('netFreightFen','净运费')]))
    table('05_载具敏感性','情景 类型 票数 单元数 登记公斤 纯面积公斤 一半固定公斤 全固定公斤 纯面积附重高票 一半固定附重高票 全固定附重高票',
          ([k,CARRIERS.get(family,'全部'),r['tickets'],r['units'],*[r[i]/1000 for i in ('netG','minG','centralG','fixedG')],
            *[r[i] for i in ('heavyMin','heavyCentral','heavyFixed')]]
          for k,x in diagnostics.items() for family,r in x['mass'].items()))
    table('06_共同票等待差','情景 对照 共同票 增加出仓 减少出仓 提前票 不变票 推迟票 共同票到场时效改善票 共同票到场时效恶化票 共同票扫描时效改善票 共同票扫描时效恶化票 共同票总时长差秒 '+
          ' '.join(v+'差秒' for v in SEGMENTS.values()),
          ([k,x['control'],x['common'],x['added'],x['removed'],x['earlier'],x['equal'],x['later'],x['A']['gained'],x['A']['lost'],
            x['S']['gained'],x['S']['lost'],x['leadDeltaS'],*[x['stageDeltaS'].get(n,0) for n in SEGMENTS]] for k,x in pairs.items()))
    return tables

def export_controlled(folder,apps,ledgers,stock):
    check(folder.resolve().is_relative_to(CONTROL.resolve()),'private tables location')
    tables={}
    def table(name,columns,values):
        tables[name]=write_table(folder/(name+'.csv'),columns,values)
    def all_rows(name):
        for k,x in ledgers.items():
            for row in x[name]:
                yield k,row
    def events(name):
        for k,x in apps.items():
            for v in x[name]:
                yield k,v
    fields=('scan','scanStart','decision','inAt','inOut','zoneAt','hold','assessed','confirm','handed','zoneOut','queueAt',
            'reserved','ready','exit','deadlineA','deadlineS','earlyProxy','receiptProxy','lateProxy')
    times='到场估计 模拟扫描 初审结束 占收货位 释放收货位 预留异常区 入异常区 复核完成 确认接收 外部接收完成 释放异常区 请求暂存 预留暂存 全票就绪 离场 到场起算期限 扫描起算期限 交接回看早值 交接回看中值 交接回看晚值'
    table('07_票据','情景 研究票号 线 点 终态分流 原因 适用拦截 宽泛词 假设回线 处置区 车次 件数 单元数 登记克 申报立方毫米 假设附重克 '+times+
          ' 到场至离场秒 扫描至离场秒 到场按时 扫描按时 合计运费分 净运费分 登记结算干线费分 登记单票毛利分 实际罚款分 客户交付',
          ([k,r['id'],r['lane'],r['stop'],r['kind'],r['reason'],r['risk'],r['generic'],r['reentry'],r['holdArea'],r['trip'],
            r['pieces'],r['unitCount'],r['weightG'],r['declaredMm3'],r['tareG'],*[at(r.get(f)) for f in fields],
            *[r[f] for f in ('leadA','leadS','onTimeA','onTimeS','freightFen','netFreightFen','settledLineFen',
                               'reportedTicketFen','confirmedPenaltyFen','customerDelivered')]] for k,r in all_rows('orders')))
    table('08_停留分解','情景 研究票号 工序段 名称 起秒 止秒 历时秒',
          ([k,q['id'],name,SEGMENTS[name],b,e,e-b] for k,q in all_rows('orders') for name,b,e in q['segments']))
    table('09_车次','情景 车次 车型 交接点 月台 预约编号 票数 单元数 票号列表 单元列表 关单 呼叫 到门 门检完成 齐货 倒车开始 离场 门外等秒 车等货秒 货等车秒 等月台秒 月台服务秒 关单后待供秒 货重克 载具克 辅件克 总重克 限重克 外廓立方毫米 限容立方毫米 装载外廓比 申报体积比 载重比 地板排长比 隔板数 层梁数 合计运费分 净运费分 合计车费上限分 净额车费上限分 报表单车毛利分 实际车费分 历史配对数 运输回看秒 卸货秒 交接秒 回看到达 回看交接 实际签收 实发',
          ([k,r['id'],r['vehicle'],r['stop'],r['bay'],r.get('slot'),len(r['orders']),len(r['units']),'|'.join(r['orders']),
            '|'.join(r['units']),*[at(r[name]) for name in ('close','call','arrive','check','ready','back','exit')],
            *[r[name] for name in ('outsideS','truckWaitS','cargoWaitS','dockQueueS','serviceS','afterCloseS','netG','tareG',
                    'mountG','grossG','payloadG','outerMm3','limitMm3','outerShare','declaredShare','massShare','lengthShare')],
            len(r['dividers']),len(r['decks']),*[r[name] for name in ('freightFen','netFreightFen','grossRoomFen','netRoomFen',
                   'reportedVehicleMarginFen','actualQuoteFen','roadPairs','roadProxyS','laneServiceS','receiptS')],
            at(r['arrivalProxy']),at(r['receiptProxy']),at(r['actualReceipt']),r['clearedForRelease']] for k,r in all_rows('trips')))
    table('10_车内位置','情景 车次 装载序 单元 研究票号 类型 件数 起件 止件 登记克 附重克 长mm 宽mm 高mm 近门Xmm 左侧Ymm 底面Zmm 前置安装',
          ([k,tr['id'],n,key,key.rsplit('.',1)[0],CARRIERS[u['carrier']],u['pieces'],u['first'],u['last'],u['netG'],u['tareG'],
            *u['mm'],x,y,z,'独立层梁' if n in tr['decks'] else '隔板' if n in tr['dividers'] else None]
            for k,tr in all_rows('trips') for n,(key,x,y,z) in enumerate(tr['placements'],1) for u in [apps[k]['units'][key]]))
    table('11_作业流水','情景 主体 动作 名称 排队秒刻 开始秒刻 结束秒刻 排队时长秒 服务时长秒 资源实例',
          ([k,who,name,OPERATIONS[name],q,s,e,s-q,e-s,'|'.join(dev)] for k,(who,name,q,s,e,dev) in events('ops')))
    table('12_资源占用','情景 主体 资源实例 资源名称 开始秒刻 结束秒刻 占用秒',
          ([k,who,asset,ROLES[asset.split('.')[0]],s,e,e-s] for k,(who,asset,s,e) in events('locks')))
    table('13_仓容变动','情景 区域 秒刻 计容立方毫米 重量克 票位 限容立方毫米 限重克 限票位',
          ([k,zone,*s,*v['cap']] for k,x in ledgers.items() for zone,v in (x['zones'] or {}).items() for s in v['timeline']))
    table('14_载具库存','情景 秒刻 载具 类型 变化量 余额 主体',
          ([k,sec,label,CARRIERS[label],d,b,owner] for k,data in stock.items() for sec,label,d,b,owner in data))
    return tables
