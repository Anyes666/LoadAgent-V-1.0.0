"""Run the registered inventory and growth calculations only after the constructed checks."""
import subprocess
import sys
from .archive import Run, ROOT, dump, check
from .inputs import sources
from .mechanics import check_source
from .scale import scenario_audit,billing_examples


def compute(d):
    items,vehicles=check_source(d)
    result,day=scenario_audit(d,items,vehicles)
    result.update(billing_examples(d["rate"],vehicles))
    check(len(day)==1110 and len(result["matrix"])==925,"census dimensions")
    return result,day


def main():
    test=ROOT/"tests/test_linyi_lane_scale_mechanics.py"
    with Run("census","census",extra=[test]) as r:
        r.note("Constructed work, price, timing and geometry bounds")
        with (r.out/"tests.log").open("xb") as f:
            subprocess.run([sys.executable,"-B","-X","utf8","-m","unittest","discover","-s","tests",
                            "-p",test.name,"-v"],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=80)
        r.note("Reconcile template, clock, input fee and vehicle lineage")
        res,day=compute(sources(r))
        dump(r.out/"census.json",res,True)
        dump(r.private/"daily.json",day,True)
        r.note("37 geographies, 5 pools, 5 classes. Counts "+str(res["flows"]))


if __name__=="__main__":
    main()
