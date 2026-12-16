"""Replay the released previous version with no project import available to the verifier."""
import json
import sys
import subprocess
from .archive import Run,PRIOR,OLD,eco,check,digest,dump,read


def run():
    with Run("repro","reproduce",["reproduce.py"],runtime="Python isolated",timeout=600) as r:
        r.note("Validating LY-ECO-1.0 and recomputing its two checks")
        src=r.old("verify_all.py")
        info=read(r.pin("eco/review",eco.OUT/PRIOR/"supplement.json",
                   read(eco.OUT/PRIOR/"manifest.json")["outputs"]["supplement.json"],"technical receipt"))
        check(info["verified"]==len(r.old_index)+1==730 and info["business"]=="NO_GO","upstream scope")
        r.pin("eco/zip",eco.CONTROL/PRIOR/info["archive"],info["sha256"],"controlled release")
        with (r.private/"replay.log").open("xb") as log:
            subprocess.run([sys.executable,"-B","-I","-S","-X","utf8",src.name],cwd=OLD,
                stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
        observed=json.loads((r.private/"replay.log").read_text(encoding="utf-8").strip().splitlines()[-1])
        check(observed==info["replay"] and observed["combined"]=="PASS" and observed["core"]["better"]==0,
              "reproduction mismatch")
        dump(r.out/"reproduced.json",observed)
        r.note("LY-ECO-1.0, 15 tables and 240 additional bounds reproduced")


if __name__=="__main__":
    run()
