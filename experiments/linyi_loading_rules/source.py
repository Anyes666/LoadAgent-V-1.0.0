"""Release inputs are named identically inside the independent verification package."""
from .archive import Run,read,dump,check
from .inputs import checked,SEALS,ARMS,SPEC

FREEZE="RUN_20261216_023955_freeze"
PIN="bb9f9574026faf9f5dbbd3ea48b6ef2bd2de80a656918970bfbff16f461494df"
DEPS=SEALS+["source.py"]


def inventory(r):
    return checked(r,FREEZE,PIN)


def get(data,names):
    return [read(data[k]) for k in names.split()]


def fleet(data):
    trucks=sorted([v for v in read(data["CONT_vehicles"])["templates"] if v["source"]=="CONTRACT"],
                  key=lambda t:t["mm"][0])
    check([t["mm"][0] for t in trucks]==SPEC["contractLengths"] and all(t["response_s"]==1800 for t in trucks),
          "catalogue")
    return trucks


def ownership_objects(data):
    return [*get(data,"previous via sensitivity rights"),
            {a:read(data["own/"+a]) for a in ARMS},read(data["anchors"]),fleet(data)]
