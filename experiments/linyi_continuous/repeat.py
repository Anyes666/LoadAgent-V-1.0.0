"""Repair the two inventory units without changing any demand, fees or decision rules."""
import subprocess
import sys
from .archive import HERE, ROOT, OUT, DESIGN, STUDY, RECEIPT, check, dump, parent, digest, read, now


def invoke(stage,*arguments):
    before=set(OUT.glob("RUN_*"))
    subprocess.run([sys.executable,"-B","-X","utf8","-m","experiments.linyi_continuous."+stage,*arguments],
                   check=True,cwd=ROOT)
    path,=[f for f in set(OUT.glob("RUN_*"))-before if f.name.split("_")[3]==stage]
    parent(path.name,stage)
    return path.name


def main():
    first=read(STUDY/"inputs/frozen.json")
    old=parent(first["dataset"],"inputs",True)[2]
    new=invoke("inputs")
    p,v,m=parent(new,"inputs",True)
    for f in ["orders.json","parameters.json","pieces.json","row_index.json","road_posthoc.json"]:
        check(old["private_hashes"][f]==m["private_hashes"][f],"input drift "+f)
    for f in ["vehicles.json","support.json","economics.json","dataset.json","lineage.json"]:
        check(old["outputs"][f]==m["outputs"][f],"scenario drift "+f)
    dump(STUDY/"inputs/correction.json",dict(at=now().isoformat(),dataset=new,manifest=digest(p/"manifest.json"),
         superseded=first["dataset"],reason="TOTE counts articles; floor counts whole orders",
         sources={f.name:digest(f) for f in HERE.glob("*") if f.name in first["sources"] or
                  f.name in ("correction.md","repeat.py","review.py","audit.py")},
         test=digest(RECEIPT/"check/capacity-recheck.txt")))
    windows=[invoke("native",new,str(d)) for d in DESIGN["days"]]
    review=invoke("review",new,*windows)
    dump(STUDY/"raw/rerun.json",dict(inputs=new,native=windows,review=review))


if __name__=="__main__":
    main()
