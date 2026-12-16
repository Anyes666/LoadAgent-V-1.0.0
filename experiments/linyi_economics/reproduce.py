"""Re-evaluate the original physical receipt before registering a new diagnostic."""
import json
import subprocess
import sys
from .archive import Run,via,check,digest,read,dump,FROZEN,REVIEW,INDEX


def run():
    with Run("repro","reproduce",["reproduce.py"],receipt=INDEX,timeout=600) as r:
        r.note("Verifying LY-VIA-1.0 source, proof, receipts and 10 exports")
        for k in ("verify_delivery.py","cash.py","crosscheck.py"):
            r.old(k)
        original=read(r.pin("signed",via.OUT/REVIEW/"acceptance.json",
              read(via.OUT/REVIEW/"manifest.json")["outputs"]["acceptance.json"],"previous extraction"))
        table=r.pin("previous_tables",via.ACCEPT/"checks/check_tables.py",
                    "6ceaf8809545ad38790887a74ee535d4d50376f8fcba7ce40bcf7e0d53817b77","independent export check")
        r.previous("data/30/carrier/LOCAL.json")
        values=[]
        for name,args in (("tables",[str(table),"."]),("detached",["verify_delivery.py"])):
            f=r.private/(name+".log")
            with f.open("xb") as log:
                subprocess.run([sys.executable,"-B","-I","-S","-X","utf8",*args],cwd=FROZEN,stdout=log,
                               stderr=subprocess.STDOUT,timeout=600,check=True)
            s=f.read_text(encoding="utf-8")
            values.append(json.loads(s if name=="tables" else s.strip().splitlines()[-1]))
        a,b=values
        check(original["index"]==a["archiveIndex"]==INDEX and a["verified"] and a["gain"]=="111.72"
              and a["unrecoverable"]=="-75.96" and a["rows"]==544
              and all(original[k]==v for k,v in b.items()) and b["business"]=="NO_GO","baseline")
        dump(r.out/"reproduced.json",dict(old=b,tables=a,release=False))
        r.note("Original ledger reproduced. No new observations.")


if __name__=="__main__":
    run()
