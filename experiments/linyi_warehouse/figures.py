"""Small standalone vector figures. All values are from local summaries, no row identifiers."""
from html import escape
from .batch import check

INK="#163348"
GREY="#4b6070"
TEAL="#00786f"
NAVY="#2a5887"
CLAY="#ad4729"
LIGHT="#e6edf0"


class Diagram:
    def __init__(self,title,h,section):
        self.h=h
        self.items=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {h}" width="1200" height="{h}" role="img" aria-labelledby="figTitle">',
             f'<title id="figTitle">{escape(title)}</title>',
             '<defs><marker id="a" markerWidth="8" markerHeight="9" refX="7" refY="4" orient="auto"><path d="M0 1 L7 4 L0 7 Z" fill="#527180"/></marker></defs>',
             '<style>text{font-family:"Microsoft YaHei", "Noto Sans CJK SC",sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1200,h,"white")
        self.rect(32,32,6,32,TEAL)
        self.t(55,58,title,28,INK,700)
        self.t(1163,57,section,18,GREY,500,"end")
        self.line(32,86,1168,86,LIGHT)
    def rect(self,x,y,w,h,c,r=0):
        self.items.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{c}" rx="{r}"/>')
    def t(self,x,y,value,size=20,c=INK,b=400,a="start"):
        self.items.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{c}" font-weight="{b}" text-anchor="{a}">{escape(str(value))}</text>')
    def line(self,x1,y1,x2,y2,c=GREY,w=2):
        self.items.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="{w}"/>')
    def arrow(self,points):
        self.items.append('<polyline points="'+' '.join(str(x)+','+str(y) for x,y in points)+'" stroke="#527180" stroke-width="2.2" fill="none" marker-end="url(#a)"/>')
    def card(self,x,y,w,title,detail,c=TEAL,sub=None):
        self.rect(x,y,w,110 if sub else 85, {TEAL:"#edf7f4",NAVY:"#eef4fb",CLAY:"#fff3ea"}[c],6)
        self.rect(x,y,4,110 if sub else 85,c)
        self.t(x+17,y+32,title,22,c,700)
        self.t(x+17,y+63,detail,18)
        if sub:self.t(x+17,y+90,sub,18)
    def foot(self,s):
        self.line(32,self.h-59,1168,self.h-59,LIGHT)
        self.t(32,self.h-23,s,18,GREY)
    def save(self,path):
        with path.open('x',encoding='utf-8') as f:
            f.write("\n".join(self.items+["</svg>"])+"\n")


def framework(o):
    d=Diagram("从原表到可核验的整仓事件账本",532,"数据与证据")
    d.t(35,127,"输入分层",20,GREY,600)
    d.t(446,127,"事件与空间模型",20,GREY,600)
    d.t(856,127,"独立复算与回放",20,GREY,600)
    d.card(35,152,306,"企业登记 · F11","目的点、件数、重量和体积",TEAL)
    d.card(35,260,306,"原表派生","行号、名称线索、估计入仓时间",NAVY)
    d.card(35,368,306,"工程假设","供车、工位、节拍、等效外形",CLAY)
    d.card(446,152,300,"AnyLogic 整仓模型","每个情景保留 1,399 票",TEAL,"事件钟、排队、资源互斥")
    d.card(446,328,300,"局部机构与单排几何","普通托动作、专具示意",NAVY,"独立检查进出路径与承托")
    d.card(856,152,307,"Python 复算","逐票分解、供给下界与截面",TEAL,"历史路时和金额只在此加入")
    d.card(856,328,307,"React 离线回放","按同一台账定位单元与车次",NAVY,"另附 40 票合成联调")
    for y in (195,303,411):
        d.line(341,y,396,y)
    d.line(396,195,396,411)
    for y in (209,384):
        d.arrow([(396,y),(440,y)])
        d.arrow([(746,y),(850,y)])
    d.arrow([(594,266),(594,322)])
    d.arrow([(1011,266),(1011,322)])
    d.foot("后验路时、票侧金额与试算价格均不回写调度。局部动作验证和整仓吞吐验证使用不同分母。")
    d.save(o/"framework.svg")


def operation(o):
    d=Diagram("一票货如何分流、占位并等到离场",768,"标准情景 · 票与车")
    d.card(34,128,268,"入仓估计 · 1,399 票","双扫描口，每票 8 秒")
    d.card(390,128,340,"普通托 · 74 票","满足箱件与普通托的模型条件")
    d.card(34,277,268,"非普通托 · 1,325 票","复核 212 秒，2 个席位",NAVY)
    d.card(390,277,340,"专用载具 · 167 票","形态匹配并通过专具与车厢筛查",NAVY)
    d.card(822,128,342,"整票预留并编入波次","按票同时扣减载具与暂存位",TEAL,"共享 14 个存位，同点同具组车")
    d.card(822,329,342,"货物作业","组托或装入专具，转运至暂存位",TEAL,"同车全部单元落位后货齐")
    d.card(390,414,340,"外调车辆","每 2 小时一波，每波最多 6 辆",NAVY,"确认、来仓、候车与门检")
    d.card(34,438,268,"留置 · 1,158 票","额度内 157 票",CLAY,"超额需求 1,001 票")
    d.card(390,571,340,"全部单元装毕 · 221 车","固定复核 240 秒，离场 40 秒",TEAL,"241 票离场，其中 69 票超时")
    d.card(822,571,342,"货齐与门检完成后排队","占月台、靠台、搭接、逐位交托",NAVY,"接货后释放该单元暂存位")
    d.arrow([(302,171),(384,171)])
    d.arrow([(167,213),(167,270)])
    d.arrow([(302,319),(384,319)])
    d.arrow([(167,362),(167,432)])
    d.arrow([(730,171),(816,171)])
    d.arrow([(730,319),(775,319),(775,213),(816,213)])
    d.arrow([(993,238),(993,323)])
    d.arrow([(993,281),(798,281),(798,469),(736,469)])
    d.arrow([(993,439),(993,565)])
    d.arrow([(580,524),(580,548),(881,548),(881,565)])
    d.arrow([(822,626),(736,626)])
    d.t(34,607,"留置票继续计龄。",19,GREY,500)
    d.t(34,643,"作业和叫车可以并行。",19,GREY,500)
    d.foot("图中箭头描述业务关系。设备资源不足时排队，门内候车上限为 2 辆，门外等待单列。")
    d.save(o/"process.svg")


def scenarios(o,stats):
    d=Diagram("全体样本的离场覆盖与时效",581,"每个情景均为 1,399 票")
    d.rect(34,113,18,18,TEAL)
    d.t(65,129,"48 小时内离场",20)
    d.rect(237,113,18,18,CLAY)
    d.t(268,129,"迟发",20)
    d.t(990,130,"留置",20,GREY,600,"end")
    d.t(1154,130,"全体按时占比",20,GREY,600,"end")
    scales=2.4
    for n in (0,50,100,150,200,250):
        x=233+n*scales
        d.line(x,156,x,481,LIGHT,1.5)
        d.t(x,508,n,17,GREY,400,"middle")
    d.t(861,508,"票",18,GREY)
    for i,(code,name) in enumerate([("LEGACY","旧坐标准入"),("BOX","仅普通托"),("BASE","标准情景"),("ONE","单复核席"),
                                     ("C202","入仓估计 202"),("C303","入仓估计 303")]):
        a=stats[code]
        y=182+i*54
        d.t(35,y+7,name,21,INK,700 if i==2 else 500)
        left=a["timely"]*scales
        d.rect(233,y-16,left,32,TEAL)
        d.t(233+left/2,y+7,a["timely"],19,"white",600,"middle")
        if a["late"]:
            width=a["late"]*scales
            d.rect(233+left,y-16,width,32,CLAY)
            d.t(233+left+width/2,y+7,a["late"],19,"white",600,"middle")
        d.t(991,y+7,f'{a["held"]["n"]:,}',21,INK,600,"end")
        d.t(1154,y+7,f'{a["timelyAllShare"]:.2%}',21,INK,600,"end")
    d.foot("仅画出模拟离场票，留置单列。普通托的共同 74 票中，开放专具后有 10 票从按时转为迟发。")
    d.save(o/"scope.svg")


def delay(o,metrics):
    t=metrics["times"]["allDepartures"]
    parts=t["parts"]
    categories=[("仅缺暂存位",["stageOnlyS"],TEAL),("排队复核",["reviewQueueS"],NAVY),
                ("货齐等门检",["cargoWaitS"],NAVY),("同时缺载具与存位",["bothS"],CLAY),
                ("仅缺载具",["stockOnlyS"],CLAY),("其他环节",["receiveQueueS","serviceS","processingS","consolidationS","dockQueueS","dockServiceS"],GREY)]
    d=Diagram("离场货物的在仓时间分解",584,"241 票 · 累计票时")
    d.t(36,132,"互斥区段",19,GREY)
    d.t(991,132,"票时",19,GREY,600,"end")
    d.t(1153,132,"占比",19,GREY,600,"end")
    total=t["durationS"]
    check(sum(parts[k]["seconds"] for _,keys,_ in categories for k in keys)==total,"time figure")
    for i,(name,keys,c) in enumerate(categories):
        sec=sum(parts[k]["seconds"] for k in keys)
        y=175+i*53
        d.t(35,y+7,name,21)
        d.rect(256,y-11,587,22,LIGHT)
        d.rect(256,y-11,587*sec/total,22,c)
        d.t(991,y+7,f"{sec/3600:,.2f}",21,INK,600,"end")
        d.t(1153,y+7,f"{sec/total:.2%}",21,INK,600,"end")
    d.t(36,500,f"合计 {total/3600:,.2f} 票时。其他环节包括扫描排队、收货服务、处理、等同车票、等月台和月台作业。",18,GREY)
    d.foot("每票按自身在仓时间分解，票时可并行累加。缺存位反映当时的资源状态，不能直接换算为新增存位的收益。")
    d.save(o/"wait.svg")


def scarcity(o,bound):
    d=Diagram("固定车单下，最晚叫车时点与供车上限",580,"标准情景 · 车次")
    d.rect(38,114,18,18,TEAL)
    d.t(69,130,"截至该波必须已叫的车",19)
    d.rect(325,114,18,18,NAVY)
    d.t(355,130,"累计可取车源上限",19)
    d.t(1148,130,"每 2 小时一波，每波最多 6 车",19,GREY,500,"end")
    for n in (0,50,100,150,200):
        y=474-n*1.25
        d.line(92,y,1160,y,LIGHT,1.5)
        d.t(75,y+5,n,17,GREY,400,"end")
    positions=bound["prefix"]
    for i,r in enumerate(positions):
        x=168+i*150
        for j,k in enumerate(("due","maxCalls")):
            n=r[k]
            color=NAVY if j else CLAY if r["deficit"] else TEAL
            y=474-n*1.25
            a=x-23+j*46
            d.rect(a-18,y,36,n*1.25,color)
            d.t(a,y-9,n,17,color,700,"middle")
        d.t(x,504,f'第 {r["wave"]} 波',18,INK,500,"middle")
    d.foot("将每车最早一票的时限减去叫车后的串行服务时长。即使从首波开始取满车源，第 33 波仍少 23 车。")
    d.save(o/"waves.svg")


def pressure(o,series):
    d=Diagram("同批货物的排队与暂存占用并不同步",653,"每两小时一个截面")
    plots=[(108,276,"复核排队票","待复核",1000,NAVY),(362,530,"已占暂存位","占位",14,TEAL)]
    xm=lambda h:105+9*h
    for y0,y1,key,label,limit,c in plots:
        d.t(105,y0+13,label+("票数" if limit==1000 else "数量"),19,c,600)
        for v in (0,limit/2,limit):
            y=y1-(y1-y0-26)*v/limit
            d.line(105,y,1113,y,LIGHT)
            d.t(86,y+6,int(v),17,GREY,400,"end")
        for hour in (0,24,48,72,96,112):
            x=xm(hour)
            d.line(x,y0+25,x,y1,LIGHT if hour!=72 else CLAY,1.6)
            d.t(x,y1+27,hour,17,INK,400,"middle")
        d.t(1152,y1+26,"h",18,GREY)
        for record in series:
            val=record[key]
            check(0<=val<=limit,"out of axis")
            span=val/limit*(y1-y0-26)
            d.rect(xm(record["小时"])-5,y1-span,10,span,c)
    d.t(1120,124,"待复核峰值为 903 票，按完整事件钟求得",18,GREY,500,"end")
    d.t(1120,377,"占位从预留起计，含货物尚未落位的时间",18,GREY,500,"end")
    d.foot("横轴从 4 月 1 日零时开始。竖线标出 72 小时统计截面。横轴按日历时刻，单票时限另从各自的估计入仓时刻起算。")
    d.save(o/"pressure.svg")


def make(out,stats,metrics,deadline,periods):
    out.mkdir(parents=True,exist_ok=True)
    framework(out)
    operation(out)
    scenarios(out,stats)
    delay(out,metrics)
    scarcity(out,deadline)
    pressure(out,periods)
