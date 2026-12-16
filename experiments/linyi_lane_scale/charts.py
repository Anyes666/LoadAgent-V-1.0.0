"""Publication-sized, standalone SVGs from the signed summary values."""
from html import escape
from xml.etree import ElementTree
from .archive import check

NAVY="#15394b"
TEAL="#00766f"
LIGHT="#e7f3f1"
GRAY="#4b6572"
RULE="#d9e3e6"
ORANGE="#a14518"
BLUE="#386386"


class Chart:
    def __init__(self,num,title,sub,h):
        self.h=h
        self.parts=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 {h}" width="1120" height="{h}" '
            'role="img" aria-labelledby="name sub">',
            '<title id="name">'+escape(title)+'</title><desc id="sub">'+escape(sub)+'</desc>',
            '<style>text{font-family:"Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;'
            'font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,1120,h,"#fff")
        self.rect(28,29,6,26,TEAL)
        self.text(50,51,title,24,NAVY,"start",700)
        self.text(1085,51,"LY-SCALE  /  "+str(num).zfill(2),15,TEAL,"end",600)
        self.text(50,85,sub,16,GRAY)
        self.line(30,105,1090,105)

    def text(self,x,y,txt,size=16,fill=NAVY,anchor="start",weight=400):
        self.parts.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
                          f'font-weight="{weight}">'+escape(str(txt))+'</text>')

    def rect(self,x,y,w,h,c,rad=0):
        self.parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{rad}" fill="{c}"/>')

    def line(self,x,y,x2,y2,c=RULE,w=1,dashed=False):
        dot=' stroke-dasharray="6 6"' if dashed else ''
        self.parts.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{c}" '
                          f'stroke-width="{w}"{dot}/>')

    def point(self,x,y,col):
        self.parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="{col}" stroke="white" stroke-width="1.5"/>')

    def finish(self,caption):
        self.line(30,self.h-56,1090,self.h-56)
        self.text(44,self.h-22,caption,15,GRAY)
        svg="\n".join(self.parts+["</svg>"])+"\n"
        ElementTree.fromstring(svg)
        check("<script" not in svg and "href=" not in svg,"external graphic")
        return svg


def supply(d):
    c=Chart(1,"每条专线每天能看到多少货",
            "严格准入，每个到货日每种模板只计首份。净额按 30 天平均，直达能力须回到同一目的点核对。",740)
    for x,t,a in [(46,"候选专线","start"),(275,"日均票","end"),(345,"0 至 3,000 元","start"),
                  (757,"日均净额","end"),(920,"同构要求 / 票","end"),(1060,"最低车数","end")]:
        c.text(x,139,t,15,GRAY,a)
    for i,line in enumerate(d["network"]):
        code=line["code"]
        row=next(v for v in d["locations"] if v["location"]==code)["S1"]
        v=next(x for x in d["matrix"] if x["location"]==code and x["pool"]=="S1" and x["length"]==17500)
        value=row["net"]/3000
        ypos=173+39*i
        if i%2==0:
            c.rect(32,ypos-24,1056,36,"#f5f8fa",4)
        c.text(45,ypos,code,15,GRAY)
        c.text(94,ypos,line["name"],16,NAVY,"start",600)
        c.text(275,ypos,f'{row["flow"]/30:.2f}',16,NAVY,"end")
        c.rect(345,ypos-13,300,13,"#e2ebef",2)
        c.rect(345,ypos-13,value/10,13,TEAL if code=="L07" else "#6387a0",2)
        c.text(757,ypos,f"{value:,.2f}",16,TEAL if code=="L07" else NAVY,"end",600)
        c.text(920,ypos,v["mix"]["meanRounded"],16,NAVY,"end")
        c.text(1060,ypos,v["cadence"][0]["fleetMinimum"],16,NAVY,"end")
    c.text(45,660,"17.5 米每日一班要求每班净额至少 11,230.48 元。各线按最短路时估计的持续周转需求均超过同档 2 台。",16,ORANGE)
    return c.finish("表 01、04、05　·　同构按首日货谱折算，金额条从 0 至 3,000 元。仅为收入与周转条件，未判定为可装车数。")


def stages(d):
    c=Chart(2,"货量放大和货类放宽分别能解决什么",
        "左侧放开供应数量，固定严格货谱。右侧放宽货类，恢复有限的扫描时窗与整票条件。",576)
    t=d["integral"]["focus"]
    c.line(569,130,569,490)
    c.text(46,148,"严格货谱中的最佳单车毛利上界",18,NAVY,"start",650)
    c.text(598,148,"长春线的重叠候选窗口",18,NAVY,"start",650)
    for i,(name,num) in enumerate([("横向投影",t["original"]),("双轴投影",t["fractional"]),("再计整票",t["upper"])]):
        x=165
        y=213+91*i
        c.text(46,y,name)
        c.rect(x,y-16,260,18,"#e9eff1",3)
        c.rect(x,y-16,260*(num-t["fee"])/300000,18,BLUE if i==0 else TEAL,3)
        c.text(535,y,f'{(num-t["fee"])/100:,.2f}',17,NAVY,"end",600)
    c.line(425,182,425,420,ORANGE,2,True)
    c.text(425,447,"目标 3,000 元",15,ORANGE,"middle")
    c.text(46,484,f'仍差 {t["gap"]/100:.2f} 元。降价至此也未证明可行。',15,GRAY)
    records=[x for x in d["integral"]["clocks"] if x["pool"]=="B" and x["clock"]=="FLEX"]
    a,b=records[-2:]
    pts=[(a["oldRemaining"]+b["oldRemaining"],"原始车型与扫描秒组合","13 米 16 个，17.5 米 155 个"),
         (a["timingOnly"]+b["timingOnly"],"时效与原班费用再核","重算最低作业和可退费用"),
         (b["projected"]+a["projected"],"重方与双轴投影合并","仅余 17.5 米的部分起点"),
         (d["integral"]["wholeRemaining"],"整票计数后","净额至多 11,190 元，差 40.48 元")]
    for k,(n,text,sub) in enumerate(pts):
        y=202+81*k
        c.rect(598,y-23,74,44,LIGHT,6)
        c.text(635,y+7,n,23,TEAL,"middle",700)
        c.text(695,y-3,text,17,NAVY,"start",600)
        c.text(695,y+21,sub,15,GRAY)
    return c.finish("表 07–09　·　固定方向单层，货齐后叫车。上界低于目标可以排除，反向不能作为装车或实际运输的证明。")

def exposure(d):
    t=d["ledger"]["totals"]
    c=Chart(3,"委托运力的线路贡献和全仓余额",
        "各线先扣购位、最低结算补差、交接和等待，工资在全仓统一扣除。各行金额单位为万元。",710)
    x=338
    c.text(46,137,"30 天线路贡献",17,NAVY,"start",650)
    for a in (-10,0,10,20,30,40):
        c.text(x+8*a,140,str(a),14,GRAY,"middle")
        c.line(x+8*a,156,x+8*a,608,"#b1c5cc" if a==0 else "#e5ecef")
    for i,line in enumerate(d["network"]):
        y=177+i*38
        c.text(46,y,line["name"],16)
        a=d["ledger"]["lane"][line["code"]]["preSalaryContributionFen"]/10**6
        col=TEAL if a>=0 else ORANGE
        c.rect(x+min(0,a)*8,y-14,8*abs(a),15,col,2)
        c.text(760,y,f"{a:+.2f}",16,col,"end",600)
    c.rect(799,128,286,476,"#f2f7f8",11)
    for i,(name,a) in enumerate([("工资前合计",t["preSalaryContributionFen"]),
            ("统一工资",-t["salaryFen"]),("全仓余额",t["profitFen"])]):
        y=171+101*i
        c.text(825,y,name,16,GRAY)
        c.text(825,y+41,f"{a/1000000:+.4f}",27,TEAL if i==2 else NAVY,"start",700)
    c.line(825,441,1055,441,"#beccd1")
    c.text(825,478,"购位报价至多",16,GRAY)
    c.text(825,516,"234.21 元 / 计费吨",21,NAVY,"start",650)
    c.text(825,555,"再涨 1 分，结余转负",16,ORANGE)
    c.text(46,636,"沈阳、东胜、锦州葫芦岛三条线的工资前贡献已为负。仍保留所有订单，未假设能拒单或转移成本。",16,ORANGE)
    return c.finish("表 10–13　·　班表与其他费用冻结，收入按净运费代理。固定配额缺 201 班，全量委托依赖同类运力调剂。")


def risk(d):
    c=Chart(4,"提前留货的成功率要多高",
        "五次底货义务固定，退款 100%，叫车时即时获知成败，无新增作业时长。纵轴为五次合计期望增量。",620)
    bars=[x for x in d["reserved"]["grid"] if x["noticeLagS"]==0 and
          x["extraEachEndS"]==0 and x["refundPct"]==100]
    check(len(bars)==2,"risk cases")
    def x(p):
        return 105+p*8.95
    def y(n):
        return 172+(80-n)*.44
    for pos in (-600,-400,-200,0,100):
        c.line(x(0),y(pos),x(100),y(pos),"#8ca4ad" if pos==0 else RULE,2 if pos==0 else 1)
        c.text(87,y(pos)+5,str(pos),15,GRAY,"end")
    for k in (0,20,40,60,80,100):
        c.text(x(k),531,f"{k}%",15,GRAY,"middle")
    for j,(label,item,color) in enumerate(zip(("后续班余量","另付保底"),bars,(TEAL,ORANGE))):
        a,b=item["failureFen"]/100,item["successFen"]/100
        p=item["strictBps"]/100
        c.line(x(0),y(a),x(100),y(b),color,3,j==1)
        c.point(x(0),y(a),color)
        c.point(x(p),y(0),color)
        c.text(120,y(a)+24 if j==0 else y(a)-15,f"{a:.2f}",15,color,"start",600)
        c.line(x(p),y(0)+9,x(p),y(0)+64+32*j,color,1,True)
        c.text(x(p),y(0)+84+32*j,f"{p:.2f}%",17,color,"middle",650)
        c.line(120+j*215,127,166+j*215,127,color,3,j==1)
        c.text(179+j*215,132,label,15,color,"start",600)
    c.text(1003,134,"全成功增加 74.36 元",16,TEAL,"end",650)
    c.text(998,557,"单次成功率假设",14,GRAY,"end")
    return c.finish("表 16–20　·　标注值为期望增量严格为正的最低整基点概率。五次源于同一批底货，没有观测成功概率。")


def figures(d):
    return {"01_supply.svg":supply(d),"02_proof.svg":stages(d),"03_cash.svg":exposure(d),"04_risk.svg":risk(d)}
