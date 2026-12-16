from .cohorts import Run,source_seal,origin,get,fleet,SPEC,dump
from .procure import ELEMENTS
from .boundary import upper

PREV="RUN_20261216_025045_procure"
PIN="ea938d1d8fcc3e6f7f4df4e107865836e9ab433a0d30f28e5a117fde53f81a97"
BASE=ELEMENTS+["limits.py","boundary.py"]


def run():
    with Run("limits","limits",BASE,upper=SPEC["areaTests"],scope="EXT / same point") as r:
        data,records=origin(r)
        source_seal(r,PREV,PIN,"procure")
        r.note("Check old receipts, add floor and envelope limits by fixed scenarios")
        a,b=upper(SPEC,*get(data,"profiles model"),records,*get(data,"history/EXT history/buses"),fleet(data),
                  *get(data,"priorPolicy layerPolicy oldRobust"))
        dump(r.out/"bounds.json",a)
        dump(r.private/"windows.json",b,True)
        r.note(f'{a["oldMatches"]} old bound matches. {len(b)} overlapping rows left, not trips')


if __name__=="__main__":
    run()
