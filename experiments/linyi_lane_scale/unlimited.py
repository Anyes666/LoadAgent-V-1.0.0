"""Run fixed dimension certificates after independent mathematical microchecks."""
from .archive import Run,dump,read,ROOT
from .inputs import sources
from .settle import upstream,CE,C_SHA
from .proof import compute
import subprocess
import sys

LE="RUN_20261216_094630_ledger"
L_SHA="64d7f1dff2a26d1b3484f439471a410574b1d2bb70fc226a7628aa1cfc05619b"


def prior(r):
    upstream(r,CE,C_SHA,"census",["scale.py","census.py","mechanics.py","inputs.py"])
    upstream(r,LE,L_SHA,"ledger",["settle.py","slotbook.py","backup.py","mechanics.py","inputs.py"])


def tests(r,pattern):
    with (r.out/"tests.log").open("xb") as log:
        subprocess.run([sys.executable,"-B","-X","utf8","-m","unittest","discover","-s","tests",
                        "-p",pattern,"-v"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=120)


def main():
    t=ROOT/"tests/test_linyi_lane_scale_proof.py"
    with Run("capacity","unlimited",extra=[t],analysis="post hoc geometric certificate") as r:
        prior(r)
        tests(r,t.name)
        r.note("Independent axis certificates. Predeclared P and extra turn sensitivity.")
        report=compute(sources(r),read(r.get(CE,"census.json")))
        dump(r.out/"capacity.json",report,True)
        dump(r.out/"summary.json",report["summary"])
        r.note("Static resource and economic ceilings by location; no candidate orders selected")


if __name__=="__main__":
    main()
