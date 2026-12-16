"""Desk audit after the first package. Do not change bus assignments or revenue."""
import sys
from .archive import Run,read,dump,HERE,ROOT,parent,check
from .verify_contract import audit,DAYS
from .data import S

def run(first):
    with Run("scope","scope "+first,["scope.py","contract_scope.md","verify_contract.py",
        ROOT/"tests/test_linyi_modes_contract.py"],study="frozen service manifests",package=first,holdout=False) as r:
        package=read(r.get(first,"package.json","package"))
        check(package["checked"]["technical"]=="PASS" and package["checked"]["business"]=="NO_GO","old verdict")
        file=r.get(first,"交付/sha256.json")
        source=read(file)
        check(r.m["data_hash"][first+"/交付/sha256.json"]==package["index"],"old package")
        for k in ["evidence/supplement.json","evidence/risk.json","evidence/rights.json","data/pools.json",
            *(f"data/buses/{d}_{m}.json" for m in ("C4E","C4I") for d in DAYS)]:
            r.get(first,"交付/"+k)
            check(r.m["data_hash"][first+"/交付/"+k]==source[k],"first delivery drift")
        result=audit(file.parent)
        dump(r.out/"contract_scope.json",result)
        r.note("Checked 8 frozen manifests, 96 scope counts and 48 margin bounds")
if __name__=="__main__":
    run(sys.argv[1])
