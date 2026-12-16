"""Reprice identical service only. Includes weekly prefixes, appointment shortages, and shift sensitivity."""
from collections import defaultdict,Counter
from .archive import Run,HERE,check,read,dump,parent
from .shared import BASE,GOAL,lock
from . import tariff

SOURCES=read(HERE/"source_index.json")
DEPS=[*BASE,"source_index.json","diagnostics.md","checks.md","risk.py","tariff.py","quotes.py"]

def compare(x,z,cases,cases_cost):
    a,b=cases[x],cases[z]
    delta={k:a["account"][k]-b["account"][k] for k in
        ("net","netProtected","beforeTransfer","salary","fixed","fullStaffNet")}
    delta.update({k:a["total"][k]-b["total"][k] for k in
        ("transfer","packing","netInput","readyWait","preWait","postWait","price")})
    delta.update(calls=a["used"]-b["used"],sales=a["total"]["net"]-b["total"]["net"],
                 protection=a["pay"]["topup"]-b["pay"]["topup"],label=x+" minus "+z,
                 fullStaffProtected=cases_cost[x]["terms"]["fullStaff"]-cases_cost[z]["terms"]["fullStaff"])
    check(delta["sales"]-delta["fixed"]-delta["price"]-delta["protection"]==delta["netProtected"],"contrast drift")
    return delta

def evidence(anchors):
    valid=[a for a in anchors if not a["issues"]]
    both=[a for a in anchors if min(a["margin"],a["net"]-a["fee"])>=GOAL]
    return dict(n=len(anchors),nominal=len(valid),both=len(both),intersection=sum(not a["issues"] for a in both),
        margin=sum(a["margin"]>=GOAL for a in anchors),billDifference=sum(a["net"]-a["fee"]>=GOAL for a in anchors),
        priceQuote=None,confirmedContract=None)

def run():
    with Run("risk","risk",DEPS,**SOURCES) as r:
        lock(r)
        for name in SOURCES.values():
            parent(name,verify=True)
        ac,cf=SOURCES["accounts"],SOURCES["certified"]
        regular=read(r.get(ac,"summary.json","accounts"))
        updated=read(r.get(cf,"supplement.json","certify"))
        rates=read(r.frozen("经营证据/来源/rates.json"))
        revenue=read(r.frozen("经营证据/来源/revenue.json"))
        anchors=read(r.get(read(HERE/"design.json")["source"],"anchors.json","grounds"))
        cases={**regular["cases"],**updated["cases"]}
        report=dict(terms={},benchmarks={},quotes={},historical=evidence(anchors),
                    settlement={k:dict(n=v["n"],net=v["amounts"]["净运费"]["sum_fen"]) for k,v in revenue["by_settlement_status"].items()})
        for label,c in cases.items():
            if c["id"]=="M1":
                continue
            supplementary=label in updated["cases"]
            source=cf if supplementary else ac
            orders,buses=[read(r.get(source,f"{asset}/{label}.json")) for asset in ("orders","buses")]
            unused=updated["contract"][label]["uncalledDays"] if supplementary else c["empty"]
            report["terms"][label]=tariff.stresses(c,orders,buses,rates["rates"],unused)
            if c["id"]=="C4E" or label in ("30_R","30_M2","30_C4I","30_M3"):
                slim,full=tariff.corridor(c,orders,buses)
                report["quotes"][label]=slim
                dump(r.private/f"price/{label}.json",full,True)
                r.note(f"Checked bilateral prices for {label}")
        for d in (1,7,14,30):
            for x,z in (("M2","M3"),("M2","A"),("C4E","M2"),("C4E","C4I")):
                report["benchmarks"][f"{d}_{x}_{z}"]=compare(f"{d}_{x}",f"{d}_{z}",cases,report["terms"])
        dump(r.out/"risk.json",report)
if __name__=="__main__":
    run()
