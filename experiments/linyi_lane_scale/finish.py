"""Merge the clock and procurement evidence, including all remaining start times."""
from .archive import ROOT,Run,read,dump
from .inputs import sources
from .settle import upstream
from .unlimited import LE,tests
from .windows import dependency,UC
from .integral import residual
from .diagnosis import finance

CL="RUN_20261216_094829_clock"
CLOCK_SHA="7b45d81ae4fa73558b23bd5d3d8998ce76281570f972a8355b8338077bcb8789"


def prior(r):
    dependency(r)
    upstream(r,CL,CLOCK_SHA,"clock",["windows.py","intervals.py","supports.py","repeat_clock.md"])


def compute(d,cap,cl,rem,led,res,vis):
    final,detail=residual(d,cap,cl,rem)
    return final,detail,finance(d,led,res,vis)


def main():
    t=ROOT/"tests/test_linyi_lane_scale_integral.py"
    with Run("integer","finish",extra=[t],inspection="post hoc residual proof and slot bridge") as r:
        prior(r)
        tests(r,t.name)
        r.note("Reconcile all residual scans with integer-ticket certificates")
        data=sources(r)
        result,detail,money=compute(data,*(read(r.get(tag,name+".json")) for tag,name in [
            (UC,"capacity"),(CL,"screens"),(CL,"remaining"),(LE,"ledger"),(LE,"reserved"),(LE,"visits")]))
        dump(r.out/"integral.json",result)
        dump(r.out/"finance.json",money)
        dump(r.private/"cuts.json",detail)
        r.note("Additional certificates: "+str(len(detail))+", still not excluded: "+str(result["wholeRemaining"]))


if __name__=="__main__":
    main()
