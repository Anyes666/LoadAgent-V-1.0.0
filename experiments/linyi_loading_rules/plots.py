"""Reproducible static vector figures. Only aggregate and within-scenario example values."""
from html import escape
from .stress import impact

TEAL="#00766f"
ORANGE="#cc762e"
SLATE="#405f72"
INK="#193841"
MUTE="#506574"
class Sheet:
    def __init__(self,title,height):
        self.h=height
        self.lines=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {height}" width="1200" height="{height}" role="img">',
                    f'<title>{escape(title)}</title>',
                    '<style>text{font-family:"Microsoft YaHei UI", "Microsoft YaHei", sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1200,height,"#ffffff")
        self.text(42,54,title,30,700)
        self.text(1158,51,"LoadAgent    /    LY-LOAD-1.0",17,600,"#34716a","end")

    def rect(self,x,y,w,h,color="#edf3f3",r=0):
        self.lines.append(f'<rect x="{x:.2f}" y="{y}" width="{w:.2f}" height="{h}" rx="{r}" fill="{color}"/>')

    def text(self,x,y,s,size=19,weight=400,color="#18393a",anchor="start"):
        self.lines.append(f'<text x="{x:.2f}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{escape(str(s))}</text>')

    def finish(self):
        return "\n".join(self.lines+["</svg>"])+"\n"


def num(v,signed=False):
    return ("+" if v>0 and signed else "")+f"{v/100:,.2f}"




def space(f):
    s=Sheet("01    装入条件与固定需求",814)
    s.text(43,102,"每行均核查 640 个固定货组 × 5 档车。按装入、静矩与既定时钟检查，再看倾覆趋势。",20,400,MUTE)
    s.rect(44,135,18,18,TEAL,3)
    s.text(74,151,"未见倾覆超界或临界",18)
    s.rect(334,135,18,18,ORANGE,3)
    s.text(364,151,"至少一个界面超界或临界",18)
    s.rect(690,135,18,18,"#dfe9eb",3)
    s.text(720,151,"未过装入或时钟条件",18)
    s.text(1155,151,"通过数  /  其中有提示",18,600,MUTE,"end")
    names=["单列","并排","并排平转","两层 60 kg","两层 120 kg","三层 120 kg","三层平转","原箱 36","原箱 65"]
    for i,(name,(key,row)) in enumerate(zip(names,f["layouts"].items(),strict=True)):
        alert=row["uprightAlert"]+row["criticalOnly"]
        a=row["eligible"]
        y=192+54*i
        s.text(45,y+21,key,18,700,TEAL)
        s.text(118,y+21,name,18,600)
        s.rect(245,y,684,27,"#dfe9eb")
        s.rect(245,y,684*(a-alert)/3200,27,TEAL)
        s.rect(245+684*(a-alert)/3200,y,684*alert/3200,27,ORANGE)
        s.text(1155,y+22,f"{a:,}  /  {alert:,}",20,600,INK,"end")
    p=f["common"]["P"]
    s.rect(42,694,1116,82,"#eef6f5",10)
    s.text(62,727,f'并排新增 {p["new"]} 个条件通过组合，其中 {p["addedAlert"]} 个出现倾覆提示。原有 {p["lost"]} 个组合因横向偏心失去资格。',19,600)
    s.text(62,757,"没有倾覆提示也可能滑移。装具和底货的实际抗力未知，未签发安全结论。",17,400,MUTE)
    return s.finish()


def carton(f):
    s=Sheet("02    原箱少付了什么钱",748)
    r=f["books"]["C65"]
    s.text(43,100,f'65 种单件单具假设，影响 {r["changed"]:,} 票。固定 30 天班次、工资和预约时间。金额为元。',20,400,MUTE)
    s.text(45,154,"明细到结算",22,700)
    data=[("购位明细下降","priceDrop",SLATE),("最低结算补回","floorRise",ORANGE),("实际少付购位费","cashOnSlot",TEAL),
          ("省下包装材料","materialSaving",TEAL),("公司总支出减少","gain",TEAL)]
    for i,(k,v,color) in enumerate(data):
        y=183+i*53
        s.text(44,y+22,k,19,600)
        s.rect(233,y,722,27,"#edf3f3")
        s.rect(233,y,722*r[v]/r["gain"],27,color)
        s.text(1150,y+23,num(r[v]),22,600,INK,"end")
    s.rect(44,476,1111,232,"#f2f6f6",12)
    s.text(66,520,"包装变小，按固定票序排出的总长度反而可能变长",22,700)
    s.text(66,557,"例 002 组 · 6.8 米车，保留端距后可用 6.50 米。每排以第一柱定深，不回填。",19,400,MUTE)
    for i,(code,lab) in enumerate((("P","并排"),("C36","原箱 36"),("C65","原箱 65"))):
        q=f["floorExample"][code]
        y=581+i*39
        s.text(65,y+17,lab,18,600)
        s.rect(212,y,q["depth"]*.09,22,TEAL if q["state"]=="OK" else ORANGE)
        s.text(1126,y+17,f'{q["rows"]} 排    {q["depth"]/1000:.2f} m',18,600,INK,"end")
    s.rect(212+6500*.09,571,3,120,INK)
    return s.finish()


def delay(f):
    s=Sheet("03    底货车加装的时间代价",732)
    s.text(44,101,"五次合计增量（元）  ·  以货留在原班为零点。可退部分全退，班表固定，无额外材料费。",19,400,MUTE)
    trips=f["delay"]["visits"]
    x=lambda sec:125+sec*1.027
    y=lambda val:378-val*.028
    for v in (8000,6000,4000,2000,0,-2000,-4000,-6000,-8000):
        s.text(102,y(v)+6,str(v//100),17,400,MUTE,"end")
        s.rect(125,y(v),925,2 if v==0 else 1,"#779191" if v==0 else "#dce6e8")
    for m in range(0,16,3):
        s.text(x(60*m),638,str(m),18,500,MUTE,"middle")
    s.text(1152,638,"分钟 / 端",16,400,MUTE,"end")
    for j,color in enumerate((TEAL,ORANGE)):
        pts=[]
        for d in range(901):
            curr=impact(trips,bool(j),d)["allFull"]
            if curr < -8200:
                break
            pts.append(f"{x(d):.2f},{y(curr):.2f}")
        s.lines.append(f'<polyline points="{" ".join(pts)}" stroke="{color}" fill="none" stroke-width="4.5"/>')
        cap=f["delay"]["bounds"][j]["positive"]["lastSeconds"]
        a=x(cap)
        s.rect(a-1,378,2,222,color)
        s.text(a-12,413,str(cap)+" 秒",18,700,color,"end")
        s.rect(612+j*267,125,32,6,color,2)
        s.text(658+j*267,134,("仅始发增加","两端各增加")[j],18,600,INK)
    d=300
    v=impact(trips,True,d)["allFull"]
    s.lines.append(f'<circle cx="{x(d)}" cy="{y(v)}" r="6" fill="{ORANGE}"/>')
    s.text(x(d)+76,y(v)+27,"两端各 5 分钟，合计 "+num(v)+" 元",19,700,INK)
    s.text(44,692,"竖线为仍有正增量的最后一秒。双端曲线低于图示下限后截断。时间为假设，未观测现场作业。",18,400,MUTE)
    return s.finish()
def flow(f):
    sample=f["follow"]
    s=Sheet("04    跨日货源为何经不起复核",702)
    s.text(45,103,"放宽到 640 种常规货的条件试算。原方向并排，要求毛利 A 三千、扣作业保本且公司省钱。",19,400,MUTE)
    checks=[z for z in f["bounds"]["rows"] if z["mode"]=="P" and z["scope"]=="STANDARD"]
    columns=[(str(checks[0]["windows"]),"不同同点扫描起点"),(str(sum(z["floorZero"] for z in checks)),"未排除的车型窗口"),
        (str(sample["pointClocks"]),"去重后相同网点的起点"),(str(len(sample["sourceDays"])),"有剩余起点的模拟日")]
    for i,(a,b) in enumerate(columns):
        x=45+281*i
        s.rect(x,143,267,106,"#edf5f4",9)
        s.text(x+20,190,f"{int(a):,}",32,700,TEAL)
        s.text(x+20,226,b,17,500,SLATE)
    s.text(46,300,"按扫描日分布的起点数",21,700)
    for i in range(30):
        val=sample["dailyCounts"].get(str(i+1),0)
        x=46+i*37
        if val:
            s.text(x+15,470-5*val,val,16,600,INK,"middle")
        s.rect(x,480-5*val,29,5*val+2,TEAL if val else "#bbcbcd",2)
        s.text(x+15,506,i+1,15,400,MUTE,"middle")
    s.rect(45,542,1109,116,"#fff5e8",10)
    s.text(65,579,"单独增加以下任一条件，剩余车型窗口都归零",21,700,"#864414")
    s.text(65,615,"同日同模板只取首次到货。或等整组到齐才决定改配，且原班离场后不能撤货。",19,500,INK)
    s.text(65,642,"这里诊断的是重复抽样与留货权限。所有余行都不能换算为独立可发车次。",16,400,MUTE)
    return s.finish()


def draw(f):
    return {k+".svg":fn(f) for k,fn in (("01_space",space),("02_pack",carton),("03_delay",delay),("04_flow",flow))}
