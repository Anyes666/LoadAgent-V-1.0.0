"""Independent standard-library cash verification, all native and timing fingerprints."""
import hashlib,json
from .archive import Run, check, read, dump, HERE, digest
from .web import DEPS, proof, cohorts
from .cohort import AUDITS, SEALED, ARMS
from .verify_cash import verify_case


def run():
    with Run("controls","controls",[*DEPS,"controls.py","verify_cash.py"]) as r:
        proof(r)
        rate=read(r.sealed("evidence/summary.json"))["rate"]
        checks={}
        n=carriers=trucks=flows=0
        for d,ss in cohorts(r).items():
            tag=AUDITS[d]
            r.note(f"Independent invoice re-sum, {d} d")
            for k in ARMS:
                z=verify_case(ss[k],*[read(r.get(tag,f"{path}/{k}.json")) for path in ("tickets","carrier","own")],rate,d)
                check(z["ok"] and z["cashResidual"]==0,"ledger")
                n+=z["n"]
                carriers+=z["used"]
                trucks+=z["trips"]
                flows+=ss[k]["operationCount"]
                checks[f"{d}_{k}"]=z
        def native(id):
            m=read(r.get(id,"engine.json"))
            q=r.get(id,m["run"]+"/result.json")
            # Canonicalize only dictionary keys. Preserve array order and number spelling.
            def encoded(x):
                return json.dumps(x,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()
            return dict(raw=digest(q),logical=hashlib.sha256(encoded(read(q))).hexdigest(),
                        clock=digest(r.get(id,m["run"]+"/clock.json")),input=m["evidence"]["input_sha256"])
        a,b=map(native,(SEALED["native"][0],SEALED["firstRepeat"]))
        check(all(a[k]==b[k] for k in ("logical","clock","input")),"repetition")
        dump(r.out/"controls.json",dict(cases=checks,orderChecks=n,carrierChecks=carriers,
               truckChecks=trucks,totalJobs=flows,first=a,second=b,residual=0,independentData=False))


if __name__=="__main__":
    run()
