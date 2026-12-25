"""Constructed integer witnesses. No business orders, geometry search, or stochastic demand."""
from collections import Counter
from experiments.linyi_public_fifo.inputs import Case, Vehicle, Kind, require
from experiments.linyi_public_fifo.verify import check_layout
from .screen import select, assess, residual
from .independent import audit

CLOCK=dict(step=14400, ready=1800, due=172800, response=1800, gate=45, work=415, each=30)


def strip(lengths,quota):
    kinds={v:Kind(v,1,1,1,0,0) for v in lengths}
    orders={i:{v:1} for i,v in enumerate(lengths,1)}
    return Case(Vehicle(10,1,1,500),quota,kinds,orders,
                {i:(1,1,v) for i,v in enumerate(lengths,1)})


def pack(case,ids):
    offset=0
    boxes=[]
    for i in ids:
        width=next(iter(case.customers[i]))
        boxes.append([i,width,1,offset,0,0,width,1,1])
        offset+=width
    if ids:
        check_layout(case,ids,boxes)
    return boxes


def scenario(h,which):
    """Two traffic streams with the same prefix, truck quota and multiset of cargo."""
    require(0<=h<=5 and which in ("rush","split"),"fixture scope")
    step=CLOCK["step"]
    prefix=[5]+[5]*(2*h)
    scans=[0]+[step+1]*(2*h)
    first_unseen=(1+h)*step+1
    if which=="rush":
        lengths=prefix+[5,5]+[10]*10
        times=scans+[first_unseen]*12
    else:
        lengths=prefix+[5]+[10]*10+[5]
        times=scans+[first_unseen]*11+[first_unseen+step]
    case=strip(lengths,12+h)
    return case,times,lengths


def evaluate_small(case,scans,h,send,exact=True):
    history=[dict(slot=0,sent=[])]
    view=select(case,scans,CLOCK,1,history,h,exact_prefix=exact)
    ids=(1,) if send else ()
    positions=pack(case,ids)
    out=assess(view,ids,positions)
    post,times,_=residual(view,ids,positions)
    audit(post,times,CLOCK,2,out)
    for _,g in out["public_plan"]:
        pack(case,g)
    return view,out


def pair(h):
    a,b=[scenario(h,which) for which in ("rush","split")]
    require(Counter(a[2])==Counter(b[2]) and a[0].count==b[0].count,"aggregate mismatch")
    table={}
    views={}
    for key,(case,scans,lengths) in zip(("rush","split"),(a,b)):
        table[key]={}
        for action in ("SEND","WAIT"):
            now,screen=evaluate_small(case,scans,h,action=="SEND")
            require(len(now.orders)==1+2*h,"incorrect cut")
            if action in views:
                require(views[action]==(now,screen),"decision depends on unseen information")
            views[action]=(now,screen)
            _,complete=evaluate_small(case,scans,h+2,action=="SEND")
            correct=(key=="rush")== (action=="SEND")
            require((complete["state"]=="OPEN")==correct and screen["state"]=="OPEN",
                    "wrong future tradeoff")
            table[key][action]=dict(visible=screen["state"],visible_need=screen["area"],
                full=complete["state"],full_need=complete["area"],lower_missing=complete["lower_missing"],
                proof=complete["public_plan"] if correct else [])
    return dict(h=h,known=1+2*h,orders=len(a[2]),vehicles=a[0].count,length=sum(a[2]),worlds=table)


def missing_prefix():
    # A positive forecast is usable as a hard queue bound only if its prefix is complete.
    short=strip([2,3,6,8],2)
    real=strip([1,2,3,6,8],2)
    _,wrong=evaluate_small(short,[14401]*4,1,False,True)
    _,actual=evaluate_small(real,[14401]*5,1,False,True)
    _,safe=evaluate_small(short,[14401]*4,1,False,False)
    require((wrong["area"],actual["area"],safe["area"])==(3,2,0),"incomplete forecast trap")
    return dict(incomplete_treated_as_exact=wrong["area"],correct_order=actual["area"],
                fallback_to_registered=safe["area"],solution=actual["public_plan"])


def run():
    return dict(pairs=[pair(h) for h in range(6)],missing_prefix=missing_prefix())
