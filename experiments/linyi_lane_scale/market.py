"""Frozen 38-ticket procurement thresholds and fleet requirements."""
from .archive import Run,dump,read,ROOT,check
from .inputs import sources
from .settle import upstream,CE
from .unlimited import LE,tests
from .finish import prior
from .parity import pricing

IN="RUN_20261216_095250_integer"
I_SHA="669b561a6ca8ad4382d13a0ba67f31589c7323067e37510a3226f27ad98e7dbb"


def certified(r):
    prior(r)
    upstream(r,IN,I_SHA,"integer",["integer_review.md","diagnosis.py","finish.py","integral.py"])


def main():
    t=ROOT/"tests/test_linyi_lane_scale_parity.py"
    with Run("quote","market",extra=[t],baseAccount="same 38 tickets, transfer scope varied") as r:
        certified(r)
        tests(r,t.name)
        r.note("Match H09 costs against bundled procurement using the original net freight")
        out=pricing(sources(r),*(read(r.get(tag,k+".json")) for tag,k in
                    [(LE,"ledger"),(LE,"reserved"),(LE,"visits"),(CE,"census")]))
        check(out["addedCash"]==316847 and out["cashCost"]==883153 and
              out["quotes"][1]["firstStrict"]==829434,"cash bridge")
        dump(r.out/"parity.json",out)
        r.note("All quotes are inequalities only. No inferred offer.")


if __name__=="__main__":
    main()
