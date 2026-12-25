"""Check the original public ticket balances without changing their interpretation or values."""
from collections import Counter
from math import prod
from decimal import Decimal
from zipfile import ZipFile
from hashlib import sha256

from experiments.linyi_transfer.run import SELECTION, SEAL
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from .reconcile import table


def diff_rows():
    require(digest(SELECTION)==SEAL,"incorrect frozen catalog")
    source=read(SELECTION)
    cfg=read(SELECTION.parent/"design.json")
    discrepancies, checks = [],Counter()
    with ZipFile(ROOT/cfg["archive"]) as z:
        for row in source["files"]:
            if row["status"] == "RESERVED":
                continue
            raw=z.read(row["name"])
            require(sha256(raw).hexdigest()==row["sha256"],"wrong cargo file")
            def data(section):
                return [r.split() for r in section.strip().splitlines()[1:] if r.strip()]
            _,s=raw.decode("utf-8-sig").replace("\r","").split("CUSTOMERS")
            a,b=s.split("ITEMS")
            c,d=b.split("DEMANDS PER CUSTOMER")
            totals={r[0]:(int(r[3]),Decimal(r[7]),int(r[8])) for r in data(a) if int(r[0])}
            kind={r[0]:(Decimal(r[4]),prod(int(v) for v in r[1:4])) for r in data(c)}
            seen = set()
            for i,*detail in data(d):
                pairs=list(zip(detail[::2],map(int,detail[1::2]),strict=True))
                actual=(sum(n for k,n in pairs),sum(kind[k][0]*n for k,n in pairs),
                        sum(kind[k][1]*n for k,n in pairs))
                require(i not in seen, "duplicate ticket")
                seen.add(i)
                checks[row["status"]]+=1
                expected=totals[i]
                if expected!=actual:
                    require(row["status"]=="INVALID","undeclared conflict")
                    discrepancies.append({"组号":row["number"], "公开票序":i,
                        "明细箱数":actual[0],"原表箱数":expected[0],
                        "明细重量":str(actual[1]),"原表重量":str(expected[1]),
                        "明细体积":actual[2],"原表体积":expected[2],
                        "箱型明细":" ".join(f"{k}×{n}" for k,n in pairs)})
            require(set(totals)==seen and len(seen)==60, "coverage of declared clients")
    return discrepancies,dict(checks)


def export(out):
    rows,checks=diff_rows()
    table(out/"公开输入冲突.csv",rows)
    print("issues",len(rows),"counted",checks)
    for field in ("明细箱数","原表箱数","明细重量","原表重量","明细体积","原表体积"):
        print(field,"sum for conflicting tickets only",sum(Decimal(row[field]) for row in rows))
