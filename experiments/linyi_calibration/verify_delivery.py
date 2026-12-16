"""LY-CAL-1.0 可移动交付复核。仅标准库，无外部网络或编辑操作。"""
from collections import Counter
from csv import DictReader
import hashlib
import json
from pathlib import Path


def need(value,what):
    if not value:
        raise ValueError(what)


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def signature(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def check_files(root,sums):
    base=root.resolve()
    need(sums and all(len(v)==64 for v in sums.values()),"空校验目录或格式有误")
    for key,sha in sums.items():
        f=(base/key).resolve()
        need(f.is_relative_to(base) and not f==base and f.is_file() and
             f.relative_to(base).as_posix()==key,"路径不可用")
        need(signature(f)==sha,"校验未通过 "+key)
    return len(sums)


def rows(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        yield from DictReader(f)


def bill(grams,mm3,num,den):
    """实吨与折算吨取大，按票四舍五入至分。"""
    need(min(grams,mm3,den)>0 and num>=0,"计价输入")
    u=max(grams*16000,mm3*5)
    t=den*16*10**9
    q,r=divmod(u*num,t)
    return q+int(2*r>=t)


def calculate(folder):
    src={x["模板"]:x for x in rows(folder/"01_首日全票.csv")}
    need(len(src)==1399 and sum(int(x["旧940"]) for x in src.values())==940 and
         sum(int(x["净运费分"]) for x in src.values())==28274100,"首日分母或收入")
    need(Counter(x["通道"] for x in src.values())=={"STANDARD":640,"EXPERT":327,"ISO":432},
         "首日分流")
    unit=Counter()
    for r in rows(folder/"02_原底装具.csv"):
        i=r["模板"]
        need(i in src and int(r["首件"])==1+unit[i,"件"] and
             int(r["末件"])-int(r["首件"])+1==int(r["件数"]) and
             int(r["净克"])+int(r["皮重克"])==int(r["总克"]),"装具次序及质量")
        for key,field in (("件","件数"),("克","净克"),("方","登记立方毫米")):
            unit[i,key]+=int(r[field])
        unit[i,"具"]+=1
    for i,x in src.items():
        need(unit[i,"具"]==int(x["装具数"]),"装具数量")
        if unit[i,"具"]:
            need(all(unit[i,k]==int(x[f]) for k,f in (("件","件数"),("克","登记克"),("方","登记立方毫米"))),
                 "原始质量体积不守恒")
    prices=list(rows(folder/"05_价格情景.csv"))
    need(len(prices)==2304,"价格表")
    rate,=[r for r in prices if [r[x] for x in ("情景","来源组","立场","计费依据","水平")]==
          ["30_ID","single","purchase","billable","q50"]]
    n,d=int(rate["单价分子"]),int(rate["单价分母"])
    agg=Counter()
    starts=Counter()
    ends=Counter()
    inflow=Counter()
    release=Counter()
    codes=set()
    anchors=set()
    for j,a in enumerate(rows(folder/"03_30天主账.csv")):
        s=src[a["模板"]]
        need(j==int(a["顺序号"]) and a["事件号"] not in codes and
             all(a[k]==s[k] for k in ("线路","点位","件数","登记克","登记立方毫米","净运费分","合计分")),
             "重复或主数据漂移")
        codes.add(a["事件号"])
        times=[int(a[k]) for k in ("到场秒","卸货开始秒","扫描完成秒","准备完成秒","呼叫秒",
                                   "仓内释放秒","外购班窗秒","模拟发车秒","终点代理秒")]
        arr,start,scan,ready,call,rel,slot,dep,proxy=times
        need(times==sorted(times) and 0<=arr<30*86400 and arr//86400+1==int(a["到货日"]) and
             int(a["期限秒"])==scan+172800 and dep-scan==int(a["扫描到发车秒"]) and
             dep-arr==int(a["到场到发车秒"]) and max(0,dep-scan-172800)==int(a["超时秒"]) and
             int(dep-scan>172800)==int(a["超时标记"]) and
             rel<slot and slot%14400==0 and dep==slot+7200,"时序或超时")
        if arr<86400:
            anchors.add(a["模板"])
        for t,c in ((arr,inflow),(start,starts),(rel,release),(dep,ends)):
            c[t//86400+1]+=1
        fee=bill(int(a["计价克"]),int(a["计价立方毫米"]),n,d)
        other=sum(int(a[k]) for k in ("移交分","包装分","货等分"))
        direct=fee+other+int(a["直接人秒"])
        need(fee==int(a["外购分"]) and int(a["移交分"])==2000 and
             int(a["货等分"])==((call-ready)*200+3599)//3600 and direct==int(a["直接费用分"]) and
             int(a["净运费分"])-direct==int(a["直接贡献分"]),"逐票费用")
        agg.update(tickets=1,late=int(dep>scan+172800),payment=fee,other=other,net=int(a["净运费分"]),
                   direct=direct,prepared=int(a["预备整车"]),unserved=int(dep>=30*86400),
                   pending=int(proxy>=30*86400),hours48=int(proxy-scan>172800),
                   idle=((start-arr)*200+3599)//3600+((dep-rel)*200+3599)//3600)
    need(anchors==set(src) and len(codes)==41334 and inflow[1]==1399,"全流或首日不符")
    sums=list(rows(folder/"04_全部情景.csv"))
    need(len(sums)==12 and all(int(z["票数"])==int(z["外购票"])==int(z["扫描48内"]) and
                                int(z["整车票"])==0 and z["判定"]=="NO_GO" for z in sums),"经营范围")
    a,=[z for z in sums if z["情景"]=="30_ID"]
    roster=int(a["班岗"])*int(a["班次"])*8*3600
    budget=agg["net"]-roster-agg["other"]-1
    left=budget+1-agg["payment"]
    need(roster==int(a["排班分"]) and agg["payment"]==int(rate["采购分"])==int(a["采购分"]) and
         agg["net"]-agg["direct"]==int(a["直接贡献分"]) and left==int(a["排班结余分"])==93589630 and
         agg["late"]==0 and agg["prepared"]==21 and left-agg["idle"]==44836722,"主账核算")
    days=[z for z in rows(folder/"06_逐日库存.csv") if z["情景"]=="30_ID"]
    need(len(days)==30,"逐日记录数")
    u=v=w=0
    for i,z in enumerate(days,1):
        u+=inflow[i]-starts[i]
        v+=starts[i]-release[i]
        w+=release[i]-ends[i]
        need([int(z[k]) for k in ("日","到场","开始卸货","发车","日末等卸","日末仓内","日末场外","日末待发")]==
             [i,inflow[i],starts[i],ends[i],u,v,w,u+v+w],"日末守恒")
    need(agg["unserved"]==305 and agg["pending"]==3588 and agg["hours48"]==23633,"截止或终点代理")
    peak,=[z for z in rows(folder/"07_跨日上界.csv") if z["资格集合"]=="square" and
           z["副本政策"]=="replayed" and z["面积口径"]=="noArea"]
    need(int(peak["上界分"])==283156 and int(peak["未排除线路"])==0,"整车边界表")
    return dict(agg,roster=roster,budget=budget,balance=left,afterWaiting=left-agg["idle"])


def verify(folder):
    n=check_files(folder,read(folder/"sha256.json"))
    r=calculate(folder/"统一实验数据集")
    fixed=read(folder/"经营证据/D2/sides.json")["cases"]["30_ID"]["supply"]["profiles"]["all"]["cost"]["tests"]["departure"]
    gap=fixed["salesFloorFen"]-r["budget"]
    need(gap==fixed["outsideSalesAtBudgetFen"]==446472828,"资金差额")
    return dict(verification="PASS",files=n,unit="fen",buyer=r,minimumGap=gap,
                business="NO_GO",dispatchAuthority=False,optimization=False)


if __name__=="__main__":
    print(json.dumps(verify(Path(__file__).resolve().parent),indent=2))
