"""Financial diagrams with values drawn directly from the sealed registers."""
from html import escape
from playwright.sync_api import sync_playwright
from .archive import Run,dump,check,digest,read,ROOT
from .browser import runtime
from .tables import source
from .web import feed,FILES


class Sheet:
    def __init__(self,title,height):
        self.h=height
        self.lines=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {height}" width="1200" height="{height}" role="img">',
                    f'<title>{escape(title)}</title>',
                    '<style>text{font-family:"Microsoft YaHei UI", "Microsoft YaHei", sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1200,height,"#ffffff")
        self.text(42,54,title,30,700)
        self.text(1158,51,"LoadAgent    /    LY-VIA-1.0",17,600,"#34716a","end")

    def rect(self,x,y,w,h,color="#edf3f3",r=0):
        self.lines.append(f'<rect x="{x:.2f}" y="{y}" width="{w:.2f}" height="{h}" rx="{r}" fill="{color}"/>')

    def text(self,x,y,s,size=19,weight=400,color="#18393a",anchor="start"):
        self.lines.append(f'<text x="{x:.2f}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{escape(str(s))}</text>')

    def finish(self):
        return "\n".join(self.lines+["</svg>"])+"\n"


def num(v,signed=False):
    return ("+" if v>0 and signed else "")+f"{v/100:,.2f}"


def ceilings(f):
    rows=[r for r in f["stats"] if (r["clock"],r["scope"],r["length"])==("EXT","ALL",17500)]
    s=Sheet("本仓独立组车  /  17.5 米合同车能覆盖车费吗",686)
    s.text(42,93,"委托扫描时钟  ·  同点全部副本  ·  5,542 个重叠窗口  ·  条形表示各口径净运费上界，金额为元",18,400,"#47676a")
    scale=626/1450000
    left=242
    price=rows[0]["fee"]
    s.text(42,153,"叠放与物量条件",17,600)
    s.text(963,153,"净运费上界",17,600,anchor="end")
    s.text(1157,153,"扣作业后 B* 上界",17,600,anchor="end")
    for i,r in enumerate(rows):
        y=190+50*i
        s.rect(left,y-15,625,22,"#ebf1f0",3)
        s.rect(left,y-15,r["maxA"]*scale,22,("#277c73" if i<4 else "#80a7ac" if i<7 else "#b5bfc5"),3)
        s.text(42,y+2,f["sideNames"][r["side"]],18)
        s.text(963,y+2,num(r["maxA"]),18,600,anchor="end")
        s.text(1157,y+2,"未定义" if i==7 else num(r["maxDirect"]-price),18,600,"#933b1d" if i<7 else "#586f71","end")
    for v,title,color in ((price,"整车费","#213f47"),(price+300000,"车费加目标","#ac521d")):
        x=left+v*scale
        s.rect(x-1,161,2,401,color)
        s.text(x,125,title,15,500,color,"middle")
        s.text(x,147,num(v),16,600,color,"middle")
    s.rect(42,587,1116,76,"#edf6f4",10)
    s.text(61,617,"有限叠放时，净运费上界低于车费。放开地板约束后，含具重方口径仍无法覆盖作业与车费。",19,600)
    s.text(61,646,"各列峰值可能来自不同窗口。上界超过门槛只说明尚未排除，不能据此判定能装下或能发车。",17,400,"#4d6a6a")
    return s.finish()


def bridge(f):
    s=Sheet("同一原批加装  /  五次机会带来的结余变化",727)
    book=f["windows"]["30"]
    pair=book["pairs"]["N2"]
    detail=f["sensitive"]["30"]["arms"]["N2"]
    s.text(42,94,"次日 04:00 叫车  ·  同一目的点且发货部门同名  ·  相对同一原批单发  ·  金额为元",18,400,"#47676a")
    s.text(42,152,"全仓收支分解",21,600)
    s.text(651,152,"按 7 天分段，末段 2 天含清场",21,600)
    s.rect(608,130,1,389,"#cedeDE")
    for x in [330,906]:
        s.rect(x,175,1.4,297,"#819b99")
    keys=["ownShipment","trip","otherOrders","topup","salary"]
    labels=["加装票","原车作业","其他票","委托补差","排班工资"]
    for j,p in enumerate(detail["periods"]):
        y=210+j*57
        for x,m,v,label in ((330,1.18,pair["components"][keys[j]],labels[j]),
                          (906,.49,p["signed"],str(j*7+1)+"–"+str(min(30,j*7+7))+" 日")):
            s.text(x-250,y,label,18)
            color="#077468" if v>0 else "#b65025" if v<0 else "#627c7c"
            w=m*abs(v)/100
            s.rect(x-w if v<0 else x,y-19,w,24,color,3)
            s.text(x+242,y,num(v,True),18,600,color,"end")
    s.rect(42,496,1116,101,"#123f40",12)
    for x,label,z in [(65,"整仓合计",pair["gain"]),(435,"其他班次固定",pair["fixed"]["noRebatch"]),
                      (790,"固定其他班次且不退购位费",pair["fixed"]["nonRefundable"])]:
        s.text(x,527,label,17,500,"#d4e8e9")
        s.text(x,575,num(z,True),32,700,"#9defd2" if z>=0 else "#ffd3b6")
    s.text(43,641,"五次加装源于两个订单模板和一条原批记录。分段波动较大，各段相互关联，不计算独立重复的显著性。",18)
    s.text(43,679,"每票额外支出超过 "+num(detail["feeCap"])+" 元即失去整仓正增益。此处固定已发生的业务动作，不重新安排车次。",18)
    return s.finish()


def run():
    with Run("figures","figures",FILES+["figures.py",ROOT/"experiments/linyi_automation/browser_check.py"],charts=2) as r:
        f=source(r)
        check(f==read(feed(r)),"figure basis")
        meta={}
        with sync_playwright() as motor:
            b=motor.chromium.launch(executable_path=runtime.CHROME,headless=True)
            p=b.new_page(offline=True,viewport=dict(width=1200,height=750))
            for name,fn in (("ceilings",ceilings),("bridge",bridge)):
                path=r.out/"figures"/(name+".svg")
                path.parent.mkdir(exist_ok=True)
                with path.open("x",encoding="utf-8",newline="\n") as s:
                    s.write(fn(f))
                p.goto(path.as_uri())
                p.evaluate("document.fonts.ready")
                overflow=p.evaluate("""[...document.querySelectorAll('text')].filter(t=>{
                    const r=t.getBBox();return r.x<0||r.x+r.width>1200||r.y<0||r.y+r.height>t.ownerSVGElement.viewBox.baseVal.height}).length""")
                check(overflow==0 and p.locator("text").count()>15,"image bounds")
                p.locator("svg").screenshot(path=r.private/(name+".png"))
                meta[name]=dict(sha=digest(path),outOfView=overflow)
            b.close()
        dump(r.out/"figures.json",meta)


if __name__=="__main__":
    run()
