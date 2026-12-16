"""Reconcile before exposing aggregates to the viewer."""
from .archive import Run, dump, read, digest, check
from .receipts import BASE, book
from .exports import tables, encoded, compact

AUDIT="RUN_20261216_013414_audit"
AUDIT_SHA="2ff8546fa8f7e00242c5977f87e72fa18223e6b3a487a3776001218d967d6cb6"
FILES=BASE+["exports.py","tables.py"]


def run():
    with Run("tables","tables",FILES) as r:
        r.seal(AUDIT,AUDIT_SHA)
        proof=read(r.get(AUDIT,"audit.json","audit"))
        check(proof["technical"]=="PASS" and proof["business"]=="NO_GO","audit")
        x=book(r)
        result=compact(x)
        root=r.private/"tables"
        root.mkdir()
        records={}
        for name,rows in tables(x).items():
            dst=root/name
            raw=encoded(rows)
            with dst.open("xb") as f:
                f.write(raw)
            records[name]=dict(sha256=digest(dst),rows=len(rows)-1)
        for k in ("01_货源证据.csv","05_两套全流账.csv","06_会计口径.csv","09_运价分界.csv",
                  "11_逐组改发.csv","13_毛利定义.csv","14_单点复查.csv"):
            result.setdefault("exports",{})[k]=(root/k).read_text(encoding="utf-8-sig")
        target=r.private/"feed.json"
        dump(target,result,True)
        check(len(records)==15 and records["11_逐组改发.csv"]["rows"]==proof["trials"], "table scope")
        dump(r.out/"tablebook.json",dict(files=records,rows=sum(z["rows"] for z in records.values()),
             feedHash=digest(target),version=result["version"],audit=proof))
        r.note("15 CSV tables and a locally verified offline data view")


if __name__=="__main__":
    run()
