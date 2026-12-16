"""Independent recomputation with no order-level data emitted."""
from .archive import Run,read,dump,check
from .inputs import sources
from .settle import upstream
from .windows import UC
from .finish import CL
from .market import certified,IN
from .witness import verify

MK="RUN_20261216_095538_quote"
M_SHA="8611a0c286532f114c5654949e6c7d4ee54fcfe21dddbb6b099a4d30dc4861b9"


def prior(r):
    certified(r)
    upstream(r,MK,M_SHA,"quote",["parity.py","market.py","parity.md"])


def main():
    with Run("witness","recheck",verification="alternate integer price and length arithmetic") as r:
        prior(r)
        r.note("Cross-check the 60 strict line/truck ceilings and the prior legacy starts")
        result=verify(sources(r),*(read(r.get(tag,k+".json")) for tag,k in [
            (UC,"capacity"),(CL,"screens"),(CL,"remaining"),(IN,"integral"),(IN,"cuts")]))
        check(result["strict"]["marginCap"]==247952,"witness")
        dump(r.out/"proof.json",result)
        r.note("Legacy windows not excluded by the independent check: "+str(result["legacy"]["remaining"]))


if __name__=="__main__":
    main()
