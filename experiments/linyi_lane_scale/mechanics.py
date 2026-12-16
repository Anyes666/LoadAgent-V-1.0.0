"""All money in fen. AX and B* here are screens, not tax or actual company income."""
from typing import NamedTuple
from math import prod
from .archive import check

DAY=86400
DUE=2*DAY
FIX=2260
TARGET=300000
MOVE=1597
OPER=2427
CHARGE=3200000000
MINIMUM=12090


def ceil(a,b):
    check(b>0,"denominator")
    return -(-a//b)


def ticket_price(v,g,rate):
    check(min(v,g,*rate)>0,"nonpositive charge")
    num=max(v,3200*g)*rate[0]
    den=CHARGE*rate[1]
    return (num*2+den)//(den*2)


def bill(total,seconds,count):
    check(min(total,seconds,count)>=0 and (count or total+seconds==0),"invoice")
    return max(total,MINIMUM+2*seconds) if count else 0


def select(a,scope,first=True):
    if not first and scope in ("S1","B1","MATCH1"):
        return False
    if scope in ("S1","S","MATCH1"):
        return a["cohort"]=="STRICT" and (scope!="MATCH1" or a["registered"])
    check(scope in ("B","B1"),"pool")
    return a["cohort"] in ("STRICT","PHYSICAL","IDENTITY","STANDARD")


class Ticket(NamedTuple):
    j:int
    stop:str
    net:int
    g:int
    v:int
    area:int
    sec:int
    paid:int
    material:int
    rawQ:int
    rawPrice:int
    unit:tuple

    @property
    def cash(self):
        return self.material+ceil(FIX+self.sec,18)+self.sec*5//3+2*self.sec

    @property
    def worked(self):
        return self.net-self.cash-2*self.sec-self.paid


class Vehicle(NamedTuple):
    length:int
    width:int
    height:int
    mass:int
    volume:int
    fee:int
    quantity:int
    turn:int

    @property
    def area(self):
        return (self.length-250)*(self.width-50)


def vehicles(data):
    s=data["design"]
    result=[]
    for v in data["CONT_vehicles"]["templates"]:
        if v["source"]=="CONTRACT":
            check(v["quantity"]==s["reservePerModel"] and v["turn_s"]==DUE and
                  v["response_s"]==s["time"]["response"],"fleet")
            result.append(Vehicle(v["mm"][0],v["door_mm"][0],min(v["door_mm"][1],v["mm"][2]),
                         v["payload_g"],v["limit_mm3"],v["cost_fen"],v["quantity"],v["turn_s"]))
    check([v.length for v in result]==s["truckMm"] and [v.fee for v in result]==s["feesFen"],"truck order")
    return result


def ticket(j,p,t,rate):
    u=p["units"]
    check(p["channel"]=="STANDARD" and u and p["actualRestraint"] is None and not p["physicalAuthority"]
          and not p["recipe"]["crossUnitStack"] and not p["recipe"]["crossOrderStack"]
          and p["recipe"]["orientation"]=="XYZ" and
          all(x["mm"][2]<=3*min(x["mm"][:2]) for x in u),"loading evidence")
    v,g,_=p["packed"]
    sec=sum(sum(x["times"].values()) for x in u)
    paid=75*(p["intakeN"]+1)+(0 if p["auto"] else 212)+240+60*(p["pieces"]+len(u))+35*len(u)
    mat=dict(LOOSE=300,BUNDLE=500,SKID=3500,FRAME=3500)[p["kind"]]*len(u)
    unit=tuple((x["mm"][0]+50,x["mm"][1]+50,x["mm"][2]+x["liftMm"]) for x in u)
    net=p["netFreightFen"]
    check(v==sum(prod(x["mm"]) for x in u) and g==sum(x["grossG"] for x in u)
          and g>=p["weightG"]>0 and v>=p["declaredMm3"]>0 and min(sec,net)>0,"nonpositive")
    if t["eligible"]:
        check((g,v,sec,mat,paid,net)==tuple(t[k] for k in ("g","v","load","pack","paid","net")),"cost model")
    return Ticket(j,p["stop"],net,g,v,sum(a*b for a,b,_ in unit),sec,paid,mat,
                  max(3200*p["weightG"],p["declaredMm3"]),
                  ticket_price(p["declaredMm3"],p["weightG"],rate),unit)


def fitting(t,v):
    """Necessary only. No handling permissions implied."""
    return t.g<=v.mass and t.v<=v.volume and t.area<=v.area and t.sec<=DUE-FIX and all(
        x<=v.length-250 and y<=v.width-50 and h<=v.height for x,y,h in t.unit)


def width_use(t,v,k):
    return sum(x*(((k+1)*y-1)//(v.width-50)) for x,y,_ in t.unit)


def check_source(d):
    ps,m,l=d["profiles"],d["model"],d["labels"]
    cfg=d["design"]
    check(len(ps)==len(l)==len(m["templates"])==len(d["fees"])==1399
          and d["rate"]==cfg["rate"] and m["rules"]["deadline"]==DUE and
          m["rules"]["target"]==TARGET and m["rules"]["offset"]==14400 and
          m["rules"]["dock"]+m["rules"]["gate"]+1800==FIX,"input design")
    pt={p for x in d["network"] for p in x["points"]}
    check(len({x["id"] for x in ps})==1399 and pt-{x["stop"] for x in ps}=={"L12-P03"},"template IDs")
    tickets={}
    for j,(p,t,a) in enumerate(zip(ps,m["templates"],l,strict=True)):
        f=d["fees"][p["id"]]
        check(p["lane"]==p["stop"][:3] and p["stop"] in pt and t["stop"]==p["stop"] and a["j"]==j
              and t["eligible"]==select(a,"S") and (p["channel"]=="STANDARD")==select(a,"B")
              and a["authorization"] is a["prohibition"] is None,"profile")
        check(p["freightFen"]==f["合计运费"] and p["netFreightFen"]==t["net"]==f["净运费"]==
              f["合计运费"]-sum(f[k] or 0 for k in ("现返","欠返","送货费","结算外转费")),"income")
        if select(a,"B"):
            tickets[j]=ticket(j,p,t,d["rate"])
    seen=set()
    days=set()
    ext=d["history/EXT"]
    check(len(ext)==cfg["sources"]["flow"] and len(tickets)==640,"stream counts")
    for i,((arrival,idx),x) in enumerate(zip(m["stream"],ext,strict=True)):
        j=idx%len(ps)
        p=ps[j]
        day=arrival//DAY
        key=day,j
        check(x["day"]==day and x["first"]==(idx<len(ps))==(key not in seen) and x["i"]==i
              and x["point"]==p["stop"] and x["base"]==p["id"] and x["lane"]==p["lane"]
              and x["net"]==p["netFreightFen"] and x["gross"]==p["freightFen"]
              and x["limit"]==x["scan"]+DUE and x["arrival"]==arrival<=x["scan"]<=x["ready"]
              and not x["prepared"] and x["receipt"] is x["penalty"] is None
              and not x["safetyCertified"],"stream lineage")
        seen.add(key)
        days.add(day)
    check(days==set(range(30)) and sum(x["day"]==0 for x in ext)==1399
          and all((0,j) in seen for j in range(1399)),"day zero")
    return tickets,vehicles(d)
