"""Financial diagrams with values drawn directly from the sealed registers."""
from html import escape
from playwright.sync_api import sync_playwright
from .archive import Run,dump,check,digest,read,ROOT
from .browser import runtime
from .receipts import book
from .web import FILES


class Sheet:
    def __init__(self,title,height):
        self.h=height
        self.lines=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {height}" width="1200" height="{height}" role="img">',
                    f'<title>{escape(title)}</title>',
                    '<style>text{font-family:"Microsoft YaHei UI", "Microsoft YaHei", sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1200,height,"#ffffff")
        self.text(42,54,title,30,700)
        self.text(1158,51,"LoadAgent    /    LY-ECO-1.0",17,600,"#34716a","end")

    def rect(self,x,y,w,h,color="#edf3f3",r=0):
        self.lines.append(f'<rect x="{x:.2f}" y="{y}" width="{w:.2f}" height="{h}" rx="{r}" fill="{color}"/>')

    def text(self,x,y,s,size=19,weight=400,color="#18393a",anchor="start"):
        self.lines.append(f'<text x="{x:.2f}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{escape(str(s))}</text>')

    def finish(self):
        return "\n".join(self.lines+["</svg>"])+"\n"


def num(v,signed=False):
    return ("+" if v>0 and signed else "")+f"{v/100:,.2f}"


def costs(x):
    f=x["bridge"]
    d=f["delta"]
    wait=sum(d[k] for k in ("preWait","readyWait","postWait"))
    changes=[("货物等待",wait),("装具材料",d["packing"]),("购位款",d["price"]),
             ("原班补差",d["topup"]),("排班工资",d["salary"])]
    s=Sheet("同一批货物，为什么从结余转为亏损",575)
    s.text(42,95,"30 天固定流   /   41,334 票   /   净额 8,495,057 元保持不变   /   金额单位为元",18,400,"#536c70")
    origin=339
    scale=152/14000000
    s.rect(42,origin,1116,1,"#688185")
    s.text(29,origin+5,"0",15,500,"#688185","end")
    start=f["ext"]["profit"]
    after=f["local"]["profit"]
    seq=[("直接委托",0,start)]
    for label,v in changes:
        seq.append((label,start,start-v))
        start-=v
    check(start==after,"unbalanced waterfall")
    seq.append(("制备退回",0,after))
    for i,(label,a,b) in enumerate(seq):
        left=58+i*159
        high,low=origin-max(a,b)*scale,origin-min(a,b)*scale
        col="#14776d" if not i else "#923f27" if i==6 else "#c88328"
        s.rect(left,high,120,low-high,col,3)
        s.text(left+60,481,label,19,600,anchor="middle")
        s.text(left+60,(high-13 if i<6 else low+27),num(b-a),18,650,col,"middle")
        if i<6:
            y=origin-b*scale
            s.lines.append(f'<path d="M{left+120} {y}h39" fill="none" stroke="#759395" stroke-dasharray="5 3"/>')
    s.rect(42,508,1116,52,"#edf6f4",6)
    s.text(59,541,f'同收入增支 {num(d["cost"])} 元。等待占 {100*wait/d["cost"]:.1f}%，材料占 {100*d["packing"]/d["cost"]:.1f}%。两次都保留全量委托，交接费用相同。',18,500)
    return s.finish()


def prices(x):
    s=Sheet("仅比较运输报价，购位款能抵一辆整车吗",566)
    s.text(42,93,"197 种严格模板   /   登记重方逐票计价   /   含具单层底面积   /   任意重复的乐观上界",18,400,"#506c70")
    for xx,txt,col in ((203,"购位款上界","#168074"),(402,"整车费","#143948")):
        s.rect(xx,119,21,13,col,2)
        s.text(xx+30,132,txt,16)
    s.text(945,133,"差额（元）",17,600,anchor="end")
    s.text(1150,133,"等价计费吨",17,600,anchor="end")
    for j,t in enumerate(x["tariff"]["fleet"]):
        y=186+65*j
        fee=t["feeFen"]
        q=t["singleLayerPurchaseUpperFen"]
        s.text(48,y+6,f'{t["lengthMm"]/1000:g} 米',20,600)
        for v,o,col in ((q,-22,"#168074"),(fee,3,"#143948")):
            w=v/823048*530
            s.rect(203,y+o,w,17,col,2)
            s.text(212+w,y+o+14,num(v),16,500)
        s.text(945,y+5,num(fee-q),19,650,"#953a20","end")
        n,d=t["equalTariffQ"]
        s.text(1150,y+5,f"{n/d:.3f}",19,600,anchor="end")
    s.rect(42,489,1116,55,"#edf6f4",6)
    s.text(58,523,"费率约 229.06 元 / 计费吨。图中只比购位款与整车费。模型按原班重算退款，实际退费规则未知。",17,500)
    return s.finish()


def focus(x):
    f=x["point"]
    s=Sheet("表面上有机会的窗口，分别做两次复查",573)
    s.text(42,93,"假设补证到 640 个模板   /   逐车净额减车费至少 3,000 元   /   作业后保本   /   比直接委托节省",18,400,"#546c70")
    s.text(42,138,"目的点 L04-P01　·　候选数为重叠的时间窗口，不能相加为趟数。",18,600)
    for i,z in enumerate(f["cases"]):
        left=42+i*378
        s.rect(left,166,358,308,"#f2f6f6",11)
        s.text(left+18,204,f'{z["length"]/1000:g} 米   /   '+("同目的点" if z["group"]=="STOP" else "同部门同点"),20,700)
        s.text(left+18,252,str(z["windows"]),34,700,"#14776d")
        s.text(left+90,249,"个单层面积初筛窗口",17)
        s.text(left+18,292,"至少需要净额",16)
        s.text(left+333,292,num(z["required"]),18,650,"#173a47","end")
        for k,(caption,key,count) in enumerate((("每个模板每日仅一次","maxFirst","dailyCount"),
                                                  ("保留重复，按单列","maxLine","lineCount"))):
            y=319+k*71
            s.text(left+18,y+8,caption,16,600)
            s.text(left+333,y+8,f'剩 {z[count]} 个',16,650,"#953a20","end")
            s.rect(left+18,y+25,176,11,"#d4e4e4",2)
            s.rect(left+18,y+25,176*z[key]/z["required"],11,"#25867d",2)
            s.text(left+333,y+36,num(z[key]),18,600,"#173a47","end")
    s.text(42,516,"条长表示复查后的净额上界占最低所需净额的比例。每一项都从原窗口重新计算，金额为元。",17)
    s.text(42,548,"这 28 个模板中净额最高的三个合计占 %.2f%%，尚未通过严格准入。"%(100*f["firstThree"]/f["net"]),17,500,"#536d71")
    return s.finish()


def run():
    with Run("figures","figures",FILES+["figures.py",ROOT/"experiments/linyi_automation/browser_check.py"]) as r:
        x=book(r)
        meta={}
        with sync_playwright() as motor:
            browser=motor.chromium.launch(executable_path=runtime.CHROME,headless=True)
            p=browser.new_page(offline=True,viewport=dict(width=1200,height=600))
            for name,fn in (("costs",costs),("prices",prices),("point",focus)):
                path=r.out/(name+".svg")
                with path.open("x",encoding="utf-8",newline="\n") as file:
                    file.write(fn(x))
                p.set_content('<html><body style="margin:0">'+path.read_text(encoding="utf-8")+'</body></html>')
                problems=p.evaluate("""() => {
                    const texts=[...document.querySelectorAll("text")],box=texts.map(t=>t.getBBox())
                    return box.filter((r,i)=>r.x<0||r.x+r.width>1200||r.y<0||
                        r.y+r.height>texts[0].ownerSVGElement.viewBox.baseVal.height||
                        box.slice(i+1).some(b=>Math.min(b.right,r.right)-Math.max(b.left,r.left)>1&&
                          Math.min(b.bottom,r.bottom)-Math.max(b.top,r.top)>1)).length}""")
                p.locator("svg").screenshot(path=r.private/(name+".png"))
                check(not problems,"overlap in "+name)
                meta[name]=dict(sha=digest(path),outOfView=problems)
            browser.close()
        dump(r.out/"figures.json",meta)


if __name__=="__main__":
    run()
