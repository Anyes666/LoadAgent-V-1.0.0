from .cohorts import Run,source_seal,origin,read,dump,SPEC,CENSUS
from .procure import PLAN
from .limits import PREV
from .clarify import SCOPE
from .stress import steps,common

FOLLOW="RUN_20261216_025655_clarify"
KEY="4b7eff9f1f5ac59c76165a4def75e8577c13bb643fc6bdf2f9a078e4895c0233"
DEPS=SCOPE+["time_scope.md","stress.py","delay.py"]


def run():
    with Run("delay","delay",DEPS,post_hoc=True,reference="N2 local handling vs N0") as r:
        origin(r)
        source_seal(r,FOLLOW,KEY,"clarify")
        prior=read(r.get(CENSUS,"anchors.json"))
        book=read(r.get(PREV,"purchase.json"))
        scores=read(r.get(PLAN,"layouts.json"))
        rows={}
        for m in SPEC["scenarios"]:
            a=m["code"]
            b=m["compare"] or a
            rows[a]=common(read(r.get(PLAN,a+".json")),read(r.get(PLAN,b+".json")),m,scores[a])
        dump(r.out/"common.json",rows)
        costs=steps(book,prior)
        dump(r.out/"delay.json",costs)
        for c in costs["bounds"]:
            r.note(c["stage"]+" seconds with positive total / each: "+str((c["positive"]["lastSeconds"],c["each"]["lastSeconds"])))


if __name__=="__main__":
    run()
