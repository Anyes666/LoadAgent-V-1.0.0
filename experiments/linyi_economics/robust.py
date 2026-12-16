from .alternate import compare
from .archive import Run, read, dump
from .ingest import REG, DEPS, SPEC, dataset, shared
from .extra import UP, UP_SHA


def run():
    with Run("robust","robust",DEPS+["necessary.py","refine.py","extra.py","alternate.py","robust.py",
             "dual.md"],registration=REG,exploratory=True) as r:
        paths=dataset(r)
        d=shared(paths)
        r.seal(UP,UP_SHA)
        book=read(r.get(UP,"upper.json","upper"))
        floor=read(r.old("source/experiments/linyi_viability/design.json"))["rates"]["floor"]
        r.note("Independent prefix sums and two definitions of the post-work target")
        out=compare(read(paths["history/EXT"]),read(paths["history/buses"]),d["profiles"],d["model"],
                    read(paths["groups"]),d["trucks"],SPEC,floor,book)
        dump(r.out/"robust.json",out)


if __name__=="__main__":
    run()
