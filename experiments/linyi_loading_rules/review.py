from .cohorts import Run,PACK,source_seal,read,dump,origin,check,get,fleet,SPEC
from .layouts import cases,aggregate
from .witness import audit

BATCH="RUN_20261216_024500_accounts"
SHA="861fb5e35d275a2d266bec072b8ba91c166732cd8063dc33f378776670d1df6d"
COMPONENTS=PACK+["accounts.py","review.py","layouts.py","witness.py"]


def before(r):
    source_seal(r,BATCH,SHA,"accounts")
    return read(r.get(BATCH,"books.json")), read(r.get(BATCH,"paired.json"))


def run():
    with Run("layouts","review",COMPONENTS,scenarios=SPEC["scenarios"]) as r:
        data,records=origin(r)
        books,ledger=before(r)
        ps,model,lots=get(data,"profiles model lots")
        trucks=fleet(data)
        saved={}
        for mode in SPEC["scenarios"]:
            code=mode["code"]
            r.note("Fixed layout "+code+" / sweep and independent checks")
            a=cases(mode,ps,model,records,trucks,lots,ledger[mode["box"]]["accounts"],audit)
            dump(r.private/(code+".json"),a,True)
            parent=read(r.private/(mode["compare"]+".json")) if mode["compare"] else a
            single=read(r.private/"S.json") if code!="S" else a
            summary=aggregate(mode,a,parent,single,len(trucks))
            saved[code]=summary
            r.note(f'{code} {summary["eligible"]} valid under clock and static constraints / {summary["saved"]} cheaper')
        check(saved["S"]["eligible"]==1861,"incompatible original")
        dump(r.out/"layouts.json",saved)


if __name__=="__main__":
    run()
