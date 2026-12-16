"""Attach a bounded algebra check to the existing LY-ECO acceptance evidence."""
import json
import subprocess
import sys
from .archive import Run, ROOT, HERE, CONTROL, check, read, digest, dump
from .capacity_limit import KEYS, INDEX, csv_bytes

PK = "RUN_20261216_020021_package"
AC = "RUN_20261216_020038_acceptance"
TEST = ROOT/"tests/test_linyi_economics_capacity.py"
PK_SHA = "5c86b011b1068517a0f056b8e44b31fcdf8fb2eca3ba4b6fdf4077a07e6830c5"
AC_SHA = "738557c82da3349961554f11ef5fa84b8fbd47bd9a6fba9ebbe9df671cd790bb"


def run():
    with Run("capacity","capacity",["capacity_note.md","capacity.py","capacity_limit.py",TEST],
             package=PK,acceptance=AC,scope="Existing 24 points, two scopes, five trucks, original three window lists",
             assessment="post hoc only",timeout=600) as r:
        r.seal(AC,AC_SHA)
        r.seal(PK,PK_SHA)
        result=read(r.get(AC,"acceptance.json","acceptance"))
        check(result["package"]==PK and result["index"]==INDEX and result["technical"]=="PASS"
              and result["business"]=="NO_GO","acceptance mismatch")
        r.note("Confirming the accepted copies and dimensions")
        for tag,path in ((PK,"交付"),(AC,"x")):
            for entry in ["sha256.json",*KEYS]:
                check(digest(r.get(tag,path+"/"+entry))==
                      (INDEX if entry=="sha256.json" else read(CONTROL/tag/path/"sha256.json")[entry]),"copy")
        test_log=r.private/"test.log"
        with test_log.open("xb") as output:
            subprocess.run([sys.executable,"-B","-X","utf8","-m","pytest","-p","no:cacheprovider","-q",
                            str(TEST.relative_to(ROOT))],stdout=output,stderr=subprocess.STDOUT,cwd=ROOT,
                           timeout=120,check=True)
        check("7 passed" in test_log.read_text(encoding="utf-8"),"capacity checks")
        values=[]
        for key,tag,path in (("delivery",PK,"交付"),("archive",AC,"x")):
            r.note("Recomputing bounds in isolated Python for "+key)
            target=r.private/(key+".log")
            with target.open("xb") as output:
                subprocess.run([sys.executable,"-B","-I","-S","-X","utf8",str(HERE/"capacity_limit.py"),"."],
                      cwd=CONTROL/tag/path,stdout=output,stderr=subprocess.STDOUT,timeout=600,check=True)
            values.append(json.loads(target.read_text(encoding="utf-8")))
        check(values[0]==values[1] and values[0]["source"]==INDEX, "physical copy mismatch")
        csvfile=r.out/"capacity.csv"
        with csvfile.open("xb") as f:
            f.write(csv_bytes(values[0]))
        check(digest(csvfile)==values[0]["sha256"],"CSV confirmation")
        dump(r.out/"capacity.json",values[0])
        r.note("240 rows and all three retained window lists. No dispatch or optimization")


if __name__=="__main__":
    run()
