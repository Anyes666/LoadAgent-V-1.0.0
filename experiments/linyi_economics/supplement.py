"""Combined local release. Preserve the exact main delivery and label the later proof separately."""
import hashlib
import json
import re
import runpy
import subprocess
import sys
from urllib.parse import unquote
from zipfile import ZipFile,ZIP_DEFLATED
from experiments.linyi_modes.acceptance import extract
from .archive import Run, ROOT, HERE, ACCEPT, check, read, dump, digest, walk
from .capacity import PK, AC, PK_SHA, AC_SHA
from .capacity_limit import INDEX
from .quality import files
from .browser import verify
from .web import NAME

CAP="RUN_20261216_020833_capacity"
SHA="7e5f49986efc66c37f44f0d9a40cdb07d8cca2e9e11771abb0ab68a3de29fd88"
BUNDLE="LoadAgent_临沂自主组车经营核验_含单列证明.zip"
SUP=ACCEPT/"补充"
CK=ACCEPT/"checks"
EXTRA={"阅读说明.md": CK/"阅读说明.md", "verify_all.py":CK/"verify_all.py",
       "补充/check_capacity.py":CK/"check_capacity.py", "补充/check_tables.py":CK/"check_tables.py",
       "补充/tables_audit.json":CK/"result.json",
       **{"补充/"+name:SUP/name for name in ("capacity.json","capacity.csv","capacity.svg","capacity_limit.py",
                                                    "capacity_note.md","单列收入边界.md")}}


def references(folder):
    reports=[folder/"阅读说明.md",folder/"补充/单列收入边界.md",*(folder/"主包").glob("*.md")]
    links=0
    for p in reports:
        text=p.read_text(encoding="utf-8-sig")
        check("TODO" not in text and "\ufffd" not in text and text.count("```")%2==0,"invalid guide")
        for k in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)",text):
            f=(p.parent/unquote(k.split("#")[0].strip("<>"))).resolve()
            check(f.is_relative_to(folder.resolve()) and f.is_file(),"invalid guide link "+k)
            links+=1
    check(len(reports)==7 and links>=30,"incomplete guide")
    return links


def run():
    deps=files()+[*EXTRA.values(),CK/"draw_capacity.py",ROOT/"experiments/linyi_modes/acceptance.py"]
    with Run("supplement","supplement",deps,package=PK,acceptance=AC,appendix=CAP,
             change="Archive the accepted main files and supplementary bounds without editing either") as r:
        for k,h in ((PK,PK_SHA),(AC,AC_SHA),(CAP,SHA)):
            r.seal(k,h)
        evidence=r.get(AC,"acceptance.json","acceptance")
        proof=read(evidence)
        package=read(r.get(PK,"package.json","package"))
        original=r.get(PK,package["archive"])
        check(proof["index"]==package["index"]==INDEX and
              digest(original)==proof["sha256"]==package["sha256"],"accepted identity")
        r.note("Reviewing the archived algebra and the independent checks")
        extra={k:r.pin("entry/"+k,v,origin="supplementary evidence") for k,v in EXTRA.items()}
        extra["补充/technical.json"]=evidence
        extra["补充/capacity_tests.log"]=r.get(CAP,"test.log","capacity")
        for name in ("capacity.json","capacity.csv"):
            check(digest(r.get(CAP,name))==digest(SUP/name),"capacity result")
        for name in ("capacity_limit.py","capacity_note.md"):
            check(digest(r.get(CAP,"source/"+(HERE/name).relative_to(ROOT).as_posix()))==
                  digest(SUP/name)==digest(HERE/name),"capacity source")
        check(digest(CK/"check_tables.py")==read(CK/"result.json")["script"],"cross-check script")
        draw=runpy.run_path(str(CK/"draw_capacity.py"))["render"]
        draw(SUP/"capacity.json",r.out/"capacity.svg",r.private/"capacity.png")
        check(digest(SUP/"capacity.svg")==digest(r.out/"capacity.svg"),"figure")
        trial=read(r.get(PK,"交付/sha256.json"))
        trial["sha256.json"]=INDEX
        check(len(trial)==proof["files"]==716,"main evidence size")
        r.note("Building an extended copy with every main file byte identical")
        dst=r.private/BUNDLE
        hashes={"主包/"+k:v for k,v in trial.items()}
        hashes.update({k:digest(p) for k,p in extra.items()})
        dump(r.out/"files.json",hashes)
        with ZipFile(original) as source,ZipFile(dst,"x",compression=ZIP_DEFLATED,compresslevel=5) as release:
            check(len(source.namelist())==len(trial) and set(source.namelist())==set(trial),"main archive files")
            for k,v in trial.items():
                data=source.read(k)
                check(hashlib.sha256(data).hexdigest()==v,"main data changed")
                release.writestr("主包/"+k,data)
            for k,p in extra.items():
                release.write(p,k)
            release.write(r.out/"files.json","files.json")
        expected={**hashes,"files.json":digest(r.out/"files.json")}
        here=r.private/"x"
        count=extract(dst,here,expected)
        links=references(here)
        r.note("Replaying both independent audits on the physical ZIP")
        cmd=[sys.executable,"-B","-I","-S","-X","utf8","verify_all.py"]
        for name,flags in (("inventory",["--files"]),("replay",[])):
            with (r.private/(name+".log")).open("xb") as log:
                subprocess.run(cmd+flags,cwd=here,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
        replay=json.loads((r.private/"replay.log").read_text(encoding="utf-8").strip().splitlines()[-1])
        check(replay["combined"]=="PASS" and replay["business"]=="NO_GO" and not replay["authorization"] and
              replay["secondary"]["metersYuan"]=={"strict":324,"standard":440},"replay status")
        r.note("Validating the exact nested offline page and exports")
        site=verify(here/"主包"/NAME,read(here/"主包/data/feed.json"),r.private,True)
        check(site["sha"]==proof["site"]["sha"] and not site["externalRequests"] and not site["errors"],"browser")
        check(walk(here)==expected and count==len(expected),"modified files")
        dump(r.out/"supplement.json",dict(archive=BUNDLE,sha256=digest(dst),zipBytes=dst.stat().st_size,
             verified=count,mainFiles=716,originalArchive=package["sha256"],links=links,replay=replay,site=site,
             sourceArchive=PK,acceptance=AC,appendix=CAP,technical="PASS",business="NO_GO",optimization=False,
             dispatch=False,tests=proof["tests"],subtests=proof["subtests"],supplementTests=7,
             command="python "+" ".join(cmd[1:])))
        r.note("Combined local evidence verified. Technical PASS / business NO_GO")


if __name__=="__main__":
    run()
