"""Reprice the sealed service, including floors on the unwithdrawn tickets."""
from .cohorts import Run,PACK,dump,origin,fleet,stream
from .cash import stream_check,reset,restate,OPTIONS
from .physical import need


def calculate(ps,model,ext,local,buses,rate,lots,prior,records,trucks):
    groups=stream_check(ps,model,records,ext,local,buses,rate)
    need(len(groups)==len(lots)==640,"groups")
    settings={}
    cash={}
    for variant in OPTIONS:
        s,prices,changed,bills=reset(ps,records,model,local,buses,prior,rate,variant)
        accounts=[]
        for n,(ids,raw) in enumerate(zip(groups,lots,strict=True),1):
            need(raw["group"]==n,"group sequence")
            acc,_=restate(ids,raw,ps,records,model,local,buses,prices,variant)
            accounts.append(acc)
        ready=[(i+1,a) for i,a in enumerate(accounts) if a["state"]=="OK"]
        def best(fn):
            score,idx=max((fn(row),-i) for i,row in ready)
            return dict(group=-idx,fen=score)
        fee=min(t["cost_fen"] for t in trucks)
        top=max(z["net"] for z in accounts)
        s.update(minFee=fee,ready=len(ready),allMaxNet=top,
                 allMaxLot=next(i+1 for i,z in enumerate(accounts) if z["net"]==top),
                 netCap=best(lambda a:a["net"]),zeroAddedCap=best(lambda a:a["refunded"]+a["avoid"]),
                 cashCap=best(lambda a:a["refunded"]+a["avoid"]-a["additional"]))
        settings[variant]=s
        cash[variant]=dict(changed=changed,bills=bills,accounts=accounts)
    return settings,cash


def run():
    with Run("accounts","accounts",PACK+["accounts.py"],variants=OPTIONS) as r:
        data,records=origin(r)
        r.note("Reconstructing all frozen linehaul bills and retained prep jobs")
        public,private=calculate(*stream(data),records,fleet(data))
        dump(r.out/"books.json",public)
        dump(r.private/"paired.json",private,True)
        r.note("Audited the original lot clock, full refund, single-carton alternatives and fixed salary")


if __name__=="__main__":
    run()
