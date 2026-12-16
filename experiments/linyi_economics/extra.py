"""Use only the same registered anchors. Additional arithmetic after examining results."""
from experiments.linyi_viability.layer import floor_area
from .archive import Run, read, dump, check, via
from .ingest import REG, DEPS, SPEC, dataset, shared
from .refine import assess

UP="RUN_20261216_012416_upper"
UP_SHA="389e704dad9225f7b5ef64b11ca58c3a5c0e1931aa8b3237cfe488abc36d37bf"
LT="RUN_20261216_012254_lots"
LT_SHA="b0bc7a74f6bafff632cf80a0a2ca0783333cced90838c9cef581fba3ed89bb86"


def run():
    with Run("detail","extra",DEPS+["necessary.py","refine.py","extension.md","extra.py"],
             registration=REG,exploratory=True) as r:
        paths=dataset(r)
        d=shared(paths)
        r.seal(UP,UP_SHA)
        prev=read(r.get(UP,"upper.json","upper"))
        pack=read(r.old("data/CONT_economics.json"))["packing_fen_per_unit"]
        rules=read(via.HERE/"design.json")["rates"]["floor"]
        r.note("Recheck existing windows after restoring unavoidable costs and floor area")
        result=assess(prev,read(paths["history/EXT"]),read(paths["history/buses"]),d["profiles"],
                      d["model"],read(paths["groups"])["sender"],d["trucks"],SPEC,pack,rules,floor_area)
        check(len(result["results"])==80,"missing scopes")
        dump(r.out/"detail.json",result)


if __name__=="__main__":
    run()
