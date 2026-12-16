from .source import Run,inventory,get,DEPS,check,dump,ownership_objects
from .triage import classify
from .ownership import analyze


def run():
    with Run("census","census",DEPS+["census.py","triage.py","ownership.py"]) as r:
        data=inventory(r)
        r.note("Validating order coverage, box declarations and carrier assignment")
        summary,records=classify(*get(data,"profiles labels model"))
        check(len(records)==1399 and sum(u["units"] or 0 for u in records)==557,"population")
        dump(r.private/"tickets.json",records,True)
        dump(r.out/"census.json",summary)
        r.note("Reconciling identical freight responsibilities and actual purchase boundaries")
        accounts=analyze(*ownership_objects(data))
        dump(r.out/"anchors.json",accounts)
        r.note("Reviewed all templates, six historical anchors and the paired development accounts")


if __name__=="__main__":
    run()
