from .focus import assess
from .archive import Run, read, dump
from .ingest import REG, DEPS, SPEC, dataset, shared

RB="RUN_20261216_013012_robust"
RB_SHA="e0864542ed112eddcf8224257ccc55bb164f61053406f9cd30a7828801d77675"
DT="RUN_20261216_012706_detail"
DT_SHA="a742cc8b26b9ef4f8a78a845d9b8c7370c3ea6404da3bfb5c83de136f3b7a4ff"


def run():
    with Run("point","point",DEPS+["point.py","focus.py","focus.md","alternate.py"],
             registration=REG,exploratory=True) as r:
        paths=dataset(r)
        d=shared(paths)
        r.seal(RB,RB_SHA)
        floor=read(r.old("source/experiments/linyi_viability/design.json"))["rates"]["floor"]
        r.note("Original single-place records and first-of-day membership")
        summary,detail=assess(d["profiles"],d["model"],read(paths["groups"]),read(paths["history/EXT"]),
                        read(paths["history/buses"]),d["trucks"],SPEC,floor,read(r.get(RB,"robust.json")))
        dump(r.out/"point.json",summary)
        dump(r.private/"checks.json",detail,True)


if __name__=="__main__":
    run()
