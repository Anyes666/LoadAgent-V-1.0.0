"""Editable SVGs use only aggregate receipts. Fail on out-of-bounds text."""
from xml.sax.saxutils import escape
from xml.etree.ElementTree import fromstring
from playwright.sync_api import sync_playwright
from .preview import runtime
from .archive import ROOT, Run, dump, digest, check
from .tables import EXTRACTS, trusted
from .web import proof

INK="#153947"
SEA="#00796a"
MUTED="#496779"
RUST="#ae412b"
LINE="#d9e5e8"
LIGHT="#ecf6f4"
SAND="#fcf1ec"


class Figure:
    def __init__(self,title,text,h):
        self.h=h
        self.doc=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{h}" viewBox="0 0 1200 {h}" role="img">',
            f'<title>{escape(title)}</title><desc>{escape(text)}</desc>',
            '<style>text{font-family:"Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.box(0,0,1200,h,"#ffffff",0)
        self.text(38,49,title,28,INK,700)
        self.text(38,86,text,19,MUTED)

    def text(self,x,y,value,size=19,color=INK,weight=400,align="start"):
        self.doc.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{align}">{escape(str(value))}</text>')

    def box(self,x,y,w,h,color=LINE,r=4):
        self.doc.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>')

    def route(self,pts):
        points=" ".join(f"{x},{y}" for x,y in pts)
        self.doc.append(f'<polyline points="{points}" fill="none" stroke="#496779" stroke-width="2.5"/>')
        x,y=pts[-1];u,v=pts[-2]
        a,b=(1 if x>u else -1,0) if x!=u else (0,1 if y>v else -1)
        self.doc.append(f'<path d="M{x},{y} l{-a*10-b*6},{-b*10+a*6} l{b*12},{-a*12} Z" fill="{MUTED}"/>')

    def save(self,root,stem,note):
        self.box(38,self.h-62,1124,1)
        self.text(38,self.h-24,"LY-OWN-1.0    /    "+note,17,MUTED)
        doc="\n".join(self.doc+["</svg>"])
        fromstring(doc)
        with (root/(stem+".svg")).open("x",encoding="utf8",newline="\n") as f:
            f.write(doc)


def flow(folder):
    f=Figure("企业承担整车费用时，谁决定每一票的去向？",
        "本仓订单全量保留。外部整批只有在可选择承接且取得整车调度权的情景下，才能进入企业账本。",704)
    def node(x,y,w,title,a,b,bg=LIGHT):
        f.box(x,y,w,118,bg,8)
        f.text(x+18,y+35,title,22,INK,650)
        f.text(x+18,y+70,a,18,MUTED)
        f.text(x+18,y+98,b,18,MUTED)
    node(38,127,292,"本仓到货","入仓卸货、扫描、量检","扫描完成起计 48 小时")
    node(399,127,348,"预留与备货","首份、同点、整票与声明尺寸","复包、组装、固定、上架")
    node(820,127,342,"次日 04 时评审","核车源、时限、重量与占位","两种毛利和额外支出逐车检查")
    node(38,308,292,"不参加整车的货","普通、专门、隔离各自分池","未获资格的货不删除","#edf2f6")
    node(399,308,348,"可选择承接的预装整批","保留原运费、扣项与全部载量","先独立过线，额外承运权待证",SAND)
    node(820,308,342,"受控车离场","预约到门、查验、靠台和装车","补装失败时允许原批单发")
    node(38,495,292,"购买承运服务","移交、严格下个 4 小时截班","班次补差、库存和额度核对","#edf2f6")
    node(399,495,348,"企业同货源比较","整车和委托各计一次收入","仅比较承接相同基础货的结余")
    node(820,495,342,"履约和周转","目的地卸货、在途与返程占用","到达时长为代理值，签收未知","#edf2f6")
    f.route([(330,184),(399,184)]);f.route([(747,184),(820,184)])
    f.route([(184,245),(184,308)]);f.route([(184,426),(184,495)])
    f.route([(747,362),(783,362),(783,221),(820,221)])
    f.route([(992,245),(992,308)]);f.route([(992,426),(992,495)])
    f.route([(330,555),(399,555)]);f.route([(820,555),(747,555)])
    f.box(776,265,14,12,"#ffffff",0)
    f.route([(884,245),(884,271),(361,271),(361,467),(241,467),(241,495)])
    f.text(402,296,"未上车的备货仍计作业和等待，回退委托",16,RUST)
    f.save(folder,"01_经营流程","两条运输路径共享同一仓内资源。原货包价、接受权和委托额度均为模拟条件。")


def change(folder,bridge):
    b=bridge["30"]
    f=Figure("本仓运费不重复入账，结余差额来自成本变化",
             "同一批基础货、相同本仓需求和排班。正数表示节省，负数表示多支出，单位为元。",593)
    lines=[("加装票自身","ownShipment"),("车辆等待和目的站作业","trip"),("其余本仓订单等待","otherOrders"),
           ("委托班次补差","topup"),("在岗工资","salary")]
    for x,label,k in [(353,"只加装 1 票","ROOM"),(778,"每周加装，共 5 票","WROOM")]:
        vals=b["pairs"][k]["components"]
        f.text(x,144,label,22,INK,650)
        f.box(x+191,166,1,266,"#9cb4bf",0)
        for j,(title,id) in enumerate(lines):
            y=198+51*j
            if x==353:
                f.text(38,y,title,20)
            val=vals[id]/100
            length=abs(val)*.323
            color=SEA if val>0 else RUST if val<0 else MUTED
            f.box(x+191-(length if val<0 else 0),y-15,length,17,color,2)
            f.text(x+362,y,f"{val:+,.2f}" if val else "0.00",20,color,600,"end")
        gain=b["pairs"][k]["gain"]/100
        f.box(x-2,444,376,60,LIGHT if gain>0 else SAND)
        f.text(x+355,483,f"{gain:+,.2f}",25,SEA if gain>0 else RUST,650,"end")
    f.text(38,484,"同货源结余变化",22,INK,700)
    f.save(folder,"02_加装差额","30 天开发回放。只移走加装票并固定其他班次时，两组分别为 −1.08 元与 −18.24 元。")


def floors(folder,scope):
    f=Figure("本仓订单的收入上界能否支付车费和每车目标？",
        "按本仓备货组的 30 天时钟，同一目的点的扫描间隔不超过 48 小时，包含重复模板。单位为元。",632)
    for x,c,s in [(36,SEA,"任意直立单层"),(299,"#82a9bf","只限载重与体积"),(611,RUST,"合同车费加 3,000 元")]:
        f.box(x,113,20 if c!=RUST else 4,17,c,1)
        f.text(x+34,129,s,18)
    data=scope["capacity"]["LOCAL"]["byVehicle"]
    origin=164;scale=.0715
    for v in range(0,12001,3000):
        x=origin+v*scale
        f.box(x,160,1,356,LINE,0)
        f.text(x,548,f"{v:,}",17,MUTED,400,"middle")
    for j,(mm,q) in enumerate(data.items()):
        y=183+j*71
        f.text(37,y+15,f"{int(mm)/1000:g} 米",20,INK,650)
        for key,yy,c in [("floor",y,SEA),("unlimited",y+23,"#82a9bf")]:
            n=q["maxFen"][key]/100
            f.box(origin,yy-13,n*scale,16,c,2)
            # Leave enough clearance when the goal line intersects the top of a bar.
            end=origin+min(n,q["thresholdFen"]/100)*scale-10
            f.text(end,yy,f"{n:,.2f}",15,"#ffffff" if key=="floor" else "#102c3d",650,"end")
        f.box(origin+q["thresholdFen"]/100*scale-1,y-20,3,56,RUST,0)
    f.save(folder,"03_车型门槛","不扣装卸和等待。放宽后上界越过红线仅表示尚不能排除，不能证明存在可行摆位。")


def run():
    with Run("figures","figures",EXTRACTS+["figures.py",ROOT/"experiments/linyi_automation/browser_check.py"]) as r:
        trusted(r)
        bridge,_,levels=proof(r)
        target=r.out/"figures"
        target.mkdir()
        flow(target);change(target,bridge);floors(target,levels)
        records={}
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=browser.new_page(offline=True,viewport={"width":1200,"height":720})
            for path in sorted(target.glob("*.svg")):
                page.goto(path.as_uri())
                page.evaluate("document.fonts.ready")
                metrics=page.evaluate("""() => {
                   const svg=document.querySelector('svg'), box=svg.getBoundingClientRect();
                   const rects=Array.from(svg.querySelectorAll('text'),t=>t.getBoundingClientRect())
                   return [rects.length,rects.filter(t=>t.left<0||t.right>box.right||t.top<0||t.bottom>box.bottom).length,
                     rects.filter((a,i)=>rects.slice(i+1).some(b=>a.left<b.right&&a.right>b.left&&a.top+2<b.bottom&&a.bottom-2>b.top)).length]
                }""")
                page.locator("svg").screenshot(path=r.private/(path.stem+".png"))
                records[path.name]=dict(sha256=digest(path),text=metrics[0],outside=metrics[1],overlap=metrics[2])
            browser.close()
        dump(r.out/"layout.json",records)
        check(all(not x["outside"] and not x["overlap"] for x in records.values()),"SVG text collision")


if __name__=="__main__":
    run()
