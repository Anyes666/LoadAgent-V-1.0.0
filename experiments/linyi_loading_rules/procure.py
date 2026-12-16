from .cohorts import Run,source_seal,origin,get,fleet,SPEC,read,dump,CENSUS
from .review import COMPONENTS
from .sides import purchases

PLAN="RUN_20261216_024833_layouts"
PIN="a33d6dbff515be41189fe14727f0dad0474de7da8ef60f05717770bc7320dfb7"
ELEMENTS=COMPONENTS+["procure.py","sides.py"]


def run():
    with Run("procure","procure",ELEMENTS,reference="N0",held="N2/same five",bill=SPEC["finance"]) as r:
        data,records=origin(r)
        source_seal(r,PLAN,PIN,"layouts")
        q,s=purchases(SPEC,*get(data,"profiles model"),records,fleet(data),read(r.get(CENSUS,"anchors.json")),
                      *get(data,"own/N0 own/N2 matches"))
        dump(r.out/"purchase.json",q)
        dump(r.private/"visits.json",s,True)
        r.note("N2 vs N0: frozen %s, no refund %s, full %s fen"%(q["frozen"],q["zero"],q["fullChange"]))


if __name__=="__main__":
    run()
