"""Sealed interfaces for tables, offline viewer and delivery."""
from .archive import read,HERE,parent,check,digest
from .shared import BASE,lock,DESIGN
S=read(HERE/"lineage.json")
D=[*BASE,"data.py","lineage.json","calendar.json","supplement.json","checks.md","diagnostics.md",
   "source_index.json","accounts.json"]
DAYS=DESIGN["windows"]
KEYS=["M1","R","D","A","M2","M3","C4E","C4I"]
SHORT=dict(M1="独占整车",R="同点参照",D="单班定额",A="双班定额",M2="双班备用",M3="自组后双班",C4E="四小时直采",C4I="自组后四小时")
LABELS=[f"{d}_{k}" for d in DAYS for k in KEYS]

def resources(r):
    lock(r)
    main=read(r.get(S["accounts"],"summary.json","accounts"))
    extra=read(r.get(S["certify"],"supplement.json","certify"))
    risk=read(r.get(S["risk"],"risk.json","risk"))
    spec=read(r.get(S["inputs"],"design.json","inputs"))
    check(read(HERE/"source_index.json")==dict(accounts=S["accounts"],certified=S["certify"]) and
          read(HERE/"accounts.json")["batch"]==S["accounts"] and read(HERE/"calendar.json")["inputs"]==S["inputs"]
          and DESIGN["source"]==S["grounds"],"invalid evidence graph")
    for child,parents in dict(inputs=["grounds"],accounts=["inputs"],certify=["inputs","accounts"],
                              risk=["certify","accounts"]).items():
        m=parent(S[child],child)[2]
        for prior in parents:
            check(m["data_hash"][S[prior]]==r.m["data_hash"][S[prior]],"evidence graph drift")
    cases={**main["cases"],**extra["cases"]}
    check(set(cases)==set(LABELS),"selection drift")
    return cases,extra,risk,spec

def source(label):
    return S["certify" if label.split("_")[1].startswith("C4") else "accounts"]

def rows(r,label):
    return tuple(read(r.get(source(label),f"{k}/{label}.json")) for k in ("orders","buses"))
