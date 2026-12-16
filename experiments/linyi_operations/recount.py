"""Recount final CSVs with no access to internal results or engine routines.

Only aggregate counts and hashes may leave the controlled input tree.
"""
from collections import Counter,defaultdict
import csv
from datetime import datetime
from decimal import Decimal
from .archive import check,digest,read,CONTROL

ORIGIN=datetime(2026,4,1)
def secs(v):
    return int((datetime.fromisoformat(v)-ORIGIN).total_seconds())


def once(mapping,key,val):
    check(key not in mapping,'duplicate key')
    mapping[key]=val


def dates(x):
    a=secs(x['到场估计'])
    s=secs(x['模拟扫描'])
    check(0<=a<=s and secs(x['到场起算期限'])-a==secs(x['扫描起算期限'])-s==172800,'clock basis')
    check(x['实际罚款分']==x['客户交付']=='','unobserved ticket values')
    if not x['离场']:
        check(x['终态分流']=='HOLD' and not any(x[k] for k in ('车次','到场按时','扫描按时','到场至离场秒','扫描至离场秒')),
              'unserved ticket incorrectly counted')
        end=secs(x['初审结束'] if x['情景']=='BASE' else x['外部接收完成'])
    else:
        end=secs(x['离场'])
        check(x['车次'] and not x['外部接收完成'] and x['终态分流'] in ('AUTO','FORM') and
              x['适用拦截']=='否','outbound flow')
        for k,start in (('到场',a),('扫描',s)):
            check(end-start==int(x[k+'至离场秒']) and x[k+'按时']==('是' if end-start<=172800 else '否'),
                  '48 hour rule')
    check(end>=s,'time reversal')
    if x['情景']!='BASE' and x['适用拦截']=='是':
        check(x['处置区']=='ISO' and not x['离场'] and x['外部接收完成'],'hard stop')
    return a,end


def verify_cargo(tickets,units,fleet):
    orders=defaultdict(list)
    shipments=defaultdict(list)
    vehicle_units=defaultdict(list)
    for key,u in units.items():
        a,r=key
        t=(a,u['研究票号'])
        check(t in tickets and tickets[t]['车次']==u['车次'] and int(u['件数'])==int(u['止件'])-int(u['起件'])+1,
              'wrong unit owner')
        orders[t].append(u)
        vehicle_units[a,u['车次']].append(r)
    for key,x in tickets.items():
        if x['离场']:
            owned=orders[key]
            check(owned and len(owned)==int(x['单元数']),'unit count')
            for field,dest in (('件数','件数'),('登记克','登记克'),('附重克','假设附重克')):
                check(sum(int(v[field]) for v in owned)==int(x[dest]),'ticket measure')
            starts=sorted((int(v['起件']),int(v['止件'])) for v in owned)
            check(starts[0][0]==1 and all(j+1==k for (_,j),(k,_) in zip(starts,starts[1:])),'unit continuity')
            shipments[key[0],x['车次']].append(key[1])
        else:
            check(key not in orders,'held unit')
    check(shipments.keys()==fleet.keys()==vehicle_units.keys(),'vehicle set')
    for key,y in fleet.items():
        a,b=key
        ballot=y['票号列表'].split('|')
        check(sorted(ballot)==sorted(shipments[key]) and len(ballot)==int(y['票数']),'ticket and vehicle')
        check(y['单元列表'].split('|')==vehicle_units[key] and len(vehicle_units[key])==int(y['单元数'])<=7,
              'vehicle contents')
        group=[tickets[a,k] for k in ballot]
        check(all(x['离场']==y['离场'] and x['点']==y['交接点'] for x in group),'stop or exit')
        for field,dest in (('登记克','货重克'),('假设附重克','载具克'),('合计运费分','合计运费分'),('净运费分','净运费分')):
            check(sum(int(x[field]) for x in group)==int(y[dest]),'aggregate conservation')
        check(int(y['货重克'])+int(y['载具克'])+int(y['辅件克'])==int(y['总重克'])<=int(y['限重克'])
              and int(y['外廓立方毫米'])<=int(y['限容立方毫米']),'vehicle capacity')
        check(not any(y[k] for k in ('报表单车毛利分','实际车费分','实际签收')) and y['实发']=='否','business claims')
        r,c,q=map(lambda k:secs(y[k]),('齐货','门检完成','倒车开始'))
        check((max(r-c,0),max(c-r,0),q-max(r,c),secs(y['离场'])-q)==
              tuple(int(y[k]) for k in ('车等货秒','货等车秒','等月台秒','月台服务秒')),'wait definitions')


def reconcile(folder,expected):
    check(folder.resolve().is_relative_to(CONTROL.resolve()),'controlled folder')
    index=read(folder/'SHA256.json')
    check(index==expected and {f.relative_to(folder).as_posix() for f in folder.rglob('*') if f.is_file()}
          ==set(index)|{'SHA256.json'},'delivery inventory')
    for key,value in index.items():
        check((folder/key).resolve().is_relative_to(folder.resolve()) and digest(folder/key)==value,'delivery checksum')
    directory=folder/'台账'
    files=sorted(directory.glob('*.csv'))
    check(len(files)==14,'complete table set')
    counts={}
    def table(i):
        p=files[i-1]
        check(p.name.startswith(f'{i:02d}_'),'wrong table order')
        n=0
        with p.open(encoding='utf-8-sig',newline='') as stream:
            for x in csv.DictReader(stream):
                check(x.get('情景') and None not in x and None not in x.values(),'missing field')
                n+=1
                yield x
        counts[p.stem]=n
    byarm=defaultdict(list)
    totals={}
    for x in table(1):
        once(totals,x['情景'],x)
    tickets,fleet,units={},{},{}
    cursor,finish={},{}
    for x in table(7):
        a=x['情景']
        key=a,x['研究票号']
        once(tickets,key,x)
        byarm[a].append(x)
        cursor[key],finish[key]=dates(x)
    for y in table(8):
        key=y['情景'],y['研究票号']
        t,e,z=(int(y[m]) for m in ('起秒','止秒','历时秒'))
        check(t==cursor[key] and e==t+z and z>=0,'gap or overlap')
        cursor[key]=e
    check(cursor==finish,'terminal time')
    for x in table(9):
        once(fleet,(x['情景'],x['车次']),x)
    for x in table(10):
        once(units,(x['情景'],x['单元']),x)
    verify_cargo(tickets,units,fleet)
    check(len(totals)==12 and totals.keys()==byarm.keys(),'summary arms')
    review={}
    for a,rows in byarm.items():
        y=totals[a]
        out=[x for x in rows if x['离场']]
        facts={'总票':len(rows),'正常离场':len(out),'到场48h内':sum(x['到场按时']=='是' for x in out),
               '扫描48h内':sum(x['扫描按时']=='是' for x in out),'72h离场':sum(secs(x['离场'])<=259200 for x in out),
               '车次':sum(t==a for t,_ in fleet),'单元数':sum(t==a for t,_ in units),
               '其中回线':sum(x['假设回线']=='是' for x in out)}
        check(len(rows)==1399 and all(int(y[k])==v for k,v in facts.items()) and
              y['现场放行']=='否' and int(y['零报价达标车次'])==0,'summary mismatch')
        check(a=='BASE' or sum(x['适用拦截']=='是' for x in rows)==197,'risk count')
        for key,label in [('合计运费分','离场票登记运费元'),('净运费分','离场票登记净运费元')]:
            check(sum(int(x[key]) for x in out)==Decimal(y[label])*100,'cohort revenue')
        review[a]=facts
    for y in table(2):
        rows=byarm[y['情景']]
        h=int(y['小时'])*3600
        start,ontime=('模拟扫描','扫描按时') if y['起算锚点']=='模拟入库扫描' else ('到场估计','到场按时')
        sent=[x for x in rows if x['离场'] and secs(x['离场'])<=h]
        check(len(sent)==int(y['正常离场']) and sum(x[ontime]=='是' for x in sent)==int(y['按时离场'])
              and sum(secs(x[start])>h for x in rows)==int(y['尚未起钟']),'horizon clocks')
    for y in table(3):
        check(0<=int(y['服务秒'])<=int(y['占用秒'])<=int(y['总可用秒']) and
              int(y['服务秒'])+int(y['占用未服务秒'])==int(y['占用秒']),'capacity occupancy')
    for y in table(4):
        check(0<=int(y['再加票数约束上界'])<=int(y['零车费仅总额上界'])<int(y['槽位车次下界']),'income bounds')
    for y in table(5):
        check(Decimal(y['纯面积公斤'])<=Decimal(y['一半固定公斤'])<=Decimal(y['全固定公斤'])
              and int(y['纯面积附重高票'])<=int(y['一半固定附重高票'])<=int(y['全固定附重高票']),'tare order')
    for y in table(6):
        check(sum(int(v) for k,v in y.items() if k.endswith('差秒') and k!='共同票总时长差秒')==int(y['共同票总时长差秒'])
              and sum(int(y[k]) for k in ('提前票','不变票','推迟票'))==int(y['共同票']),'paired changes')
    held=defaultdict(list)
    for x in table(12):
        s,e,d=[int(x[k]) for k in ('开始秒刻','结束秒刻','占用秒')]
        check(0<d==e-s,'lock length')
        held[x['情景'],x['资源实例']].append((s,e))
    for rows in held.values():
        rows.sort()
        check(all(prev[1]<=nxt[0] for prev,nxt in zip(rows,rows[1:])),'double-booked resource')
    for x in table(11):
        q,b,e=[int(x[k]) for k in ('排队秒刻','开始秒刻','结束秒刻')]
        check(q<=b<e and e-b==int(x['服务时长秒']) and b-q==int(x['排队时长秒']),'job timing')
    for x in table(13):
        check(all(0<=int(x[k])<=int(x[lim]) for k,lim in [('计容立方毫米','限容立方毫米'),
              ('重量克','限重克'),('票位','限票位')]),'custody overflow')
    stock=Counter()
    for x in table(14):
        k=x['情景'],x['载具']
        stock[k]+=int(x['变化量'])
        check(0<=stock[k]==int(x['余额'])<=(40 if k[1]=='PALLET' else 16),'stock account')
    check(len(stock)==84,'stock classes')
    return dict(status='PASS',rows=dict(sorted(counts.items())),facts=review,localOnly=True,files=len(index),
                transactions=False,reportedProfitObserved=False,dispatch=False,attemptedOptimization=False)

def main(handover,paper):
    from .archive import Run,attest_run,dump,ROOT
    deps=['recount.py',ROOT/'tests/test_linyi_operations_recount.py']
    with Run('recount','recount '+handover+' '+paper,deps,dict(source=handover,paper=paper,simulation=False)) as t:
        t.note('verify sealed delivery and paper')
        keys=[attest_run(name) for name in (handover,paper)]
        hp,hv,hm=t.source(handover,'handover',['exports.json','delivery.json','交付/SHA256.json'])
        rp,_,rm=t.source(paper,'paper',['identity.json','layout.json'])
        check(rm['handover']==handover and read(rp/'identity.json')['handover']==keys[0],'delivery pairing')
        folder=hv/'交付'
        manifest=read(hp/'delivery.json')
        for k,h in manifest.items():
            t.pin('export/'+k,folder/k,h,'verified local delivery')
        t.note('recount flat files, dates, unit owners, totals, capacity and waits')
        verdict=reconcile(folder,manifest)
        exports=read(hp/'exports.json')
        check(verdict['rows']=={k:v['rows'] for k,v in exports.items()},'row count')
        for n,info in sorted(exports.items())[:6]:
            check(digest(rp/'publication/tables'/(n+'.csv'))==info['sha256'],'paper data consistency')
        verdict.update(identities=keys)
        dump(t.out/'recount.json',verdict)
        t.m.update(source=handover,paper=paper)
        t.note('checked 14 CSVs and the report tables')
        print(verdict['status'],sum(verdict['rows'].values()),'rows',flush=True)


if __name__=='__main__':
    import sys
    check(len(sys.argv)==3,'handover and paper run names required')
    main(*sys.argv[1:])
