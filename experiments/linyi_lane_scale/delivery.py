"""Create a local-only reproduction kit from successful, verified receipts."""
from .archive import (Run,ROOT,HERE,DOC,STUDY,ACCEPT,PLAN,VERSION,copy,walk,read,check,
                      secured,dump,digest)
from .inputs import FREEZE,PIN,sources
from .exports import RESULTS,JT
from .web import TB,NAME
from .preview import UI_BUILD
from .figures import BR
from .quality import FG,files,validate
from .distribution import create_zip,links

QA="RUN_20261216_103815_quality"
Q_SHA="194517a01d19cce205e30c34f772b1109cdf267ff356cc706aafa5e067aa280e"
STUDY_SHA="29f62d3fc836582344e6c55e02bce5b9d1e81fec7dd65e61ef96f70ddcbae34e"
ZIP="LoadAgent_临沂专线货源与采购边界_"+VERSION+".zip"


def study(r,out):
    index=r.pin("study/evidence_manifest.json",STUDY/"evidence_manifest.json",STUDY_SHA,"research evidence")
    member=read(index)
    copy(index,out/index.name)
    check(member["file_count"]==len(member["files"])==35,"study coverage")
    for f in member["files"]:
        k=f["path"]
        p=r.pin("study/"+k,secured(STUDY,k),f["sha256"],"research evidence")
        copy(p,out/k)
    log=r.pin("research_check",ACCEPT/"research_check.json",
          "517dfe7dfca8b4f8dfb6e576ad625c319560d8304b6279b1a56d55b809e2cc84","research checks")
    check(read(log)==dict(verdict="PASS",errors=[],advisories=[]),"research validation")
    copy(log,out.parent/"runs"/log.name)


def main():
    with Run("package","delivery",extra=files(),scopeNote="no external distribution") as r:
        r.seal(QA,Q_SHA,"quality")
        check(read(r.get(QA,"quality.json"))["technical"]=="PASS","quality gate")
        validate(r)
        sources(r)
        dst=r.private/"交付"
        r.note("Copy the 18 locked inputs, receipts, teaching explanations and source")
        lock=r.get(FREEZE,"lock.json")
        for name in ("lock.json","network.json"):
            copy(r.get(FREEZE,name),dst/name)
        for k,h in read(lock)["sources"].items():
            src=r.old(k)
            check(digest(src)==h,"old input drift")
            copy(src,dst/k)
        for k,t in {**RESULTS,"coupled":JT}.items():
            copy(r.get(t,k+".json"),dst/"computed"/(k+".json"))
        for folder in (DOC,):
            for path in folder.rglob("*"):
                if path.is_file():
                    copy(path,dst/path.relative_to(folder))
        copy(HERE/"verify_release.py",dst/"verify_release.py")
        for k,h in r.m["source_hashes"].items():
            if not k.startswith(("experiments/linyi_lane_scale/","src/linyiLaneScale/","tests/test_linyi_lane_scale")) and k not in (
                    "package-lock.json","package.json","tsconfig.json",PLAN.relative_to(ROOT).as_posix()):
                continue
            path=secured(r.out/"source",k)
            check(digest(path)==h,"working version")
            copy(path,dst/"source"/k)
        study(r,dst/"research")
        for t,k in ((QA,"history"),(QA,"quality"),(UI_BUILD,"build"),(BR,"browser"),(FG,"check"),(TB,"tablebook")):
            copy(r.get(t,k+".json"),dst/"runs"/(k+".json"))
        copy(r.get(UI_BUILD,"交付/"+NAME),dst/NAME)
        for k in read(r.get(TB,"tablebook.json"))["rows"]:
            copy(r.get(TB,"tables/"+k),dst/"tables"/k)
        check(links(dst)>=14,"relative docs")
        r.note("Seal control totals and create ZIP")
        dump(dst/"sha256.json",walk(dst))
        package=r.private/ZIP
        create_zip(dst,package)
        dump(r.out/"delivery.json",dict(scope="controlled DEV only",business="NO_GO",release=False,
            version=VERSION,revision=2,files=len(walk(dst)),name=ZIP,size=package.stat().st_size,
            sha256=digest(package),index=digest(dst/"sha256.json"),page=digest(dst/NAME),
            research=STUDY_SHA,quality=Q_SHA))
        r.note("Sealed "+str(len(walk(dst)))+" members")


if __name__=="__main__":
    main()
