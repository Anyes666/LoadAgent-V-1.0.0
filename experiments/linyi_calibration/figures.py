"""Rebuild the four research figures from sealed non-identifying summaries."""
import sys
from html import escape
from xml.etree.ElementTree import fromstring
from playwright.sync_api import sync_playwright
from experiments.linyi_automation.browser_check import CHROME
from .archive import Run, read, check, digest, dump

NAVY="#173554"
TEAL="#00756E"
INK="#142A3D"
AMBER="#945207"
WARM="#FDF0DF"
GRAY="#4C6376"
LINE="#D6E1E6"
BLUE="#4676BA"
ICE="#ECF3FC"
MINT="#E1F4EF"
WHITE="#FFFFFF"
class Chart:
    def __init__(self,n,title,subtitle,h=596):
        self.h=h
        self.parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="{h}" viewBox="0 0 1160 {h}" role="img" aria-label="{escape(title)}">',
                   f'<title>{escape(title)}</title><desc>{escape(subtitle)}</desc>',
                   '<style>text{font-family:"Microsoft YaHei","Noto Sans CJK SC","PingFang SC",sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1160,h,WHITE)
        self.rect(32,27,6,34,TEAL)
        self.text(54,54,title,27,INK,700)
        self.text(1124,50,f"LY-CAL   /   {n:02}",16,TEAL,700,"end")
        self.text(54,91,subtitle,18,GRAY)
        self.line(32,112,1128,112)
    def rect(self,x,y,w,h,color):
        self.parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{color}"/>')
    def text(self,x,y,t,size=18,color=INK,b=400,loc="start"):
        self.parts.append(f'<text x="{x:.2f}" y="{y:.2f}" fill="{color}" font-size="{size}" font-weight="{b}" text-anchor="{loc}">{escape(t)}</text>')
    def line(self,x,y,u,v,color=LINE,w=1,dash="none"):
        self.parts.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{u:.2f}" y2="{v:.2f}" stroke="{color}" stroke-width="{w}" stroke-dasharray="{dash}"/>')
    def end(self,foot):
        self.line(32,self.h-55,1128,self.h-55)
        self.text(36,self.h-20,foot,16,GRAY)
        return "\n".join(self.parts+["</svg>"])

def flow(a,d):
    c=Chart(1,"全量订单分流与整车资格复核","首日按票计。上图三类互斥，下图只复核旧版整车候选，候选票数不能与全量分流相加。",593)
    p=a["all"]
    for n,name,key in ((0,"全部原始模板","all"),(1,"其中旧版未发","former940")):
        y=136+n*69
        c.text(36,y+22,name,18,INK,700)
        c.text(36,y+46,f'{a[key]["n"]:,} 票',16,GRAY)
        x=205
        for title,col,cat in (("普通",TEAL,"STANDARD"),("专项",BLUE,"EXPERT"),("隔离",NAVY,"ISO")):
            v=a[key]["channels"][cat]
            w=v/a[key]["n"]*920
            c.rect(x,y,w-2,52,col)
            c.text(x+w/2,y+33,f"{title}   {v}",19,WHITE,700,"middle")
            x+=w
    c.line(32,282,1128,282)
    c.text(36,318,"原候选的逐步核减",20,INK,700)
    cases=[("原整车候选",p["oldBulk"],"含形态冲突"),("复查货形后",p["bulk"],"仍需申报 19 票"),
      ("再检查身份",a["restricted"]["bulk"],"仍缺实测凭证"),("模拟整车发运",d["own"],"首日均转外购")]
    for j,(title,v,sub) in enumerate(cases):
        x=36+282*j
        c.rect(x,345,239,149,ICE if j<3 else WARM)
        c.text(x+18,376,title,18)
        c.text(x+18,432,str(v),40,TEAL if j<3 else AMBER,700)
        c.text(x+18,471,sub,17,GRAY)
        if j<3:
            c.line(x+245,417,x+274,417,GRAY,2)
            c.line(x+266,410,x+274,417,GRAY,2)
            c.line(x+266,424,x+274,417,GRAY,2)
    check(p["bulk"]-a["restricted"]["bulk"]==19 and d["own"]==0,"figure 1 revision")
    return c.end("形态复查移出 11 票。普通路径仍需按票审核，专项与隔离路径保留交接、费用和未核实状态。")

def matrix(res):
    c=Chart(2,"跨日集货的整车毛利上界","30 天主账固定扫描时刻，同线 48 小时闭区间，五种合同车型各扣对应车费。单位为元／车。",634)
    heads=["模板副本计法","单层面积","两倍面积","不限地板面积"]
    for x,t in zip((36,498,748,998),heads):
        c.text(x,149,t,18,GRAY,700,"start" if x==36 else "middle")
    j=0
    for group,desc,methods in (("trial","A   原底面试装通过的 677 个模板",3),("square","B   允许补充申报的 20 个方底候选",1)):
        y=170 if group=="trial" else 421
        c.text(36,y+20,desc,19,INK,700)
        for row,key in enumerate(("oneCopy","onePerArrivalDay","replayed") if methods==3 else ("replayed",)):
            pos=y+36+62*row
            c.text(36,pos+34,dict(oneCopy="每模板仅一次",onePerArrivalDay="每模板每天一次",replayed="保留所有重采样副本")[key],18)
            for i,col in enumerate(("single","twiceArea","noArea")):
                x=376+250*i
                v=res[group]["bounds"][key][col]["maxFen"]/100
                c.rect(x,pos,244,54,ICE if v<3000 else WARM)
                c.text(x+122,pos+36,f"{v:,.2f}".replace("-","−"),21,NAVY if v<3000 else AMBER,700,"middle")
    for x,col,t in ((36,ICE,"上界低于 3,000 元，可排除达标"),(519,WARM,"上界达到 3,000 元，只能说明尚未排除")):
        c.rect(x,539,24,21,col)
        c.text(x+34,556,t,17)
    return c.end("各单元格取所有线路与时刻的最大上界，仍计装具质量和外廓。两倍面积仅放松算式，不授权堆叠。")

def warehouse(z):
    c=Chart(3,"到货、离场与日末待发订单","30 天主账。上图按自然日统计流量，下图统计每天结束前尚未发车的订单，均以票计。",694)
    days=z["daily"]
    check(len(days)==30 and sum(d["inflow"]-d["exits"] for d in days)==days[-1]["unshipped"],"days")
    top1=max(max(d["inflow"],d["exits"]) for d in days)
    labels=(("inflow","到货",NAVY),("exits","离场",TEAL),("beforeUnload","等卸货",AMBER),
            ("inWarehouse","仓内",BLUE),("pendingOffsite","移交后待发",TEAL))
    x0=94
    w=34
    for start,ss in ((122,labels[:2]),(369,labels[2:])):
        for i,(_,t,col) in enumerate(ss):
            x=88+150*i
            c.rect(x,start+3,26,12,col)
            c.text(x+36,start+16,t,16)
    for j,(bottom,high) in enumerate(((330,(top1+499)//500*500),(591,1000))):
        scale=166/high
        for q in (0,0.5,1):
            y=bottom-q*166
            c.line(82,y,1124,y)
            c.text(73,y+6,f"{round(q*high):,}",15,GRAY,400,"end")
        for i,d in enumerate(days):
            x=x0+w*i
            if j==0:
                for k,(key,_,color) in enumerate(labels[:2]):
                    h=d[key]*scale
                    c.rect(x+2+13*k,bottom-h,12,h,color)
            else:
                y=bottom
                for key,_,color in labels[2:]:
                    h=d[key]*scale
                    y-=h
                    c.rect(x+2,y,25,h,color)
                if d["unshipped"]==max(q["unshipped"] for q in days) or i==29:
                    c.text(x+15,y-8,f'{d["unshipped"]}',16,INK,700,"middle")
            if i in (0,4,9,14,19,24,29):
                c.text(x+15,bottom+25,str(i+1),15,GRAY,400,"middle")
        c.text(1125,bottom+25,"日",15,GRAY,400,"end")
    return c.end("日末库存取次日零点之前的状态。第 30 天末移交后的 305 票到第 31 天 02:00 全部模拟发车。")

def finance(s,a):
    c=Chart(4,"外购服务的买卖双方资金边界","30 天主账，单位为万元。供应方只承运本批货物，按五种合同车估算，先放开装载几何和车源紧张约束。",614)
    f=a["account"]["finances"]
    dep=s["supply"]["profiles"]["all"]["cost"]["tests"]["departure"]
    flex=s["flex"]
    bars=[("本账模拟采购额",f["purchaseFen"],TEAL),
          ("固定同线班次 · 只计车费",dep["salesFloorFen"],NAVY),
          ("弹性发车 · 可混装 · 只计车费",flex["all_mixed"]["costFloorFen"],BLUE),
          ("弹性发车 · 分三类 · 只计车费",flex["all_segregated"]["costFloorFen"],BLUE),
          ("弹性发车 · 可混装 · 加卖方目标",flex["all_mixed"]["targetFloorFen"],NAVY),
          ("弹性发车 · 分三类 · 加卖方目标",flex["all_segregated"]["targetFloorFen"],NAVY)]
    cash=(f["bookBudgetFen"]-1)/1e6
    x0=336
    k=0.56
    c.text(x0+k*cash,147,f"买方保留 1 分钱的最高预算   {cash:,.2f}",17,AMBER,700,"middle")
    for v in range(0,1201,300):
        c.line(x0+v*k,165,x0+v*k,504)
        c.text(x0+v*k,529,f"{v:,}",15,GRAY,400,"middle")
    for i,(t,value,col) in enumerate(bars):
        w=value/1e6*k
        y=172+i*56
        c.text(36,y+23,t,17)
        c.rect(x0,y,w,32,col)
        if 0 < w-k*cash < 90:
            c.text(x0+w+10,y+23,f"{value/1e6:,.2f}",17,col,700)
        else:
            c.text(x0+w-10,y+23,f"{value/1e6:,.2f}",17,WHITE,700,"end")
    c.line(x0+k*cash,156,x0+k*cash,504,AMBER,2,"6 4")
    return c.end("后五行均为必要条件下界。卖方每车 3,000 元仅作压力假设。低于预算仍可能因时刻冲突、货物相容性或车费不足而失败。")

def run(screen,confirm,press,roll):
    with Run("figures","figures "+" ".join((screen,confirm,press,roll)),
             ["figures.py"],format="SVG") as r:
        a,_,_=r.source(screen,"screen",["screen.json"])
        b,_,_=r.source(confirm,"confirmation",["summary.json","sides.json"])
        z,_,_=r.source(press,"pressure",["pressure.json"])
        g,_,_=r.source(roll,"rolling",["rolling.json"])
        main=read(b/"summary.json")["cases"]
        sides=read(b/"sides.json")["cases"]
        files={"01-cargo":flow(read(a/"screen.json")["stats"],main["1_ID"]),
                "02-bounds":matrix(read(g/"rolling.json")["cases"]),
                "03-pressure":warehouse(read(z/"pressure.json")["cases"]["30_ID"]),
                "04-budget":finance(sides["30_ID"],main["30_ID"])}
        out={}
        with sync_playwright() as pw:
            engine=pw.chromium.launch(executable_path=str(CHROME),headless=True)
            tab=engine.new_page(viewport={"width":1160,"height":750},device_scale_factor=1.5,offline=True)
            for k,svg in files.items():
                fromstring(svg)
                path=r.out/(k+".svg")
                path.write_text(svg,encoding="utf-8",newline="\n")
                tab.goto(path.as_uri())
                tab.evaluate("document.fonts.ready")
                overflow=tab.evaluate("""Array.from(document.querySelectorAll("text")).filter(t=>{
                    const b=t.getBBox()
                    return b.x<0 || b.y<0 || b.x+b.width>1160 || b.y+b.height>document.documentElement.height.baseVal.value
                }).length""")
                check(not overflow,"figure boundary")
                tab.locator("svg").screenshot(path=r.out/(k+".png"))
                out[k]=dict(svg=digest(path),overflow=overflow)
            engine.close()
        dump(r.out/"figures.json",out)
if __name__=="__main__":
    run(*sys.argv[1:])
