from .archive import HERE, ROOT, read, check, digest, parent
from .ingest import DEPS, REG

PINS=read(HERE/"studies.json")
SHEETS={"source":"evidence","costs":"evidence","bridge":"bridge","tariff":"bridge","witness":"bridge",
        "nonadditive":"lots","lots":"lots","relief":"lots","upper":"upper","detail":"detail",
        "robust":"robust","point":"point"}
BASE=DEPS+["studies.json","receipts.py"]


def book(r):
    """Pin outputs and ensure the executable used in each computation hasn't been swapped."""
    for mode,(name,h) in PINS.items():
        r.seal(name,h)
        m=parent(name,mode)[2]
        check(m["mode"]==mode,"mode mismatch")
        for path,sha in m["source_hashes"].items():
            if path.startswith("experiments/linyi_economics/"):
                check(digest(ROOT/path)==sha, "source changed after analysis "+path)
    x={k:read(r.get(PINS[mode][0],k+".json",mode)) for k,mode in SHEETS.items()}
    x["groups"]=read(r.private_file(PINS["lots"][0],"lots.json","lots"))
    x["detailPoints"]=read(r.get(PINS["point"][0],"checks.json","point"))
    return x
