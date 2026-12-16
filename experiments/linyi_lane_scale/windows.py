"""Check service clocks and supplier lock points on the same fixed order stream."""
from .archive import Run,ROOT,read,dump
from .inputs import sources
from .settle import upstream
from .unlimited import prior,tests
from .intervals import compute

UC="RUN_20261216_094638_capacity"
U_SHA="4b3c350e36be64b9da6cc99a5f21a54678a60d6d44aef9b70886b335ff109125"


def dependency(r):
    prior(r)
    upstream(r,UC,U_SHA,"capacity",["unlimited.py","proof.py","after.md"])


def main():
    t=ROOT/"tests/test_linyi_lane_scale_intervals.py"
    with Run("clock","windows",extra=[t],timeBasis="EXT scan and locked handoff start") as r:
        dependency(r)
        tests(r,t.name)
        r.note("Enumerate distinct scan starts, reserve in advance, or choose before handoff")
        results,survivors=compute(sources(r),read(r.get(UC,"capacity.json")))
        dump(r.out/"screens.json",results,True)
        dump(r.out/"summary.json",results["summary"])
        dump(r.private/"remaining.json",survivors)
        r.note("Summary and overlapping starts written. No approval or dispatch.")


if __name__=="__main__":
    main()
