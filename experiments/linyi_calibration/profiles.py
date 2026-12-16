"""Hold physical and commercial assumptions separate from scheduling."""
import sys
from . import pack, frontier
from .archive import Run, check, dump, read
from .evidence import DATA

def run(evidence):
    with Run("profiles",f"profiles {evidence}",["profiles.py","pack.py","frontier.py","evidence.py"],
             inputs=DATA,risk=evidence) as r:
        p,v,_=r.anchor(DATA,["templates.json","vehicles.json"])
        _,k,_=r.source(evidence,"evidence",["review.json"])
        risk=read(k/"review.json")
        source=read(v/"templates.json")
        fleet=read(p/"vehicles.json")["templates"]
        truck,=[a for a in fleet if a["code"]=="CONTRACT_17500"]
        r.note("Verify ticket, piece, footprint, support, tare and vehicle checks")
        results={}
        for value in (0,60000,120000):
            bills=[pack.construct(b,risk[b["id"]],truck,value) for b in source]
            for b in bills:
                pack.verify(b)
            check(sum(x["pieces"] for x in bills)==21450 and sum(x["hard"] for x in bills)==432,
                  "universe mismatch")
            results[str(value)]=pack.compare(source,bills)
        dump(r.private/"proposals.json",bills,True)
        dump(r.out/"pack.json",results)
        r.note("Optimistic arithmetic screens for full-vehicle purchasing")
        report={}
        for key,subset in [("old",[x for x in source if x["send"]]),
                           ("potential",[x for x in bills if x["units"]]),
                           ("solo",[x for x in bills if x["solo"]]),
                           ("bulk",[x for x in bills if x["bulk"]])]:
            report[key]=frontier.bound(subset,fleet)
        dump(r.out/"bounds.json",report)
        r.note("Proposed units not approved for physical operations")

if __name__=="__main__":
    run(sys.argv[1])
