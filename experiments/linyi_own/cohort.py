"""Fixed-window evidence chain. No simulated events are rescheduled."""
from .archive import HERE, OUT, check, read, digest
from .register import DESIGN
from .audit import DEPS as CHECKS

SEALED=read(HERE/"sealed.json")
SOURCE=CHECKS+["cohort.py","sealed.json","supplement.md"]
DAYS=DESIGN["days"]
ARMS=[s["id"] for s in DESIGN["scenarios"]]
AUDITS=dict(zip(DAYS,SEALED["audits"],strict=True))


def cohorts(r):
    summaries={}
    for d,tag in AUDITS.items():
        meta=read(r.get(tag,"summary.json","audit"))
        key=meta["native"]
        check(digest(OUT/tag/"manifest.json")==SEALED["audits"][tag] and
              key==SEALED["native"][DAYS.index(d)] and meta["inputs"]==SEALED["inputs"] and
              meta["days"]==d and list(meta["cases"])==ARMS,"windows drifted")
        check(read(r.get(key,"engine.json","native"))["inputs"]==SEALED["inputs"] and
              read(OUT/tag/"manifest.json")["data_hash"][key]==digest(OUT/key/"manifest.json"),"native batch mismatch")
        summaries[d]=meta["cases"]
    return summaries
