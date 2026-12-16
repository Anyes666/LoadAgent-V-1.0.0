"""Aggregate-only, data-driven SVGs. Font and bounding checks use the installed offline browser."""
from xml.etree.ElementTree import fromstring
from playwright.sync_api import sync_playwright
from experiments.linyi_calibration.figures import Chart,NAVY,TEAL,INK,AMBER,WARM,GRAY,LINE,BLUE,ICE,MINT,WHITE
from .archive import Run,HERE,read,dump,check,ROOT
from .data import D,S,resources
from .screen import runtime

RED="#AA462E"
def fig(c,foot):
    return c.end(foot).replace("LY-CAL   /","LY-MODE   /")

def m(f):
    return f"{f/1_000_000:,.2f}"

def process(cases,q):
    a=cases["30_C4E"]
    c=Chart(1,"四小时委托采购的责任与时间顺序","临沂开发流  ·  实线为模型记录，右侧为需要独立核实的条件",628)
    entries=[
        ("01","原始运单","首日 1,399 票，跨日整票重采样",f"30 天 {a['n']:,} 票次","连续需求的代表性"),
        ("02","入仓与移交","入库扫描完成即起算 48 小时","移交完成才可预约","身份、包装和放行"),
        ("03","分班与装车","同点同类，先移交先登记，整票不拆","每 4 小时截单","舱位与装卸能力"),
        ("04","发车与到站","截单后 2 小时离场，另加行车代理",f"要求 {a['used']:,} 班","实际线路与签收"),
        ("05","买方与承运方","按量采购与逐班补差在双方抵销",m(a["account"]["netProtected"])+" 万元条件结余","逐车原有毛利和实收")]
    for x,label in [(42,"作业环节"),(276,"业务规则"),(680,"核对量"),(929,"仍待核实")]:
        c.text(x,145,label,16,GRAY,650)
    for i,(ix,name,rule,num,bound) in enumerate(entries):
        y=164+i*76
        c.rect(34,y,866,59,MINT if i%2==0 else "#F2F6F8")
        c.rect(912,y,214,59,WARM)
        c.text(53,y+36,ix,17,TEAL,650)
        c.text(99,y+36,name,19,INK,650)
        c.text(276,y+36,rule,17,INK)
        c.text(680,y+36,num,17,TEAL,650)
        c.text(929,y+36,bound,16,AMBER,550)
        if i!=4:
            c.line(64,y+59,64,y+76,TEAL,2)
    c.text(38,557,f"固定采购额度同时限制时间窗和单日时，缺 {q['combinedShort']:,} 班。全覆盖依赖跨池采购与既有客户班车。",17,AMBER,650)
    return fig(c,"资料取自 LY-CAL D2 原生仓内事件和本轮 C4-E 班次凭证。跨池只改变购买权的用途，车辆仍同点同类。")

def storage(cases,extra):
    c=Chart(2,"按时发车仍可能超过外部待发区容量","30 天  ·  横条为同时在外等班的票数峰值，右侧列出交接窗口与超限时数",604)
    c.text(35,146,"情景",16,GRAY,600)
    c.text(260,146,"待发峰值 / 票",16,GRAY,600)
    c.text(921,146,"单窗接货 / 票",16,GRAY,600,"end")
    c.text(1119,146,"待发超限 / 小时",16,GRAY,600,"end")
    scale=446/1250
    cap=extra["capacity"]["30_C4E"]["outside"]["limit"][2]
    for j,(key,name) in enumerate([("A","双班定额"),("M2","双班备用"),("M3","自组后双班"),("C4E","四小时直采"),("C4I","自组后四小时")]):
        a=extra["capacity"]["30_"+key]
        y=187+j*63
        peak=a["outside"]["peak"][2]
        color=TEAL if a["capacityPass"] else RED
        c.text(36,y+8,key.replace("C4","C4-"),17,GRAY,600)
        c.text(102,y+8,name,18,NAVY,600)
        c.rect(260,y-12,scale*peak,25,color)
        c.text(270+scale*peak,y+8,f"{peak:,}",17,color,650)
        c.text(921,y+8,f"{a['bookedCuts']['peak'][2]:,}",19,color,600,"end")
        c.text(1119,y+8,f"{a['outside']['overSeconds']/3600:,.2f}",19,color,600,"end")
    x=260+scale*cap
    c.line(x,160,x,465,NAVY,2,"5,4")
    c.text(x,492,f"待发上限 {cap} 票",16,NAVY,600,"middle")
    c.text(921,492,"上限 399 票",16,NAVY,600,"end")
    c.text(35,531,"超限时长取重、方、票任一越限的并集。已发票与未发票均参与统计，逾期未发继续占位。",17,GRAY)
    return fig(c,"首日和各窗口不可累加。C4 复用了原预约时刻，实际供应、资质、货物形状与固定方式有待核实。")

def bridge(z):
    c=Chart(3,"从账面余量到买方条件结余","C4-E  ·  30 天  ·  单位为万元。对同一批货逐项扣费，条宽表示扣费后的剩余金额。",612)
    t,a=z["total"],z["account"]
    steps=[("已发票净运费",t["net"]),("按量采购",-t["price"]),("必要岗位工资",-a["salary"]),
          ("移交与包装",-t["transfer"]-t["packing"]),("备好至移交等待",-t["readyWait"]),
          ("等卸及移交后待发",-t["preWait"]-t["postWait"]),("逐班保底补差",-z["pay"]["topup"])]
    c.text(40,146,"项目",16,GRAY,600)
    c.text(375,146,"本步变化",16,GRAY,600,"end")
    c.text(1115,146,"剩余金额",16,GRAY,600,"end")
    total=0
    for i,(name,v) in enumerate(steps):
        total+=v
        y=181+i*47
        c.text(40,y+5,name,18,NAVY,600 if i in (0,6) else 400)
        c.text(375,y+5,("− " if v<0 else "+ ")+m(abs(v)),18,GRAY,500,"end")
        c.rect(410,y-14,559,21,"#F0F4F5")
        c.rect(410,y-14,559*total/t["net"],21,TEAL if i in (0,6) else BLUE)
        c.text(1115,y+5,m(total),18,TEAL if i==6 else NAVY,700 if i==6 else 500,"end")
    check(total==a["netProtected"],"waterfall")
    c.rect(36,491,1089,45,MINT)
    c.text(52,520,"扣完补差余 "+m(total)+" 万元，全部岗位排班余 "+m(total+a["salary"]-a["fullRoster"])+" 万元。实际回款、罚金及未用权利收费尚未核实。",17,TEAL,650)
    return fig(c,"买方支付与承运方收入为同一笔款，合并时抵销。保底仅弥补新增成本，原客户贡献不计入本企业收入。")

def tariffs(risk):
    z=risk["terms"]["30_C4E"]["prices"]
    c=Chart(4,"价格条件改变时，结余可能转负","以首日原始登记和同一条跨日开发流为基础，保持发车不变。单位为万元。",630)
    ref=785
    scale=360/max(abs(v["protected"])/1e6 for v in z.values())
    for x,text in ((37,"价格情景"),(276,"元 / 计费吨"),(583,"逐班补差后结余"),(1020,"全部岗位")):
        c.text(x,147,text,16,GRAY,600)
    for i,(name,k) in enumerate([("单任务低四分位","single.q25"),("单任务中位","single.q50"),("旧表中位","legacy.q50"),
             ("单任务高四分位","single.q75"),("专项及隔离加价 25%","special25"),("近期全样本中位","all.q50"),("单任务含目标压力价","single.carrier.q50")]):
        v=z[k]
        y=186+i*50
        before=v["protected"]
        delta=before*scale/1e6
        color=TEAL if before>0 else RED
        if i==1:
            c.rect(32,y-22,1093,40,MINT)
        c.text(37,y+5,name,17,NAVY,600 if i==1 else 400)
        c.text(357,y+5,"分渠道" if k=="special25" else f"{v['rate'][0]/v['rate'][1]/100:.2f}",17,GRAY,500,"end")
        c.rect(min(ref,ref+delta),y-12,abs(delta),20,color)
        c.text(976,y+5,m(before),17,color,600,"end")
        c.text(1110,y+5,m(v["fullStaff"]),17,TEAL if v["fullStaff"]>0 else RED,600,"end")
    c.line(ref,163,ref,507,INK,1.3)
    c.text(ref,530,"0",15,GRAY,600,"middle")
    c.text(36,556,"单任务 14 批来自同一天。所有价格均为登记车费折算，未得到余舱合同报价。",17,GRAY)
    return fig(c,"固定订单、窗口和作业量。批次价除以计费吨作代理，逐票重方取大后按分舍入。加价行只改变专项及隔离票。")

def quota(terms,detail):
    r=terms["30_C4E"]
    days=detail["obligations"]
    c=Chart(5,"总量有余，具体交接点仍然可能缺班","C4-E  ·  按截单日统计。30 天收货形成 31 个有预约的自然日，橙色为有单窗分池缺口的日期。",613)
    top,base=143,380
    dy=(base-top)/800
    for v in (0,250,500,746):
        y=base-v*dy
        c.line(93,y,1116,y,GRAY if v==746 else LINE,1.2,"5,4" if v==746 else "none")
        c.text(84,y+6,str(v),15,GRAY,500,"end")
    c.text(1108,143,"日总额 746 班",16,GRAY,500,"end")
    for i,z in enumerate(days):
        x=104+32.7*i
        y=base-z["buses"]*dy
        c.rect(x,y,21,base-y,AMBER if z["over"] else TEAL)
        if i%5==0:
            c.text(x+10,405,"D%02d"%(1+z["day"]),15,GRAY,500,"middle")
        if z["buses"]==max(t["buses"] for t in days):
            c.text(x+10,y-9,str(z["buses"]),16,INK,700,"middle")
    for i,(title,n) in enumerate([("仅限每池单窗",r["slotShort"]),("仅限每池单日",r["dailyShort"]),
                              ("两项一起限制",r["combinedShort"]),("受影响票数",r["affectedTickets"])]):
        x=36+i*275
        c.rect(x,435,262,102,ICE if i<2 else WARM)
        c.text(x+15,466,title,17,GRAY,600)
        c.text(x+15,513,f"{n:,} "+("票" if i==3 else "班"),28,NAVY if i<2 else AMBER,700)
    return fig(c,"单窗未获得的班次不扣减日额度。联合缺口按原班次顺序计算，不将两种缺口相加，不改变发车清单。")

def limits(z):
    c=Chart(6,"仅靠本批货另开整车，能否收支平衡","先取消固定班表、候发成本、装卸时长与几何约束。越过虚线即使在宽松条件下也缺钱。",565)
    scale=688/2000
    wallet=z["freeWaitBudget"]/1e6
    c.text(36,150,"分组条件",17,GRAY,650)
    c.text(243,150,"费用下界 / 万元",17,GRAY,650)
    c.rect(726,135,19,12,TEAL);c.text(754,148,"仅车费",16,GRAY)
    c.rect(841,135,19,12,BLUE);c.text(870,148,"另含逐车 3,000 元目标",16,GRAY)
    for i,(k,label) in enumerate([("stop_service","同点同类"),("stop","只要求同点"),("lane","只要求同线"),("all","放宽至全域")]):
        a=z["groups"][k]
        y=188+i*68
        c.text(36,y+19,label,18,NAVY,650)
        c.text(150,y+19,f"≥{a['trips']:,} 班",15,GRAY)
        for j,v in enumerate((a["fee"],a["withGoal"])):
            w=v*scale/1e6
            c.rect(243,y-7+22*j,w,17,TEAL if j==0 else BLUE)
            c.text(max(251+w,256+wallet*scale) if j==1 else 251+w,y+7+22*j,m(v),16,INK,550)
    x=243+wallet*scale
    c.line(x,167,x,435,RED,2,"5,3")
    c.text(x,472,f"买方乐观预算 {wallet:.2f} 万元",18,RED,700,"middle")
    return fig(c,"按 5 个模拟合同车型和固定移交时间推算。下界不超过预算仅表示尚不能排除，不证明有可装、可行的排班方案。")

def verify(page,svg):
    fromstring(svg)
    page.set_content('<html><body style="margin:0">'+svg+'</body></html>')
    result=page.evaluate("""()=>{
      const box=document.querySelector('svg').getBoundingClientRect();
      const tags=[...document.querySelectorAll('text')].map(n=>({r:n.getBoundingClientRect(),name:n.textContent}));
      let bad=[];
      tags.forEach(({r:a,name},i)=>{
        if(a.left<0||a.right>box.right||a.top<0||a.bottom>box.bottom)bad.push([name,'overflow']);
        for(let j=0;j<i;j++){const b=tags[j].r;if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 &&
          Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)bad.push([name,tags[j].name]);}
      });
      return [tags.length,bad];
    }""")
    check(not result[1],"label collision "+str(result[1]))
    return result[0]

def run():
    with Run("charts","figures",[*D,"diagnosis.json","figures.py",ROOT/"experiments/linyi_automation/browser_check.py"],
             unit="10k RMB",development=True) as r:
        cases,extra,risk,design=resources(r)
        refs=read(HERE/"diagnosis.json")
        q=read(r.get(refs["rights"],"rights.json","rights"))
        detail=read(r.get(refs["exposure"],"contracts/30_C4E.json","exposure"))
        figures={"01-flow":process(cases,q["30_C4E"]),"02-capacity":storage(cases,extra),
            "03-ledger":bridge(cases["30_C4E"]),"04-prices":tariffs(risk),"05-rights":quota(q,detail),
            "06-bound":limits(extra["necessary"]["30_C4E"])}
        stats={}
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=browser.new_page(viewport={"width":1160,"height":672},device_scale_factor=1,offline=True)
            for name,svg in figures.items():
                r.note(name)
                stats[name]=verify(page,svg)
                target=r.out/"figures"/(name+".svg")
                target.parent.mkdir(exist_ok=True)
                target.write_text(svg,encoding="utf-8")
                page.locator("svg").screenshot(path=r.out/"figures"/(name+".png"))
            browser.close()
        dump(r.out/"charts.json",stats)
if __name__=="__main__":
    run()
