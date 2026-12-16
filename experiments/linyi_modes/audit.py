"""Tie warehouse and AnyLogic events to orders and re-establish all ledgers."""
from .archive import Run, HERE, read, dump, check, parent, canonical
from .shared import BASE, LAYOUT, DESIGN, MODES, lock, warehouse
from .ledger import ledger

def context(r,ref):
    def data(name):
        return read(r.frozen("统一实验数据集/"+name+".json"))
    rates=read(r.frozen("经营证据/来源/rates.json"))["rates"]
    eco=data("CONT_economics")
    check(eco["gross_target_fen"]==DESIGN["targetFen"] and
          eco["labor_fen_per_person_hour"]==3600 and eco["vehicle_check_person_s"]==90 and
          eco["vehicle_wait_fen_per_truck_hour"]==DESIGN["vehicleWaitFenPerHour"] and
          eco["freight_wait_fen_per_ticket_hour"]==DESIGN["storageFenPerHour"],"expense settings drift")
    return dict(profiles={p["id"]:p for p in data("profiles")},orders=data("orders"),eco=eco,
        rates=rates,rate=rates["single"]["purchase"]["billable"]["q50"],road=data("road_posthoc"),
        vehicle=next(x for x in data("CONT_vehicles")["templates"] if x["code"]=="CONTRACT_13000"),
        base=read(r.frozen("经营证据/D2/summary.json"))["cases"],pools=read(r.get(ref,"pools.json","inputs")))

def window(r,ctx,ref,name,d):
    m=read(r.get(ref,f"model{d}.json","inputs"))
    receipt=read(r.get(name,"compare.json","native"))
    check(receipt["source"]==ref and receipt["days"]==d and receipt["model"]==canonical(m),"source identity")
    file=receipt["run"]
    results=read(r.get(name,file+"/result.json"))
    ctx.update(model=m,days=d,warehouse={a:warehouse(r,d,a) for a in ("EXT","ID")},
             expiry={a:max(q[1] for q in m["layers"][a]) for a in ("EXT","ID")})
    check(list(results)==MODES,"case identity")
    return results

def run():
    plan=read(HERE/"calendar.json")
    ref=plan["inputs"]
    native=plan["native"]
    with Run("accounts","audit",[*BASE,*LAYOUT,"calendar.json","audit.py","ledger.py","mirror.py","checks.md"],**plan) as r:
        lock(r)
        for name in [ref,*native.values()]:
            parent(name,verify=True)
        a,b=[read(r.get(native[k],"compare.json","native")) for k in ("1","repeat")]
        check(a["engine"]==b["engine"] and a["match"]==b["match"] and a["source"]==b["source"]==ref
              and a["model"]==b["model"] and a["run"]!=b["run"],"not an exact independent repeat")
        ctx=context(r,ref)
        summary=dict(cases={},repeat=a["engine"],version=DESIGN["version"],rate=ctx["rate"])
        for d in DESIGN["windows"]:
            results=window(r,ctx,ref,native[str(d)],d)
            for s in ctx["model"]["scenarios"]:
                key=s["id"]
                label=f"{d}_{key}"
                case,tickets,buses,docs,groups=ledger(ctx,s,results[key])
                check(case["gates"]["jointBusiness"]=="NO_GO" and not case["gates"]["optimization"],"boundary")
                summary["cases"][label]=case
                dump(r.private/f"orders/{label}.json",tickets,True)
                dump(r.private/f"buses/{label}.json",buses,True)
                dump(r.private/f"groups/{label}.json",groups,True)
                if docs:
                    dump(r.private/f"geometry/{label}.json",docs,True)
                if key in ("A","M2","M3"):
                    r.note(f"{label}: {case['sent']}/{case['n']} orders; {case['used']} used; balance with wait in fen {case['account']['net']}")
            check(summary["cases"][f"{d}_M2"]["offered"]==summary["cases"][f"{d}_M3"]["offered"],"different supply")
        dump(r.out/"summary.json",summary)
if __name__=="__main__":
    run()
