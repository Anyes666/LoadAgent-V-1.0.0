"""Attach the common release to an isolated study without changing its data."""
from .source import Run,read,dump,DEPS,check,inventory,fleet,get,SPEC
from .archive import ROOT,HERE,digest,parent

CENSUS="RUN_20261216_024041_census"
CENSUS_SHA="197f32d32e204a7150632030217582ba6bd0c9eaf2d0a2a26ee8573c925b5218"
BASE=DEPS+["cohorts.py","triage.py","ownership.py"]
PACK=BASE+["physical.py","restraint.py","cash.py"]


def source_seal(r,tag,pin,mode):
    r.seal(tag,pin)
    m=parent(tag,mode)[2]
    for name,h in m["source_hashes"].items():
        if name.startswith(("experiments/linyi_loading_rules/","src/linyiLoadingRules/")):
            check(digest(ROOT/name)==h,"source changed after calculation "+name)
    return m


def origin(r):
    data=inventory(r)
    source_seal(r,CENSUS,CENSUS_SHA,"census")
    records=read(r.get(CENSUS,"tickets.json","census"))
    return data,records


def stream(data):
    return get(data,"profiles model history/EXT history/LOCAL history/local_buses rate lots previous")
