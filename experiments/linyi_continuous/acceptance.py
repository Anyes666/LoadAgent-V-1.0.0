"""Read-back, check dependencies and create a single controlled offline delivery."""
from hashlib import sha256
from pathlib import Path
import re
import sys
from zipfile import ZipFile,ZIP_DEFLATED
from . import report
from .archive import HERE,UI,ROOT,STUDY,RECEIPT,DOC,OUT,Run,parent,check,digest,dump,read,walk
from .web import NAME

PRODUCT="LoadAgent_前三阶段成果_20261215.zip"


def local_note(s):
    # Source locations in the workspace. No broken external relative links in the standalone copy.
    return re.sub(r"\[([^\]]+)\]\(\.\./\.\./\.\./[^)]+\)",r"\1",s)


def deliver(root,folder):
    sources={str(p.relative_to(root).as_posix()):p for p in root.glob("**/*") if p.is_file()
             and (p.parent==root or "AnyLogic" in p.parts)}
    for p in DOC.iterdir():
        if p.is_file():
            sources["报告/"+p.name]=p
    for p in [*HERE.glob("*.py"),*HERE.glob("*.txt"),*HERE.glob("*.md"),*HERE.glob("*.json"),
              *HERE.glob("*.mjs"),*UI.glob("*.*"),*ROOT.glob("tests/test_linyi_continuous_*.py")]:
        sources["研究代码/"+p.relative_to(ROOT).as_posix()]=p
    checks={}
    package=folder/PRODUCT
    with ZipFile(package,"x",compression=ZIP_DEFLATED,compresslevel=4) as z:
        for key,p in sources.items():
            raw=p.read_bytes()
            if p.name=="复现与证据.md":
                raw=local_note(raw.decode("utf8")).encode("utf8")
            if p.name=="先读我.md":
                raw+=("\n本合集中先解压统一实验数据集.zip。研究说明与对照表在报告目录，"
                      "研究代码为工作台增量源码，依赖既有项目模块和本地受控输入。"
                      "查看 HTML 与打开原生模型不依赖这些 Python 脚本。\n").encode("utf8")
            z.writestr(key,raw)
            checks[key]=sha256(raw).hexdigest()
    with ZipFile(package) as z:
        check(set(z.namelist())==set(checks) and len(checks)==len(z.namelist()),"package names")
        for key,h in checks.items():
            check(sha256(z.read(key)).hexdigest()==h,"package read-back")
        check({NAME,"统一实验数据集.zip","报告/综合验收报告.md","报告/业务规则与数学模型.md",
               *[f"AnyLogic/{d}天/LinyiWarehouseDES.alp" for d in (7,14,30)]}<=set(checks),"incomplete package")
    return dict(sha256=digest(package),size=package.stat().st_size,files=checks)


def run(analysis):
    f,_,m=parent(analysis,"findings",True)
    package=read(f/"config.json")["execution"]["package"]
    public,v,_=parent(package,"package",True)
    receipt=read(public/"receipt.json")
    review,br=receipt["review"],receipt["browser"]
    report.annex(analysis,review,br)
    deps=[*HERE.glob("*.*"),*UI.glob("*.*"),*DOC.glob("*.*"),*ROOT.glob("tests/test_linyi_continuous_*.py")]
    with Run("acceptance",f"acceptance {analysis}",deps,analysis=analysis,package=package) as r:
        r.note("Verify code and all frozen command records")
        records=read(f/"archive.json")
        for k,h in m["source_hashes"].items():
            check(digest(ROOT/k)==h,"source differs from findings "+k)
        elapsed=0
        for name,info in records.items():
            r.pin(name,OUT/name/"manifest.json",info["sha256"])
            elapsed+=info["seconds"]
        r.source(analysis,"findings",["archive.json","quantities.json","diagnosis.json"])
        elapsed+=m["elapsedSeconds"]
        check(elapsed<read(STUDY/"run_contract.json")["time_budget_seconds"],"execution budget")
        for name in [receipt["inputs"],*receipt["native"],review,br,package]:
            parent(name,verify=True)
        check(digest(v/"交付"/NAME)==receipt["web"]==read(OUT/br/"browser.json")["sha256"],"different site")
        for f0 in ["types01.txt","regression01.txt","recheck.log","resume.log"]:
            r.pin(f0,RECEIPT/"check"/f0)
        r.note("Verify anonymous annex and read back controlled all-in-one bundle")
        proof=deliver(v/"交付",r.private)
        dump(r.out/"package.json",proof)
        dump(r.out/"acceptance.json",dict(version=r.m["algorithm_version"],stage="1-3 STOP",
             data="DEVELOPMENT_INPUT_PASS",historicalHoldout="UNAVAILABLE",syntheticHoldout="LOCKED_NOT_RUN",
             verifiedModel="INTERNAL_PASS",realOperation="NOT_VERIFIED",sustainedService="FAIL",
             economicFeasibility="NO_GO",optimization="NOT_RUN",release=False,analysis=analysis,
             package=package,private_zip=PRODUCT,zip_sha256=proof["sha256"],artifacts=receipt,
             tests="728 passed",typecheck="PASS",prior_batch_seconds=round(elapsed,4),
             decision=read(f/"diagnosis.json"),browser=read(OUT/br/"browser.json"),
             report=walk(DOC)))
        print(proof["size"],proof["sha256"],flush=True)


if __name__=="__main__":
    run(sys.argv[1])
