"""Aggregate purchasing scopes and seller break-even thresholds. The shipment lists stay sealed."""
import sys
from playwright.sync_api import sync_playwright
from .archive import Run,ROOT,check,dump,read
from .data import D,S
from .figures import Chart,RED,TEAL,NAVY,INK,GRAY,MINT,WHITE,WARM,AMBER,ICE,BLUE,fig,verify,runtime
from .tables import money,csvfile
from .verify_contract import MAPS,TYPES,DAYS,SCORES,TARGET

GEOS=dict(STOP="同点",LINE="同线",NET="全网")
KINDS=dict(CLASS_SIZE="同类同档",CLASS="同类不限档",SIZE="同档不限类",OPEN="不限类档")

def entitle(groups):
    c=Chart(7,"多少采购额度可以通用，才能覆盖原班单",
            "C4-E  ·  30 天  ·  每格上行是缺口班数，下行是按原顺序受影响的票次。所有班车仍按原点、原类、原档装货。",580)
    for j,name in enumerate(TYPES):
        c.text(290+235*j,148,KINDS[name],18,NAVY,650,"middle")
    for i,geo in enumerate(MAPS):
        y=165+i*95
        c.text(48,y+50,GEOS[geo]+"通用",19,INK,650)
        for j,name in enumerate(TYPES):
            v=groups[geo+"_"+name]
            x=180+235*j
            bg,fg=(MINT,TEAL) if v["funded"] else ((WARM,AMBER) if v["denied"]<10 else ("#FBE9E5",RED))
            c.rect(x,y,222,85,bg)
            c.text(x+111,y+37,f"{v['denied']} 班",24,fg,700,"middle")
            c.text(x+111,y+66,f"{v['tickets']} 票",16,fg,450,"middle")
    c.text(41,495,"同时扣减单窗和当日额度。采购权可跨类使用只改变付款额度的归属，不改变承运资质与货物相容性。",17,NAVY,500)
    return fig(c,"绿格表示采购总额核对通过。所有结果都以原预约时刻的实际供应另有保证为前提。没有调班、增车或重排订单。")

def guarantee(terms):
    c=Chart(8,"逐班补到 3,000 元，原车还要先赚多少",
            "C4-E  ·  必要岗位、足额结算。买方补完每班新增费用及毛利缺口后仍严格有余。横轴为每辆原车的双口径保底毛利。",543)
    def pos(v):
        return 194+(v-290000)*0.069
    for q in (290000,292500,295000,297500,300000):
        x=pos(q)
        c.line(x,164,x,404)
        c.text(x,144,f"{q//100:,} 元",15,GRAY,500,"middle")
    c.text(1104,144,"最低保证额 / 元",16,NAVY,650,"end")
    for j,d in enumerate(DAYS):
        data=terms[f"{d}_C4E"]["ledger"]["cases"]["salary_0"]
        y=190+j*60
        v=data["floor"]
        check(290000<=v<=300000,"chart domain")
        x=pos(v)
        c.text(50,y+6,f"{d} 天",19,INK,650)
        c.rect(pos(290000),y-10,x-pos(290000),20,"#F4E4DD")
        c.rect(x,y-10,pos(300000)-x,20,TEAL)
        c.line(x,y-15,x,y+15,NAVY,3)
        c.text(1104,y+7,f"{v/100:,.2f}",20,TEAL,700,"end")
    c.text(36,455,"绿色为买方结余大于零的保证区间。若要求四个观察窗同时满足，最紧条件来自首日。",17,TEAL,600)
    return fig(c,"每个原班次均取相同下限，通过保守检验即可覆盖该下限以上的组合。实际逐班毛利各不相同，最低保证额不能当作观测均值。")

def tables(folder,records):
    purchases=[]
    charges=[]
    for label,c in records.items():
        day,mode=label.split("_")
        for geo in MAPS:
            for kind in TYPES:
                v=c["groups"][geo+"_"+kind]
                purchases.append([day,mode,GEOS[geo],KINDS[kind],v["groups"],v["window"],v["daily"],c["used"],
                      v["denied"],v["tickets"],money(v["net"]),v["dates"],v["stops"],"是" if v["funded"] else "否"])
        for k,v in c["ledger"]["cases"].items():
            staff,loss=k.split("_")
            charges.append([day,mode,"必要岗位" if staff=="salary" else "全岗",loss,money(v["haircut"]),
                        money(v["floor"]),money(v["balance"]),money(v["previous"]),
                        *(money(v["grid"][str(g)]) for g in SCORES),money(v["perDeniedFen"]),money(v["perUnusedFen"])])
    n=csvfile(folder/"11-额度范围.csv","天 路径 地理范围 类档条件 额度组数 全网每窗 全网每日 原班次 缺口班数 涉及票次 涉及净运费元 缺口日数 缺口点数 额度足额",purchases)
    m=csvfile(folder/"12-逐车补足.csv","天 路径 排班 应收折损百分比 折损元 最低原毛利保证额元 临界余额元 保证额减一分余额元 原毛利0余额元 原毛利2700余额元 原毛利2850余额元 原毛利2970余额元 原毛利3000余额元 按原池超额班单独加费上限元 按闲置权单独加费上限元",charges)
    check(n==96 and m==48,"annex cross product")
    return [n,m]

def run(tag):
    with Run("annex","annex "+tag,[*D,"annex.py","figures.py","tables.py","verify_contract.py",
        "contract_scope.md",ROOT/"experiments/linyi_automation/browser_check.py"],scope=tag) as r:
        s=read(r.get(tag,"contract_scope.json","scope"))
        anchors=read(r.get(S["grounds"],"anchors.json","grounds"))
        check(all(all(a[k] is not None for k in ("net","fee","margin")) for a in anchors),"history")
        floor=s["shared"]["C4E"]["guarantee"]["salary_0"]
        single=s["cases"]["30_C4E"]["ledger"]["cases"]["salary_0"]["floor"]
        tests={}
        for g in (single,floor,TARGET):
            passed=[min(a["margin"],a["net"]-a["fee"])>=g for a in anchors]
            tests[str(g)]=dict(all=len(passed),passing=sum(passed),eligible=sum(not a["issues"] for a in anchors),
                jointlyPassing=sum(not a["issues"] and v for a,v in zip(anchors,passed,strict=True)))
        charts={"07-scope":entitle(s["cases"]["30_C4E"]["groups"]),"08-guarantee":guarantee(s["cases"])}
        checks={}
        with sync_playwright() as p:
            b=p.chromium.launch(executable_path=runtime.CHROME,headless=True)
            page=b.new_page(viewport=dict(width=1160,height=675),offline=True)
            for name,svg in charts.items():
                checks[name]=verify(page,svg)
                target=r.out/"figures"/(name+".svg")
                target.parent.mkdir(exist_ok=True)
                target.write_text(svg,encoding="utf-8")
                page.locator("svg").screenshot(path=r.out/"figures"/(name+".png"))
            b.close()
        counts=tables(r.out/"tables",s["cases"])
        dump(r.out/"annex.json",dict(tables=counts,chartLabels=checks,historic=tests,registeredBeforePrimary=False))
        r.note("Historical anchor counts, two charts and tables matched")

if __name__=="__main__":
    run(sys.argv[1])
