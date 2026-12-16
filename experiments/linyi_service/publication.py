"""Generate a Chinese manuscript, six non-identifying diagrams and nine read-back appendices."""
from pathlib import Path
from shutil import copytree
import re
import sys
from experiments.linyi_operations import reader
from .archive import Run,OPS,HERE,ROOT,DOC,WH,read,check,attest,digest,dump,walk,parent,STUDY
from . import charts,appendices,edition

TITLE='临沂零担承运与结算研究'


def fix(path,s):
    with path.open('x',encoding='utf-8',newline='\n') as f:
        f.write(s)


def extract_example(study,trace):
    arm=study['arms']['CHECK']
    chosen=next(u for v in arm['trips'] for u in v['units'] if arm['units'][u]['carrier']=='LOOSE'
                and arm['units'][u]['pieces']==3)
    rows=trace['CHECK'][chosen]
    ops=arm['ops']
    base=ops[rows[0]['opRows'][0]][3]
    boxes=[dict(z=row['z'],top=row['top'],intervals=[[ops[k][3]-base,ops[k][4]-base]
               for k in row['opRows']]) for row in rows]
    check(len(boxes)==3 and boxes[0]['z']==20 and boxes[-1]['top']+20==arm['units'][chosen]['mm'][2],
          'worked cycle')
    return dict(boxes=boxes,duration=boxes[-1]['intervals'][-1][1])


def collect(t,h,reference):
    hp,_,hm=t.source(h,'handover',['browser.json','build.json','exports.json','replay.json'])
    data={k:read(hp/(k+'.json')) for k in ('browser','build','exports','replay')}
    e=hm['evidence']
    files=['work','snapshots','scales','metrics','effects','fields','certificate','relaxed']
    ep,_,em=t.source(e,'evidence',[k+'.json' for k in files])
    data.update({k:read(ep/(k+'.json')) for k in files})
    data['snap']=data['snapshots'];data['cert']=data['certificate']
    ref,_,z=t.source(reference,'reference',['reference.json'])
    check(z['evidence']==e and z['review']==em['review'] and z['input_run']==hm['input_run'],'reference identity')
    data['reference']=read(ref/'reference.json')
    rp,rv,rm=t.source(hm['review'],'review',['result.json','summary.json','matched.json','study.json','CHECK.json'])
    vp,vc,vm=t.source(hm['verified'],'verify',['receipt.json','checks.json','cycles.json'])
    ip,_,_=t.source(hm['input_run'],'inputs',['income.json','summary.json','historical.json','clues.json'])
    dp,_,_=t.source(hm['diagnosed'],'diagnose',['cargo.json','purchase.json','historical.json','freight.json','recount.json'])
    lp,_,lm=t.source(hm['limits'],'limits',['limits.json'])
    fp,_,fm=t.source(em['fault'],'fault',['defect.json'])
    sp,_,sm=t.source(vm['revision'],'spec',['permission.json'])
    for name in fm['panels']+vm['panels']:
        t.source(name,'native',['engine.json','panel.json'])
    t.pin('protocol',STUDY/'inputs/frozen.json',vm['protocol_sha256'],'original contract')
    t.pin('C1',sp/'permission.json',sm['outputs']['permission.json'],'correction')
    runs={'输入':hm['input_run'],'首次原生 A':fm['panels'][0],'首次原生 B':fm['panels'][1],
       '逐箱偏差证据':em['fault'],'修订前冻结':vm['revision'],'修订原生 A':vm['panels'][0],
       '修订原生 B':vm['panels'][1],'C1 时钟与实物':hm['verified'],'票车及经营':hm['review'],
       '独立复算':hm['diagnosed'],'时效必要条件':hm['limits'],'规模与边界':e,'车费替代核对':reference,'受控交付':h}
    stamps={k:attest(name) for k,name in runs.items()}
    t.m.update(delivered=h,runs=runs)
    receipt=read(vp/'receipt.json')
    check(em['review']==rm['run_id']==lm['review']==hm['review'] and hm['correction']==receipt['correction']=='C1'
          and receipt['fault']==em['fault'] and read(fp/'defect.json')['originalClause']=='FAIL','evidence parents')
    study=read(rv/'study.json')
    check(study['receipt']==receipt and digest(rv/'study.json')==data['build']['payload'],'offline source')
    data.update(reports=read(rp/'summary.json'),matched=read(rp/'matched.json'),receipt=receipt,checks=read(vp/'checks.json'),
       summary=read(ip/'summary.json'),history=read(ip/'historical.json'),clues=read(ip/'clues.json'),
       income=read(ip/'income.json'),cargo=read(dp/'cargo.json'),purchase=read(dp/'purchase.json'),
       hist=read(dp/'historical.json'),limits=read(lp/'limits.json'),raw=read(rp/'result.json'),
       runs=runs,quotes=study['quotes'],example=extract_example(study,read(vc/'cycles.json')))
    quotes=read(rv/'CHECK.json')['quotes']['freightFen']
    cases=[v for v in study['arms']['CHECK']['trips'] if v['timeS'] and v['projection']['centered']
           and quotes['A']['low'][v['id']]['feasible']]
    check(len(cases)==1 and len(cases[0]['orders'])==4,'illustrative price case')
    charge={k:quotes[k]['low'][cases[0]['id']] for k in ('A','B')}
    check([(x['pMinFen'],x['pMaxFen'],x['maxCFen']) for x in charge.values()]==
          [(416200,499891,203691),(0,2707,224207)],'payment endpoints')
    dump(t.out/'evidence.json',dict(manifests=stamps,illustration=data['example'],beforeC1='RETIRED',
            noRelease=True,noOptimization=True))
    return data


def anchors(d):
    """Fail closed if any headline identity, scope or numerical reference has drifted."""
    c=d['reports']['CHECK'];q=c['base'];m=d['metrics']['CHECK'];a=c['alerts'];v=d['checks']['CHECK']
    x=c['finance']['netFreightFen']['A']['mid']; cert=d['cert'];history=d['scales']['history']
    f=d['relaxed']['frontiers'];fx=d['effects']['CHECK']
    def same(x,**want):
        check(all(x[k]==value for k,value in want.items()),'manuscript '+str(list(want)))
    same(q,n=1399,shipped=459,newN=348,transferred=940,trips=105,mixed=71,onTimeS=304,onTimeA=204,
         allOnTime=51,centered=97,staffS=1714324,unshippedS=752238,grossG=175807000,tareG=30736000,
         areaMm2=1015767750,outerMm3=1118616158125,leadMedianS=131015,leadP95S=243972)
    same(x,projectedOut=24,lateVehicle=230,economicOut=205,eligibleBills=205,eligibleTrips=50,
         centeredBills=435,timeSBills=210,jointBills=0,partialOperatingFen=-72803524)
    same(m['qualifying817'],ownScan=193,bills=348,qualifiedTimeAndProjection=119)
    same(d['summary']['branches']['check']['full'],aboveNet=56,units=926)
    same(d['cargo']['CHECK']['oldForms'],n=37,weightG=4305000,tareG=11483700,heavier=35)
    same(a,isolated=321,masked=100,lastExit=522818)
    same(a['supplyQueue']['intersections'],STAGE=1163626,STOCK=11574688,**{'STOCK+STAGE':910845})
    same(a['outside'],peakOrders=922)
    same(d['limits']['CHECK']['S']['conditionedOnReady'],readyBeyond=14,firstCloseBeyond=108,earliestExitBeyond=112)
    same(d['limits']['CHECK']['A']['conditionedOnReady'],readyBeyond=160,firstCloseBeyond=255,earliestExitBeyond=255)
    same(d['limits']['CHECK']['S'],missLowerBound=6);same(d['limits']['CHECK']['A'],missLowerBound=49)
    same(v['capacity']['zones']['FLOOR'],peak=[349032090,49729300,153])
    same(v['cycles'],cycles=1026,looseRuns=213,looseColumns=113)
    same(fx['removedAcceptance'],affectedTrips=36,ordersWithMultiple=49,missing=100,multiUnits=66)
    same(fx,eligibleBefore=209,eligibleAfter=205,dForkS=9938,identicalPlaces=True)
    same(fx['exit'],earlier=11,later=341,same=107)
    same(d['hist']['groups']['all']['all_three'],n=88,all_pass=33,mixed=35)
    same(history['prior_priced'],n=27,three_pass=9,registered_17_5=0)
    ref=d['reference']['windows']
    same(ref['prior'],n=30,unpriced=3)
    same(ref['later'],n=64,unpriced=4)
    same(ref['undated'],n=1,unpriced=0)
    same(ref['all']['priced']['residual'],positive=85,negative=0,equal=3,medianFen=45987)
    same(ref['prior']['unique'],n=14,triple=8)
    same(ref['prior']['uniqueMatched'],n=10,triple=5,documentedSameLength=0)
    peer=ref['prior']['uniqueMatched']['scalePass']
    same(peer,n=3)
    same(peer['typical'],tickets=44,kg=34720,m3=95.55,运费=1200000,车费合计=780000,单车毛利=416280)
    same(ref['prior']['priced']['actualFeeVsFixed'],lost=1,gained=1,original=10,replaced=10)
    same(ref['later']['priced']['actualFeeVsFixed'],lost=8,gained=5,flipped=13,n=60)
    same(ref['later']['priced']['reportedVsFixed'],flipped=17)
    same(ref['later']['priced'],medianAbsoluteErrorFen=115000)
    same(ref['later']['uniqueMatched']['actualFeeVsFixed'],n=20,flipped=6,lost=3,gained=3)
    same(d['history']['windows']['48h'],none=743,single=288,multiple=368,excess_batches=4,balanced_batches=0)
    same(d['fields']['maxFixedTripFen'],netFreightFen=285500,freightFen=525300)
    same(d['matched']['TWELVE']['timeS'],gained=68,lost=6)
    same(d['matched']['TWELVE']['leadS'],shorter=406,longer=53)
    same(d['matched']['BUFFER'],sameOrders=True,sameTrips=True,sameOperations=True,sameStock=True)
    for k,sent,trips,small in [('BRIDGE',111,40,0),('TRACE',208,48,97),('CHECK',459,105,348),
             ('GENERIC',641,139,530),('SEPARATE',459,172,348),('TWELVE',459,166,348),
             ('STRETCH',440,113,329),('BUFFER',459,105,348)]:
        row=d['reports'][k]
        same(row['base'],shipped=sent,trips=trips,newN=small)
        same(row['finance']['netFreightFen']['A']['mid'],jointBills=0)
        same(d['effects'][k]['replacement'],missing=0,status='PASS')
    same(f['sent']['stop']['single']['netFreightFen'],requiredVehicles=37,highestGroupFen=731900)
    same(f['sent']['lane']['single']['netFreightFen'],highestGroupFen=798800)
    same(f['sent']['pool']['single']['freightFen'],requiredVehicles=26,revenueFen=7604053)
    same(f['all']['stop']['registration']['netFreightFen']['quotes']['mid'],possibleBillsUpper=942,
         groupsShort=15,billsInShortGroups=596)
    same(cert['sent']['stop']['netFreightFen']['bounds']['target'],upperFen=395143,twiceKFen=600000)
    same(cert['sent']['pool']['netFreightFen']['bounds']['half'],upperFen=576786)
    same(cert['sent']['pool']['freightFen']['bounds']['mid'],upperFen=942327)
    same(cert['mixed']['pool']['netFreightFen'],requiredVehicles=39,revenueFen=28274100)
    same(cert['mixed']['pool']['freightFen'],requiredVehicles=39,revenueFen=38561253)
    same(cert['mixed']['pool']['netFreightFen']['quotes']['mid'],globalGapFen=11895900,fundableVehicles=27)
    check([z['revenueFen']//z['requiredVehicles']-cert['targetFen'] for z in
           (cert['mixed']['pool'][key] for key in ('netFreightFen','freightFen'))]==[424976,688750],
           'whole-batch charge ceilings')
    same(d['quotes'],low=120000,mid=730000)
    check(d['example']['duration']==330 and
          [x['intervals'] for x in d['example']['boxes']]==[[[t,t+8],[t+8,t+34],[t+34,t+110]] for t in (0,110,220)],
          'carton illustration timing')
    same(cert['mixed']['pool']['freightFen']['quotes']['mid'],globalGapFen=1608747,fundableVehicles=37)
    same(cert['mixed']['stop']['netFreightFen']['quotes']['mid'],possibleBillsUpper=865)
    same(d['purchase']['CHECK']['netFreightFen']['mid'],sumMinimumOtherRevenueFen=103551391)
    same(d['replay'],trips=888,cycles=7005,conditions=14208,orders=11192,charges=42624,rejectedColumnReplay=True)
    same(d['browser'],status='PASS',network=0,errors=0,warnings=0,badChecksum='REJECTED')

def markdown(d):
    text=(HERE/'study.md').read_text(encoding='utf8')
    def entries(rows):
        return '\n'.join('| '+' | '.join(map(str,row))+' |' for row in rows)
    def table(label,headers,rows,align=1):
        nonlocal text
        fields=headers.split()
        records=list(rows)
        check(all(len(row)==len(fields) for row in records),'article table width')
        text=text.replace('{{'+label+'}}',entries([fields,['---']*align+['---:']*(len(fields)-align),*records]))
    car=d['cargo']['CHECK']['carriers']
    table('CARRIER_TABLE','主情景新增路径 票 件 货位 登记kg 新增kg 扫描准时票 到场准时票',
      [[label,x['bills'],f"{x['pieces']:,}",x['units'],f"{x['massG']/1000:,.0f}",f"{x['tareG']/1000:,.1f}",x['timeS'],x['timeA']]
       for kind,label in [('SKID','复核托盘'),('LOOSE','原封散件'),('TOTE','周转箱')] for x in [car[kind]]])
    table('CUT_TABLE','时点 场外 在仓 已移交 正常离场 已开始扫描 已占备货位',
          [[h,*[n[f] for f in ('outsideAwaitingAdmission','insidePending','externalHandoff','normallyExited',
               'scanStarted','staged')]] for t,h in [('24h','24 小时'),('48h','48 小时'),('72h','72 小时'),('last','清场')]
                for n in [d['snap']['CHECK']['cuts'][t]['counts']]])
    history=d['scales']['history']
    def historic():
        for k,label in [('prior_priced','截点前有价批次'),('prior_priced_all_pass','三项均达标'),
                        ('prior_priced_unique_task','任务只出现一次'),('matched_prior_priced','同点有价批次'),
                        ('matched_prior_priced_all_pass','同点且三项达标'),('CHECK','模拟发运车次')]:
            r=d['scales']['check'] if k=='CHECK' else history[k]
            mid=lambda x:r['typical'][x]['median']
            yield [label,r['n'],mid('tickets'),mid('pieces'),f"{mid('kg'):,.1f}",f"{mid('m3'):,.3f}",
                   f"{mid('net_freight_fen' if k=='CHECK' else 'freight_fen')/100:,.2f}"]
    table('HISTORY_TABLE','各列中位数 样本 票 件 登记kg 登记m³ 运费或净代理元',historic())
    text=text.replace('同一发货部门、目的部门组合在','历史行用车批的登记运费，模拟行用本车净运费代理。历史各组重叠，同点只核到达部门。模拟车次的中位票量仅 3 票、登记质量 0.70 吨，截点前有价登记批次为 38 票、26.06 吨。差距同时反映样本、批次、目的点与准入规则，不能归于某一个作业环节。\n\n同一发货部门、目的部门组合在')
    table('REFERENCE_TABLE','登记发车时点 批数 有价 原达标 替代后达标 失去达标 新增达标 判定改变',
      [[name,r['n'],r['priced']['n'],*[z[key] for key in ('original','replaced','lost','gained','flipped')]]
       for w,name in [('prior','4 月 1 日前'),('later','4 月 1 日起'),('undated','发车时点缺失'),('all','合计')]
       for r in [d['reference']['windows'][w]] for z in [r['priced']['actualFeeVsFixed']]])
    cell=d['purchase']['CHECK']['netFreightFen']['mid']['bases']
    table('PURCHASE_TABLE','中价净代理 买方正余额车次 再过整车初筛 涉及票数 全部采购支出元',
      [[name,z['positive'],z['positiveAfterScreen'],z['billsAfterScreen'],f"{z['totalChargeFen']/100:,.2f}"]
       for k,name in charts.BASES.items() for z in [cell[k]]])
    table('CASE_TABLE','情景 发运 移交 车次 扫描准时 到场准时 初筛票 联合票',
      [[charts.NAMES[k]+' '+k,b['shipped'],b['transferred'],b['trips'],b['onTimeS'],b['onTimeA'],v['eligibleBills'],v['jointBills']]
       for k,r in d['reports'].items() for b,v in [(r['base'],r['finance']['netFreightFen']['A']['mid'])]])
    money=lambda n:f"{n:,.2f}".replace('-','−')
    text=text.replace('{{CASH_ROWS}}',entries([[f"{cost/100:,.0f} 元",
       *[money(d['reports']['CHECK']['finance'][m]['A'][q]['partialOperatingFen']/100) for m in ('netFreightFen','freightFen')]]
        for q,cost in d['quotes'].items()]))
    rr=d['receipt'];js=d['replay'];browser=d['browser']
    table('VERIFY_TABLE','检查项目 核对结果',[
       ['逐票输入','1,399 条逐行复核。817 条原未解析票全部保留。实测扫描与实测三边均无记录'],
       ['旧流程复现',f"整份 RETURN 对象与 {rr['panels'][0]['legacyEvents']:,} 个原生时钟点逐项相同。248 票、234 趟，扫描准时 209 票"],
       ['八项新情景',f"{rr['totalOps']:,} 次工序、{rr['totalLocks']:,} 段资源持有、{js['units']:,} 个货位、{rr['totalCycles']:,} 次进厢循环"],
       ['跨实现复核',f"Python 独立复核并与页面计算核对 {js['conditions']:,} 个经营条件、{js['charges']:,} 个购位金额。{js['trips']:,} 条模拟车次记录来自重复队列"],
       ['本地浏览器',f"Chrome {browser['browser'].split('.')[0]}，五种宽度、五个视图。断网运行、双向追踪、逐箱回放、导出回读和错误校验拒绝均通过"],
       ['执行范围',f"C1 原生两组 {rr['seconds']:.2f} 秒，含首次失败语义运行共 {rr['originalPlusRetestS']:.2f} 秒，低于 900 秒总预算。未运行优化算法"],
       ['证据缺口','无实物安全、场内实测时钟、外部余舱和真实经营收支验证。实际放行关闭']],2)
    table('RUN_TABLE','环节 封存批次',[(label,'`'+name+'`') for label,name in d['runs'].items()],2)
    text=text.replace('{{LINKS}}','\n'.join(f'- [{i:02d}　{label}](tables/{key}.csv)'
        for i,(label,key) in enumerate(zip(appendices.LABELS,appendices.SUPPLEMENTS,strict=True),1)))
    check('{{' not in text and '}}' not in text and '\ufffd' not in text,'unresolved section')
    # No business/waybill or demonstration ticket or vehicle key in the aggregate edition.
    check(not re.search(r'(?<![A-Z])(?:C|V)\d{4}(?!\d)|\d{11,}',text),'row key in report')
    return text


def produce(t,h,reference):
    t.note('check evidence and demonstration timing')
    d=collect(t,h,reference)
    anchors(d)
    site=t.out/'publication'
    charts.render(site/'figures',d)
    tables=appendices.write(site/'tables',d)
    md=markdown(d)
    fix(site/(TITLE+'.md'),md)
    t.note('offline reader, tables and field checks')
    body=edition.html(md,site)

    target=site/(TITLE+'.html')
    check('LY-OPS-1.0' not in body and len(list(site.rglob('*.svg')))==6,'themed figures')
    fix(target,body)
    details=reader.inspect(target,t.out/'inspection')
    dump(t.out/'layout.json',details)
    reader.validate(details)
    t.note('all table, illustration, viewport and offline link checks passed')
    report=dict(files=walk(site),supplements=tables,handover=h,markdown=TITLE+'.md',
        html=TITLE+'.html',release=False,optimized=False,length=len(md))
    dump(t.out/'publication.json',report)


def install(name):
    p,_,m=parent(name,'paper');attest(name)
    source=p/'publication'
    expected=read(p/'publication.json')['files']
    check(expected==walk(source) and not DOC.exists() and DOC.parent.resolve()==(ROOT/'docs/research').resolve(),
          'existing article or mismatched source')
    copytree(source,DOC)
    check(walk(DOC)==expected,'readback')
    print('published locally',name,len(expected),'files')


def main(arg,reference=None):
    if arg.endswith('_paper') or re.search(r'_paper_\d+$',arg):
        check(reference is None,'installation needs exactly one paper reference')
        install(arg)
        return
    check(reference is not None,'paper needs a sealed post-hoc reference')
    deps=['publication.py','edition.py','charts.py','study.md','appendices.py','margin_reference.py','history.py','historical_check.py',
          OPS/'study.css',OPS/'reader.py',
          OPS/'figures.py',OPS/'export.py',ROOT/'experiments/linyi_automation/browser_check.py']
    with Run('paper','publication '+arg+' '+reference,deps,dict(kind='research brief, local aggregates only')) as t:
        produce(t,arg,reference)


if __name__=='__main__':
    main(*sys.argv[1:])
