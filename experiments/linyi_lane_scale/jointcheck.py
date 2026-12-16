"""Post-hoc conditional arithmetic, separate from the frozen main tables."""
from .archive import ROOT,Run,check,dump
from .inputs import sources
from .exports import collect
from .unlimited import tests
from .coupled import compute,export

TEST=ROOT/"tests/test_linyi_lane_scale_coupled.py"


def main():
    with Run("joint","jointcheck",extra=[TEST],check="post hoc, no new schedule") as r:
        tests(r,TEST.name)
        r.note("Analytic intersection of rate intervals, exact counter-invoices and line ceilings")
        out=compute(sources(r),collect(r))
        dump(r.out/"coupled.json",out)
        for k,s in export(out).items():
            with (r.private/k).open("xb") as f:
                f.write(s.encode("utf8"))
        check(len(out["lines"])==12 and len(out["conditions"]["targets"])==4,"dimension")
        r.note("Independent cent checks passed")


if __name__=="__main__":
    main()
