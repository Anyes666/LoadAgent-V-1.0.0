"""Seal the checked local delivery, approved aggregates and the research record in one archive."""
import hashlib
import sys
from zipfile import ZipFile,ZIP_DEFLATED
from .archive import Run,RECEIPT,STUDY,check,read,digest,dump,walk,parent
from .delivery import PACKAGE
from .verify_delivery import verify

ZIP="LoadAgent_临沂经营场景校准_LY-CAL-1.0.zip"


def sign(name):
    receipt=RECEIPT/"验收报告.md"
    ok=RECEIPT/"check"/"study_validation.json"
    pub=[receipt,ok,*[p for p in STUDY.rglob("*") if p.is_file()]]
    with Run("acceptance","acceptance "+name,["acceptance.py","verify_delivery.py","delivery.py",
             "release.json",*pub],package=name,privacy="CONTROLLED ZIP",business="NO_GO") as r:
        p,v,m=parent(name,"package",True)
        r.pin("package",p/"manifest.json",origin="sealed package")
        index=read(p/"package.json")
        root=v/PACKAGE
        check(index["business"]=="NO_GO" and index["index"]==digest(root/"sha256.json") and
              read(STUDY/"run_contract.json")["status"]=="NO_GO" and
              read(ok)["exit"]==0 and read(ok)["manifest"]==digest(STUDY/"evidence_manifest.json"),
              "acceptance status")
        r.note("Reconfirm controlled directory and write the archive")
        proof=verify(root)
        check(all(index[k]==value for k,value in proof.items()),"recalculation mismatch")
        sources={"临沂经营场景校准/"+k:root/k for k in walk(root)}
        for f in pub:
            sources["临沂经营场景校准/验收记录/"+f.relative_to(RECEIPT).as_posix()]=f
        target=r.private/ZIP
        with ZipFile(target,"x",compression=ZIP_DEFLATED,compresslevel=6,allowZip64=True) as archive:
            for key,src in sorted(sources.items()):
                archive.write(src,key)
        r.note("Re-read every archived byte and compare SHA-256 with source")
        with ZipFile(target,"r") as z:
            info=z.infolist()
            check(len(info)==len(sources) and set(z.namelist())==set(sources),"zip structure")
            for entry in info:
                h=hashlib.sha256()
                with z.open(entry) as f:
                    for block in iter(lambda:f.read(1024*1024),b""):
                        h.update(block)
                check(h.hexdigest()==digest(sources[entry.filename]),"bad zip member")
        receipt_data=dict(package=name,receipt=digest(receipt),sha256=digest(target),
             bytes=target.stat().st_size,entries=len(sources),archiveVerification="PASS",
             verification=proof,studyValidation="PASS",business="NO_GO",release=False)
        dump(r.out/"acceptance.json",receipt_data)
        dump(r.private/"校验.json",receipt_data)

if __name__=="__main__":
    sign(sys.argv[1])
