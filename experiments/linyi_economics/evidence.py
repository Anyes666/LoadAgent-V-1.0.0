from .archive import Run, read, dump
from .ingest import DEPS, REG, dataset, shared
from .sourcebook import source, prep


def run():
    with Run("evidence","evidence",DEPS+["sourcebook.py","evidence.py"],registration=REG) as r:
        p = dataset(r, True)
        a = shared(p)
        ps, model = a["profiles"], a["model"]
        r.note("Check evidence levels and reconcile all earlier template fees")
        report, labels = source(ps,model,read(p["groups"]),read(p["anchors"]),read(p["fees"]),
                                 read(p["coverage"]),a["rate"])
        dump(r.out/"source.json", report)
        dump(r.private/"labels.json", labels, True)
        r.note("Split piece and unit costs. Preserve measured-vs-imputed boundary")
        costs, rows = prep(ps, model)
        dump(r.out/"costs.json", costs)
        dump(r.private/"profiles.json", rows, True)


if __name__=="__main__":
    run()
