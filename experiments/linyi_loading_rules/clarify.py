from .cohorts import Run,source_seal,origin,get,fleet,SPEC,dump,read
from .limits import BASE
from .follow import inspect_all

LIMITS="RUN_20261216_025336_limits"
PIN="07f99e356dc4b3983c96967321330dc2b54859c85be00584accedf129bf1664d"
SCOPE=BASE+["after.md","follow.py","clarify.py"]


def run():
    with Run("clarify","clarify",SCOPE,post_hoc=True,limit="only existing survivors",width=[1,2,3]) as r:
        data,records=origin(r)
        source_seal(r,LIMITS,PIN,"limits")
        r.note("Direct recheck on remaining bounds, first occurrence and booking status")
        a,b=inspect_all(SPEC,*get(data,"profiles model"),records,*get(data,"history/EXT history/buses"),
                       fleet(data),*get(data,"priorPolicy layerPolicy"),read(r.get(LIMITS,"windows.json")))
        dump(r.out/"follow.json",a)
        dump(r.private/"follow_rows.json",b,True)
        r.note(f'{a["pointClocks"]} different scan seconds from {a["repeatedChecks"]} overlapping assessments')


if __name__=="__main__":
    run()
