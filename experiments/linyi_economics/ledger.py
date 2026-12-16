"""Audit cost bridge with an independent set of integer calculations."""
from .archive import Run, read, dump, check
from .ingest import REG, DEPS, dataset, shared
from .bridge import reconcile, witness_keys
from .witness import verify_ledger
from .tariff import analyze


def run():
    with Run("bridge","ledger",DEPS+["bridge.py","witness.py","tariff.py","ledger.py"],registration=REG) as r:
        paths=dataset(r)
        d=shared(paths)
        r.note("Rate-only thresholds, prior anchor intervals and uniform work relief")
        info=analyze(d["profiles"],d["model"],d["CONT_vehicles"],read(paths["anchors"]),
                     d["rate"],read(paths["ceilings"]))
        dump(r.out/"tariff.json",info)
        r.note("Reprice two original partitions at both sets of ticket-level prices")
        args=[read(paths[k]) for k in ("history/EXT","history/LOCAL","history/buses","local_buses")]
        args += [d["model"],d["profiles"],d["rate"]]
        book=reconcile(*args, read(paths["previous/30/summary"])["cases"])
        dump(r.out/"bridge.json",book)
        r.note("Recompute independently from raw model jobs and paired ledgers")
        second=verify_ledger(*args)
        first=witness_keys(book)
        dump(r.out/"witness.json",second)
        check(first==second,"witness mismatch "+str([k for k in first.keys()|second.keys()
                                                    if first.get(k)!=second.get(k)]))
        r.note(str(len(first))+" identities match")


if __name__=="__main__":
    run()
