"""Reconcile both sets of native receipts with inherited warehouse and provider limits."""
from .archive import Run, HERE, read, dump, check, parent, canonical
from .shared import BASE,LAYOUT,DESIGN,lock
from . import witness, inventory, failures, audit, ledger, bound

EXTRA=["accounts.json","checks.md","diagnostics.md","calendar.json","supplement.json"]
DEPS=[*witness.WDEPS,*LAYOUT,*EXTRA,"audit.py","certify.py","ledger.py","inventory.py","failures.py","bound.py"]
DIRECT=read(HERE/"accounts.json")
NATIVE=read(HERE/"calendar.json")["native"]
CERT=read(HERE/"supplement.json")

def correction(r):
    old,new=[read(r.get(DIRECT[k],"summary.json","accounts"))["cases"] for k in ("initial","batch")]
    effects={}
    for label,b in sorted(new.items()):
        a=old[label]
        if label.endswith("_M1"):
            del a["timing"]["readyToHandoff"]
            check(a==b,"unrelated change in self-tender")
        elif label.endswith("_R"):
            prev=read(r.get(DIRECT["initial"],f"orders/{label}.json"))
            now=read(r.get(DIRECT["batch"],f"orders/{label}.json"))
            delta=0
            n=0
            for u,v in zip(prev,now,strict=True):
                if u!=v:
                    check(u["status"]==5 and v["packing"]==0 and dict(u,packing=0)==v,"packing drift")
                    delta+=u["packing"]
                    n+=1
            check(delta==b["account"]["net"]-a["account"]["net"],"unrelated money")
            effects[label]=dict(excluded=n,extraFen=delta,firstNet=a["account"]["net"],revisedNet=b["account"]["net"])
        else:
            check(a==b,"unrelated change")
    return new,effects

def run():
    with Run("certify","certify",DEPS,calendar=NATIVE,supplement=CERT,inputs=DIRECT) as r:
        lock(r)
        ref=DIRECT["input"]
        for name in (*DIRECT.values(),*CERT.values()):
            parent(name,verify=True)
        ctx=audit.context(r,ref)
        main,fix=correction(r)
        summary=dict(corrections=fix,capacity={},cases={},misses={},necessary={},contract={})
        fleet=[x for x in read(r.frozen("统一实验数据集/CONT_vehicles.json"))["templates"] if x["source"]=="CONTRACT"]
        for d in DESIGN["windows"]:
            native=audit.window(r,ctx,ref,NATIVE[str(d)],d)
            rec=read(r.get(CERT[str(d)],"compare.json","witness"))
            other=read(r.get(CERT[str(d)],rec["run"]+"/result.json"))
            certificate=witness.conditions(r,d)
            check(rec["source"]==ref and rec["days"]==d and rec["model"]==canonical(certificate),"proof drift")
            m=ctx["model"]
            for s in [*m["scenarios"],*certificate["scenarios"]]:
                k,arm=s["id"],s["arm"]
                label=f"{d}_{k}"
                base=ctx["base"][f"{d}_{arm}"]
                result=other.get(k,native.get(k))
                original=m["layers"][arm]
                if k=="M1":
                    continue
                if k in other:
                    m["calendars"][k]=result["offers"]
                    case,orders,buses,docs,groups=ledger.ledger(ctx,s,result)
                    check(not docs and case["total"]["price"]==base["account"]["finances"]["purchaseFen"] and
                          case["account"]["oldScope"]==base["account"]["finances"]["netRosterFen"] and
                          all(o["exit"]==x["exit"] and o["cutoff"]==x["slot"] and o["price"]==x["transport"]
                              for o,x in zip(orders,ctx["warehouse"][arm][0],strict=True)),"prior reprice or shifted schedule")
                    summary["cases"][label]=case
                    summary["contract"][label]=rec["match"][k]
                    dump(r.private/f"orders/{label}.json",orders,True)
                    dump(r.private/f"buses/{label}.json",buses,True)
                    dump(r.private/f"groups/{label}.json",groups,True)
                else:
                    case=main[label]
                    orders,buses=[read(r.get(DIRECT["batch"],f"{name}/{label}.json")) for name in ("orders","buses")]
                inv=inventory.inspect(orders,buses,original,base["work"],m["end"])
                summary["capacity"][label]=inv
                if k in other:
                    reported=base["work"]["zones"]["EXTERNAL"]
                    check(inv["outside"]["peak"]==reported["peak"] and
                          inv["outside"]["integrals"]==reported["seconds"] and
                          inv["bookedCuts"]["peak"]==base["work"]["hand"]["peak"] and inv["capacityPass"],"stock proof")
                    r.note(f"{label} prior receipt and stock match; protected balance in fen {case['account']['netProtected']}")
                if k=="A":
                    why,log=failures.explain(m,original,orders,buses,ctx["pools"],result)
                    summary["misses"][label]=why
                    dump(r.private/f"misses/{label}.json",log)
                if k=="C4E":
                    wallet=case["account"]["beforeTransfer"]-1
                    free=case["total"]["net"]-case["account"]["salary"]-case["total"]["transfer"]-case["total"]["packing"]-1
                    narrow,evidence=bound.lower_bounds(orders,fleet,wallet,free)
                    summary["necessary"][label]=narrow
                    dump(r.private/f"bounds/{label}.json",evidence,True)
        dump(r.out/"supplement.json",summary)
if __name__=="__main__":
    run()
