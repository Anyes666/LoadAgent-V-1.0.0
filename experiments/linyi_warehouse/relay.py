"""Use all original unit keys in order. Keep rejections and verify partial mass support too."""
import argparse
from collections import Counter
from . import chain, precision
from .batch import Trial, HERE, ROOT, dump, read, check
from experiments.linyi_cargo_evidence import combine
from experiments.linyi_cargo_fit.physics import quantity


def margins(ticket, unit):
    n, mass = ticket["pieces"], ticket["weight_g"]
    pieces = [quantity(mass,n,i,i+1) for i in range(unit["first"]-1,unit["last"])]
    series = [chain.support_margins(unit["article_mm"],pieces[:j+1],unit["gross_g"]-unit["net_g"])
              for j in range(len(pieces))]
    check(len(series)==unit["pieces"] and series[-1]["net_g"]==unit["net_g"],"mass allocation")
    return dict(full=series[-1], min_partial_seat_mm=min(v["margins_mm"]["nest"] for v in series),
                steps=len(series),piece_masses_g=pieces)


def run(t, gauges):
    rows, units = t.base_data()
    selected, grouped, keys, labels = combine.select(rows,units)
    _, private, m = t.upstream(gauges,["corrected/unit_probe.json","comparison.json"])
    proofs = read(private/"corrected/unit_probe.json")
    check(proofs["passed"]==len(keys)==37 and [combine.key(x) for x in proofs["cases"]]==keys,"unverified unit")
    for f in ("precision.py","PrecisionTrace.java.txt"):
        p="experiments/linyi_warehouse/"+f
        check(t.m["source_hashes"][p]==m["source_hashes"][p],"inconsistent coordinate source")
    t.m["stage"]="native single-unit relay"
    result = chain.probe(t.private/"relay",keys)
    checks = {}
    series = []
    idx = {v:i for i,v in enumerate(keys)}
    verified = 0
    for key, entry in zip(keys,result["cases"],strict=True):
        check(key==combine.key(entry),"relay order")
        for name, status in entry["checks"].items():
            checks.setdefault(name,Counter())[status["status"]]+=1
    for key, ticket in selected.items():
        for u in grouped[key]:
            record = margins(ticket,u)
            entry = result["cases"][idx[combine.key(u)]]
            status = entry["status"]=="PASS" and record["full"]["status"]=="PASS" and record["min_partial_seat_mm"]>0
            verified += status
            series.append(dict(ticket=key,unit=u["unit"],gauge=idx[combine.key(u)]+1,modelPass=status,**record))
    dump(t.private/"support.json",series)
    total=sum(len(v) for v in grouped.values())
    check(total==len(series)==133 and sum(s["steps"] for s in series)==253,"unit coverage")
    summary=dict(gauges=len(keys),passed=result["passed"],checks=checks,by_bay=Counter(c["bay"] for c in result["cases"]),
        ticket_units=total,mapped_model_pass=verified,pieces=sum(s["steps"] for s in series),
        passing_all_units=sum(all(v["modelPass"] for v in series if v["ticket"]==k) for k in selected),
        min_final_margin_mm=min(s["full"]["min_margin_mm"] for s in series),
        min_partial_seat_mm=min(s["min_partial_seat_mm"] for s in series),
        evidence="6.8 m reference single truck, one unit, one stop. Static mass mapping added separately.",
        release=False, limitations=result["limits"])
    dump(t.out/"summary.json",summary)
    print(result["passed"],verified,summary["passing_all_units"],flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("gauges")
    args=cli.parse_args()
    with Trial("relay","relay "+args.gauges,{"parent":args.gauges,"count":37,"fleet":"teaching single truck",
               "carton_g":10000,"tare_g":27000,"weights_rechecked":True},[HERE/"relay.py",HERE/"precision.py",
               precision.TRACE,HERE/"chain.py",chain.DRIVER,ROOT/"tests/test_linyi_warehouse_chain.py"]) as task:
        run(task,args.gauges)
