"""Physical ZIP check, isolated Python replay, mutated copies and a disconnected file browser."""
from copy import deepcopy
import json
import subprocess
import sys
from experiments.linyi_modes.acceptance import extract
from .archive import ROOT,Run,check,dump,read,digest,parent
from .delivery import ZIP,NAME,files,links
from .verify_release import inventory,embedded
from .browser import check_site
from .cash import stream_check
from .layouts import lines_for
from .witness import audit


def negative_copy(here):
    def reject(fn):
        try:
            fn()
        except ValueError as e:
            return str(e)
        raise ValueError("mutant not rejected")
    def data(k):
        return read(here/"data"/(k+".json"))
    ps,model=data("profiles"),data("model")
    rows=read(here/"detail/tickets.json")
    ext,local,buses,rate=[data(k) for k in ("history/EXT","history/LOCAL","history/local_buses","rate")]
    def verify(updates):
        a=[dict(local[0],**updates),*local[1:]]
        return stream_check(ps,model,rows,ext,a,buses,rate)
    verify({})
    results={}
    for key,n in (("price",1),("limit",1),("net",1)):
        results[key]=reject(lambda:verify({key:local[0][key]+n}))
    results["falseApproval"]=reject(lambda:verify({"safetyCertified":True}))
    drivers=sorted([v for v in data("CONT_vehicles")["templates"] if v["source"]=="CONTRACT"],key=lambda t:t["mm"][0])
    p=read(here/"detail/P.json")[3]
    lines=lines_for(data("lots")[0]["lot"]["ids"],ps,model,rows)
    mode=read(here/"source/experiments/linyi_loading_rules/design.json")["scenarios"][1]
    def review(log):
        return audit(lines,mode,drivers[3],p["geom"],log)
    need=p["positions"]
    check(review(need)==p["pieces"],"intact witness")
    for k,v in (("x",2),("y",3),("z",4),("g",8)):
        log=deepcopy(need)
        log[0][v]+=1
        results[k]=reject(lambda:review(log))
    results["repeated"]=reject(lambda:review([need[0],*need]))
    results["missing"]=reject(lambda:review(need[:-1]))
    return results


def run(package):
    with Run("acceptance","acceptance "+package,files()+[ROOT/"experiments/linyi_modes/acceptance.py"],
             package=package,detached=True,offline=True) as r:
        path=r.get(package,ZIP,"package")
        archive=read(r.get(package,"package.json"))
        check(archive["sha256"]==digest(path) and archive["zipBytes"]==path.stat().st_size,"archive")
        manifest=parent(package)[2]
        expected={k[3:]:v for k,v in manifest["private_hashes"].items() if k.startswith("交付/")}
        check(len(expected)==archive["files"] and expected["sha256.json"]==archive["index"],"index")
        here=r.private/"x"
        r.note("Validating the actual ZIP and an extracted copy")
        num=extract(path,here,expected)
        check(inventory(here)==num-1,"extracted inventory")
        q=read(here/"receipts/quality.json")
        check(q["links"]==links(here),"documentation")
        r.note("Recomputing from the extracted copy using Python in isolated mode")
        log=r.private/"verify.log"
        with log.open("xb") as out:
            subprocess.run([sys.executable,"-B","-I","-S","-X","utf8","verify_release.py"],check=True,
                           cwd=here,stdout=out,stderr=subprocess.STDOUT,timeout=600)
        detached=json.loads(log.read_text(encoding="utf8"))
        check(detached["technical"]=="PASS" and detached["business"]=="NO_GO" and
              detached["verifiedFiles"]==num-1 and detached["csvRows"]==q["csvRows"],"detached replay")
        r.note("Checking deliberate changes to money, time, consent, units and coordinates")
        negative=negative_copy(here)
        check(len(negative)==10 and all(negative.values()),"mutant audit")
        r.note("Reopening the extracted offline file")
        app=check_site(here/NAME,embedded(here/NAME),r.private,True)
        check(app["sha"]==q["sha256"] and inventory(here)==num-1,"same delivery")
        out=dict(package=package,sha256=archive["sha256"],page=app["sha"],members=num,negative=negative,
             browser=app,detached=detached,technical="PASS",business="NO_GO",dispatch=False,optimization=False)
        dump(r.out/"accepted.json",out)
        r.note("PASS on extracted artifacts, no approval for business release")


if __name__=="__main__":
    run(sys.argv[1])
