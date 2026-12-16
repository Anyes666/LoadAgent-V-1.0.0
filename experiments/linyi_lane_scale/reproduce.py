"""Revalidate the sealed prior calculation before using its inputs."""
import subprocess
import sys
from .archive import Run, ROOT, OLD, PRIOR, check, read, dump

PREVIOUS=ROOT/"artifacts/linyi_loading_rules/RUN_20261216_032457_acceptance"


def main():
    with Run("repro","reproduce",detached=True) as r:
        m=read(r.pin("load/accept",PREVIOUS/"manifest.json",
            "6fd235b60b3b8f8360f5e740ae8cc7348b89be3b35be6b2a7490e649aad44500"))
        accepted=read(r.pin("load/receipt",PREVIOUS/"accepted.json",m["outputs"]["accepted.json"]))
        check(m["status"]=="SUCCESS" and accepted["business"]=="NO_GO","earlier decision")
        r.pin("load/archive",PRIOR/"LoadAgent_临沂装载包装与采购_LY-LOAD-1.0.zip",
              "d446b55f76af4a6b388a225fbdb49853357c05aacf8d6c6a9cc9125a091bc5e1")
        executable=r.old("verify_release.py")
        r.note("Isolated LY-LOAD-1.0 replay, Python stdlib only")
        log=r.private/"replay.log"
        with log.open("xb") as f:
            subprocess.run([sys.executable,"-B","-I","-S","-X","utf8",executable.name],
                           cwd=OLD,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=560)
        got=read(log)
        check(got==accepted["detached"],"detached comparison")
        dump(r.out/"comparison.json",got)
        r.note("Exact previous receipt match")


if __name__=="__main__":
    main()
