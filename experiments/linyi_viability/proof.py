"""Payment and revenue validation, independent of the producer's moving windows."""
from .archive import Run,dump,read,digest,check,ROOT
from .audit import FROZEN
from .mechanisms import INDEX,FILES
from .inputs import bind,SPEC
from . import crosscheck as alt

MECH="RUN_20261216_003244_mechanisms"
SEAL="ed054c1fba8b33943b283deee2ee2c5d8f3a263bdbc4dd510158c42ae7918f79"
SCOPE=FILES+["screens.py","layer.py","bounds.py","crosscheck.py","proof.py"]


def run():
    with Run("certify","proof",SCOPE,checkModel=MECH,screen=INDEX["screens"]) as r:
        labels=bind(r)
        for key,h in {**INDEX["hashes"],MECH:SEAL,**FROZEN["pins"]}.items():
            r.seal(key,h)
        key=INDEX["screens"]
        tab=read(r.get(key,"ceilings.json","screens"))
        data=read(r.get(key,"sufficient.json","screens"))
        model=read(r.get(FROZEN["inputs"],"model.json","inputs"))
        alt.physical(data[0],model,read(r.old("data/profiles.json")))
        def open_old(path):
            return read(r.old("data/30/"+path+".json"))
        alt.trace(data,open_old("tickets/EXT"),open_old("tickets/LOCAL"),open_old("carrier/EXT"),
                  model,labels["sender"])
        def fetch(code):
            r.note("Independent certificates "+code)
            return r.get(key,code+".json.gz","screens").read_bytes()
        proof=alt.independent(data,SPEC,tab,fetch)
        dump(r.out/"comparison.json",dict(**proof,authorized=False))


if __name__=="__main__":
    run()
