"""Deterministic study plots. No real ticket IDs, timestamps, names or per-ticket labels."""
from html import escape
from .archive import check
from .export import write_table,CARRIERS

INK='#142F43'
TEXT='#425D6E'
TEAL='#006D64'
BLUE='#345E94'
AMBER='#AA4F14'
RULE='#D8E2E5'
PALE='#E8F5F2'
SNOW='#F3F7FA'
SAND='#FFF2E6'


class Figure:
    def __init__(self,idx,title,unit,h):
        self.h=h
        self.data=[f'<svg viewBox="0 0 1120 {h}" width="1120" height="{h}" xmlns="http://www.w3.org/2000/svg" role="img">',
           f'<title>{escape(title)}</title><desc>{escape(unit)}</desc>',
           '<style>text{font-family:"Segoe UI","Microsoft YaHei UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}</style>',
           '<defs><marker id="cap" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="11" markerHeight="11" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#58778B"/></marker></defs>']
        self.box(0,0,1120,h,'#fff')
        self.box(30,24,56,34,TEAL,5)
        self.text(58,48,f'{idx:02d}',19,'#fff',700,'middle')
        self.text(104,50,title,27,INK,700)
        self.text(1084,48,unit,16,TEXT,500,'end')
        self.line(30,77,1090,77,RULE,1)

    def text(self,x,y,s,size=18,color=INK,bold=400,align='start'):
        self.data.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{bold}" text-anchor="{align}">{escape(str(s))}</text>')

    def box(self,x,y,w,h,fill,corner=0):
        self.data.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{corner}" fill="{fill}"/>')

    def line(self,x,y,a,b,color=RULE,width=2,dash='none'):
        self.data.append(f'<line x1="{x}" y1="{y}" x2="{a}" y2="{b}" stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def arrow(self,d):
        self.data.append(f'<path d="{d}" fill="none" stroke="#58778B" stroke-width="2.2" marker-end="url(#cap)"/>')

    def finish(self,folder,name,note):
        self.line(30,self.h-56,1090,self.h-56,RULE,1)
        self.text(32,self.h-23,note,16,TEXT)
        self.text(1085,self.h-23,'LY-OPS-1.0',15,TEXT,600,'end')
        path=folder/(name+'.svg')
        path.write_text('\n'.join([*self.data,'</svg>']),encoding='utf8')
        return path


def flow(folder,s):
    f=Figure(1,'从接货到两种终态','RETURN   /   票数   /   完整作业窗',522)
    def step(x,y,w,line1,line2,fill=SNOW,ink=INK):
        f.box(x,y,w,90,fill,8)
        f.text(x+w/2,y+35,line1,20,ink,650,'middle')
        f.text(x+w/2,y+67,line2,17,TEXT,400,'middle')
    n=s['n']
    ready=s['shipped']-s['reentry']
    step(30,116,210,f'{n:,} 票到场需求','收货区按整票占位')
    step(290,116,214,'卸车、入库扫描','非自动托盘再初审')
    step(560,116,210,f'{ready} 票直接入线','预留载具与暂存位',PALE,TEAL)
    step(818,116,270,f'{s["shipped"]} 票正常离场',f'{s["units"]} 个搬运单元 · {s["trips"]} 车次',PALE,TEAL)
    step(290,265,214,f'{n-ready:,} 票复核','待核、隔离分区接收')
    step(560,265,210,f'{s["reentry"]} 票条件回线','复量通过后重新组具',PALE,TEAL)
    step(818,265,270,f'{s["transferred"]:,} 票移交外部','后续运输和签收未知',SAND,AMBER)
    for d in ('M240 161H288','M504 161H558','M770 161H816','M397 206V263','M504 310H558','M665 265V234H793V163',
              'M397 355V406H953V357'):
        f.arrow(d)
    f.box(540,385,254,44,'white')
    f.text(665,412,'按窗口确认并完成搬运',17,TEXT,500,'middle')
    f.text(31,282,'时效对照',17,TEAL,650)
    f.text(31,312,'到场需求为估计值',17,TEXT)
    f.text(31,340,'模拟扫描发生在卸车后',17,TEXT)
    f.text(31,368,'两者均跟踪到仓门离场',17,TEXT)
    return f.finish(folder,'01_flow','各票全程保留。进入常规作业线包括自动组托和专具作业两条路径。退接只结束本仓处理。')

def tare(folder,d):
    f=Figure(2,'货物重量与标准化附重','RETURN   /   同一组 248 票   /   t',595)
    f.box(187,104,17,12,BLUE)
    f.text(214,116,'登记货重',17,TEXT)
    f.box(350,104,17,12,TEAL)
    f.text(378,116,'皮重中心假设',17,TEXT)
    f.line(568,111,600,111,AMBER,3)
    f.text(611,116,'皮重两端假设',17,TEXT)
    f.text(990,116,'附重大于货重',17,TEXT,600,'middle')
    f.text(990,143,'中心假设 · 票数',15,TEXT,400,'middle')
    for tick in range(0,15,2):
        x=162+50*tick
        f.line(x,155,x,511,RULE,1)
        f.text(x,153,tick,15,TEXT,400,'middle')
    for i,k in enumerate(('LONG','PANEL','COIL','ODD','BAG','DRUM','PALLET')):
        y=183+i*51
        z=d['mass'][k]
        f.text(34,y+7,CARRIERS[k],18,INK,600)
        f.box(162,y-13,z['netG']/1e6*50,10,BLUE,2)
        f.box(162,y+1,z['centralG']/1e6*50,10,TEAL,2)
        low,high=[162+z[a]/1e6*50 for a in ('minG','fixedG')]
        f.line(low,y+16,high,y+16,AMBER,2)
        for x in low,high:
            f.line(x,y+12,x,y+20,AMBER,2)
        f.text(990,y+7,f'{z["heavyCentral"]} / {z["tickets"]}',19,AMBER if k=='LONG' else INK,650,'middle')
    return f.finish(folder,'02_tare','专具固定重量占原皮重的比例分别为 0%、50%、100%。普通托盘皮重固定。三档是静态情景，非置信区间。')


def flows(rows,step=900):
    def reached(t):
        return lambda x:x is not None and x<=t
    for t in range(0,72*3600+1,step):
        hit=reached(t)
        upstream=sum(hit(q['scan']) and not hit(q['inAt']) for q in rows)
        inner=sum(hit(q['inAt']) and not hit(q['inOut']) for q in rows)
        wait=sum(q['zone']=='WAIT' and hit(q['zoneAt']) and not hit(q['zoneOut']) for q in rows)
        iso=sum(q['zone']=='ISO' and hit(q['zoneAt']) and not hit(q['zoneOut']) for q in rows)
        done=sum(hit(q['exit']) for q in rows)
        back=sum(hit(q['handed']) for q in rows)
        yield [t,upstream,inner,wait,iso,done,back]


def occupancy(folder,table,paths,verified):
    labs=('RETURN','GUARD','TIGHT')
    dat={k:list(flows(paths[k]['orders'])) for k in labs}
    write_table(table/'07_每15分钟汇总.csv','情景 模拟秒 入口外排队票 收货占位 待核占位 隔离占位 正常发运累计 责任移交累计',
                ([k,*r] for k in labs for r in dat[k]))
    f=Figure(3,'收货反压与异常移交','0 至 72 小时   /   每 15 分钟抽取一次',648)
    x0=110
    def x(t):return x0+t/3600*13
    def series(points,color):
        f.data.append('<polyline fill="none" stroke="'+color+'" stroke-width="3.4" stroke-linejoin="round" points="'+' '.join(
            f'{a:.2f},{b:.2f}' for a,b in points)+'"/>')
    for top,label,field,cap in [(137,'入口外待卸票数',1,1200),(377,'累计完成责任移交',6,1200)]:
        f.text(34,top-22,label,18,INK,650)
        for tick in range(0,cap+1,300):
            y=top+164-164*tick/cap
            f.line(x0,y,x(72*3600),y,RULE,1)
            f.text(x0-12,y+6,f'{tick:,}',15,TEXT,400,'end')
        for h in range(0,73,12):
            loc=x(h*3600)
            f.line(loc,top,loc,top+164,RULE,1,'4 6')
            f.text(loc,top+188,h,15,TEXT,500,'middle')
        for k,color in (('TIGHT',AMBER),('GUARD',TEAL)):
            series([(x(r[0]),top+164-r[field]*164/cap) for r in dat[k]],color)
    f.text(1074,565,'h',15,TEXT)
    for a,k,name,c in [(458,'GUARD','受限收货',TEAL),(762,'TIGHT','留置容量减半',AMBER)]:
        n=verified[k]['intake']['zones']['IN']['queuedPeak']
        f.line(a,108,a+30,108,c,4)
        f.text(a+42,114,f'{name} · 峰值 {n:,} 票',17,c,600)
    return f.finish(folder,'03_custody','峰值按全部事件计算。入口外待卸票数不等于车辆数。异常移交仅为仓内责任终点，运输结果未知。')


def timed(folder,summary):
    f=Figure(5,'同一批货的车辆与时效变化','248 票   /   501 个搬运单元   /   完整作业窗',560)
    f.text(36,128,'运输情景',18,TEXT,600)
    f.text(258,128,'车次',18,TEXT,600,'middle')
    f.text(395,128,'48 小时内离场票数',18,TEXT,600)
    for a,c,word in [(668,BLUE,'估计到场起算'),(871,TEAL,'模拟扫描起算')]:
        f.box(a,114,15,15,c,2)
        f.text(a+26,128,word,17,c,600)
    for i,k in enumerate(('RETURN','FLEET','MIX','TIER','FOUR','JOIN')):
        y=179+i*52
        row=summary[k]
        if i in (0,4):
            f.box(28,y-23,1064,46,PALE if i==0 else SAND,3)
        f.text(36,y+6,row['name'],19,INK,650)
        f.text(258,y+6,row['trips'],20,INK,650,'middle')
    for tick in (0,50,100,150,200,248):
        loc=394+tick*2.68
        f.line(loc,153,loc,466,RULE,1)
        f.text(loc,489,tick,15,TEXT,400,'middle')
    for i,k in enumerate(('RETURN','FLEET','MIX','TIER','FOUR','JOIN')):
        y=179+i*52
        row=summary[k]['deadline']
        a,b=row['A']['onTime'],row['S']['onTime']
        start,stop=394+a*2.68,394+b*2.68
        f.line(start,y,stop,y,'#7797A1',3)
        f.box(start-6,y-6,12,12,BLUE,2)
        f.box(stop-7,y-7,14,14,TEAL,7)
        f.text(start-15,y+6,a,18,BLUE,650,'end')
        f.text(stop+15,y+6,b,18,TEAL,650)
    return f.finish(folder,'05_pair','两种起点共用同一仓门离场时刻。运输组合同时改变四项规则，不能把组合结果归因于单项改变。')


def revenue(folder,d):
    f=Figure(6,'车次需求与单车目标之间的缺口','RETURN   /   同一组 248 票   /   车次',477)
    f.text(36,120,'允许归组的范围',18,TEXT,600)
    f.text(236,120,'每车至多 7 个搬运单元',18,TEXT,600)
    f.text(731,120,'车次下界',17,TEXT,600,'middle')
    f.text(872,120,'仅按总额',17,TEXT,600,'middle')
    f.text(1020,120,'再限票数',17,TEXT,600,'middle')
    for i,(k,name) in enumerate([('network','放宽到全网'),('point','同交接点'),('family','同点同族'),('mix','同点有限混装')]):
        r=d['bounds'][k]
        b=r['freightFen']
        n=r['minVehicles']
        amt=b['maxAtZero']
        hi=b['ticketCountBound']
        y=171+i*56
        f.line(32,y+28,1084,y+28,RULE,1)
        f.text(36,y+6,name,19,INK,600)
        f.box(236,y-13,n*3,13,BLUE,2)
        f.box(236,y+4,amt*3,10,TEAL,2)
        f.text(731,y+6,n,21,BLUE,700,'middle')
        f.text(872,y+6,amt,21,TEAL,700,'middle')
        f.text(1020,y+6,hi,21,AMBER,700,'middle')
    f.text(35,405,'蓝色为运完所需车次下界，绿色为按登记合计运费计算的达标车次上界。橙色再限制每车至多 7 票。',16,TEXT)
    return f.finish(folder,'06_income','车费为零，每车目标 3,000 元。忽略时窗、其他费用和几何冲突，仅用于必要条件检验。')


def make(folder,tables,summaries,detail,proof,diagnostics,tickets,resource):
    folder.mkdir(exist_ok=True,parents=True)
    files=[flow(folder,summaries['RETURN']),tare(folder,diagnostics['RETURN']),
           occupancy(folder,tables,detail,proof),relay(folder,tickets,resource),timed(folder,summaries),revenue(folder,diagnostics['RETURN'])]
    check(len(files)==len(set(files))==6,'figure set')
    return files

def relay(folder, tickets, resource):
    """No ticket-level labels. Prove that both timing profiles are present before drawing."""
    from collections import Counter
    timings=Counter(tuple(u['times'][k] for k in ('FILM','RELEASE','CART','TRANSFER','RETURN'))
                    for r in tickets for u in r['units'] if u['carrier']=='PALLET')
    check(timings=={(67,19,64,39,37):87,(67,19,74,39,43):46},'pallet timing profiles')
    q=resource['byOperation']
    for i,key in enumerate(('FILM','RELEASE','CART','TRANSFER','RETURN')):
        check(q[key]['serviceS']==sum(a[i]*n for a,n in timings.items()) and q[key]['queueS']==0,
              'aggregate timing profile '+key)
    check(q['FORM_PRESENT']['queueS']==resource['byRole']['FORK']['lockedIdleS']==7366,
          'handover waiting')
    f=Figure(4,'同一托货的交接与设备释放','普通托   /   短行程   /   相对秒数',612)
    x=lambda n:183+3.84*n
    steps=[(0,67,'缠膜贴标'),(67,86,'接驳'),(86,150,'带载转运'),(150,189,'龙门交接'),(189,226,'空返')]
    for i,(t0,t1,label) in enumerate(steps):
        f.box(x(t0)+1,105,x(t1)-x(t0)-2,42,PALE if i%2==0 else SNOW,4)
        f.text((x(t0)+x(t1))/2,133,label,17,INK,600,'middle')
    f.text(34,133,'工序',18,INK,650)
    for tick in (0,67,86,150,189,226):
        if tick==189:
            f.line(x(tick),182,x(tick),459,AMBER,2,'4 4')
        else:
            f.line(x(tick),182,x(tick),459,RULE,1.5)
        f.text(x(tick),172,tick,16,AMBER if tick==189 else TEXT,600,'middle')
    for i,(name,t0,t1) in enumerate([('组托单元',0,67),('缠膜机',0,86),('接驳台',67,150),
                                         ('潜伏搬运车',86,226),('龙门架',150,189)]):
        top=199+i*52
        f.text(35,top+22,name,19,INK,600)
        f.box(x(t0),top,x(t1)-x(t0),31,TEAL if i!=3 else BLUE,4)
        f.text((x(t1)+x(t0))/2,top+22,str(t1-t0)+' 秒',16,'#fff',650,'middle')
    f.box(30,471,1060,60,SAND,5)
    f.text(54,508,'第 189 秒完成落位，龙门架释放。此时货物已到暂存位，搬运车还需 37 秒空返。',19,INK,600)
    return f.finish(folder,'04_relay','条形表示服务时占用的资源，同一时刻可同时占用多个设备。起点为缠膜开始，暂存位已先行预留。')
