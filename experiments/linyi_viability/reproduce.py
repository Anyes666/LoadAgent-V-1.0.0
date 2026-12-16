"""Re-evaluate the original physical receipt before registering a new diagnostic."""
import json
import subprocess
import sys
from .archive import Run,own,check,digest,read,dump,FROZEN,REVIEW,INDEX


def run():
    with Run("repro","reproduce",["reproduce.py"],receipt=INDEX,timeout=600) as r:
        r.note("Verifying LY-OWN-1.0 source, proof, receipts and 14 exports")
        for k in ("verify_delivery.py","sweep.py","verify_cash.py"):
            r.old(k)
        original=read(r.pin("signed",own.OUT/REVIEW/"acceptance.json",
              read(own.OUT/REVIEW/"manifest.json")["outputs"]["acceptance.json"],"previous extraction"))
        table=r.pin("previous_tables",own.ACCEPT/"checks/check_tables.py",
                    "dd4bf5d3f3bcc4e32c948e98a1bfdd67eac6736951bb4fd9be0579a4335a54a9","independent export check")
        values=[]
        for name,args in (("tables",[str(table),"."]),("detached",["verify_delivery.py"])):
            f=r.private/(name+".log")
            with f.open("xb") as log:
                subprocess.run([sys.executable,"-B","-I","-S","-X","utf8",*args],cwd=FROZEN,stdout=log,
                               stderr=subprocess.STDOUT,timeout=600,check=True)
            s=f.read_text(encoding="utf-8")
            values.append(json.loads(s if name=="tables" else s.strip().splitlines()[-1]))
        a,b=values
        check(original["index"]==a["inventory"]==INDEX and a["result"]=="PASS" and a["gain_yuan"]=="-737.64"
              and all(original[k]==v for k,v in b.items()) and b["business"]=="NO_GO","baseline")
        dump(r.out/"reproduced.json",dict(old=b,tables=a,release=False))
        r.note("Original ledger reproduced. No new observations.")


if __name__=="__main__":
    run()
