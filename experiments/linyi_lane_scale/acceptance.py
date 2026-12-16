"""Test the ZIP independently of the working directory and of Python user packages."""
import subprocess
import sys
import time
from .archive import Run,check,read,dump,walk,digest,parent
from .delivery import ZIP,NAME,files,QA
from .distribution import links,extract
from .browser import verify
from .verify_release import embedded

PK="RUN_20261216_104254_package"
P_SHA="542ff6fba6c4f2b9e9c0f90e6a59685dc098422c208aa66d9972f1082a74a675"


def main():
    with Run("acceptance","acceptance",extra=files(),detached=True) as r:
        q=r.seal(PK,P_SHA,"package")
        parent(PK,verify=True)
        info=read(r.get(PK,"delivery.json"))
        z=r.get(PK,ZIP)
        expect={k.removeprefix("交付/"):h for k,h in q["private_hashes"].items() if k.startswith("交付/")}
        check(digest(z)==info["sha256"] and len(expect)==info["files"],"package binding")
        folder=r.private/"review"
        r.note("ZIP member names, CRC, byte count and SHA-256")
        count=extract(z,folder,expect)
        r.note("Isolated standard-library recomputation of all results and embedded exports")
        command=["-B","-I","-S","-X","utf8","verify_release.py"]
        log=r.private/"verify.log"
        start=time.monotonic()
        with log.open("xb") as stream:
            subprocess.run([sys.executable,*command],cwd=folder,check=True,timeout=440,
                           stdout=stream,stderr=subprocess.STDOUT)
        seconds=round(time.monotonic()-start,3)
        result=read(log)
        check(result["technical"]=="PASS" and result["business"]=="NO_GO" and result["release"] is False
              and result["page"]==info["page"] and result["indexed"]+1==count and
              result["strictMarginCapFen"]==247952 and result["accountingFen"]==13024925,"detached policy")
        r.note("User checks on offline file extracted from ZIP")
        feed,payload=embedded(folder/NAME)
        browser=verify(folder/NAME,feed,r.private/"browser",full=False)
        check(browser["html"]==info["page"] and result["payload"]==payload
              and browser["downloads"]==6 and browser["jointRates"]==48,"review UI")
        check(walk(folder)==expect,"unexpected file changes during reuse")
        quality=read(r.get(QA,"quality.json"))
        dump(r.out/"accepted.json",dict(technical="PASS",business="NO_GO",release=False,optimization=False,
            source=PK,zip=info["sha256"],entries=count,index=info["index"],docLinks=links(folder),
            command="python "+" ".join(command),seconds=seconds,detached=result,tests=quality["passed"],
            subtests=quality["subtests"],browser={k:v for k,v in browser.items() if k!="dimensions"}))
        r.note("Technical PASS. Business NO_GO. No dispatch.")


if __name__=="__main__":
    main()
