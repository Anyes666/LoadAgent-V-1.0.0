"""Re-check the ZIP with no runtime or installed packages, then drive its checked HTML."""
import json
import subprocess
import sys
from experiments.linyi_modes.acceptance import extract
from .archive import Run,check,read,digest,dump,parent,walk
from .delivery import ZIP,NAME,files,links
from .verify_delivery import inventory
from .browser import verify
from .lots import recalculated
from .bridge import check_ticket
from .sourcebook import entry


def reject_mutants(home):
    def reject(fn):
        try:
            fn()
        except (ValueError,AssertionError):
            return True
        raise ValueError("altered evidence accepted")
    data=home/"data"
    ticket=read(data/"history/EXT.json")
    bus=read(data/"history/buses.json")[0]
    i=bus["ids"][0]
    x=ticket[i]
    rate=read(data/"rate.json")
    p=next(q for q in read(data/"profiles.json") if q["id"]==x["base"])
    fees=read(data/"fees.json")[p["id"]]
    m=read(data/"model.json")
    t=m["templates"][m["stream"][i][1]%1399]
    check_ticket(x,i,p,rate)
    recalculated(ticket,bus,[i])
    entry(p,t,fees,rate)
    return dict(oneFen=reject(lambda: check_ticket(dict(x,price=x["price"]+1),i,p,rate)),
        oneSecond=reject(lambda: check_ticket(dict(x,limit=x["limit"]+1),i,p,rate)),
        duplicate=reject(lambda: recalculated(ticket,bus,[i,i])),
        falseRight=reject(lambda: entry(dict(p,actualIdentity="confirmed"),t,fees,rate)))


def check_research(here):
    research=here/"research"
    report=read(research/"evidence_manifest.json")
    check(report["files"] and len(report["files"])==report["file_count"],"empty study")
    for row in report["files"]:
        src=(research/row["path"]).resolve()
        check(src.is_relative_to(research.resolve()) and src.is_file() and digest(src)==row["sha256"],"study hash")


def run(package):
    with Run("acceptance","acceptance "+package,files(),package=package) as r:
        info=read(r.get(package,"package.json","package"))
        path=r.get(package,ZIP,"package")
        m=parent(package)[2]
        check(digest(path)==info["sha256"] and info["zipBytes"]==path.stat().st_size,"archive digest")
        expected={key[3:]:h for key,h in m["private_hashes"].items() if key.startswith("交付/")}
        check(expected["sha256.json"]==info["index"] and len(expected)==info["files"],"archive identity")
        here=r.private/"x"
        r.note("Unpacking physical copy and checking member digests")
        num=extract(path,here,expected)
        check(inventory(here)==num-1,"offline inventory")
        q=read(here/"receipts/quality.json")
        check(links(here)==q["links"],"portable links")
        check_research(here)
        args=[sys.executable,"-B","-I","-S","-X","utf8","verify_delivery.py"]
        r.note("Detached Python, standard library only, replaying the sealed evidence")
        log=r.private/"verify.log"
        with log.open("xb") as output:
            subprocess.run(args,cwd=here,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=600)
        result=json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        check(result["technical"]=="PASS" and result["business"]=="NO_GO" and
              not result["production"] and not result["optimization"] and
              all(q[k]==result[k] for k in ("tickets","ledger","groups","trials","verified","better",
                                             "tables","tableRows","windows","definitionChecks","changeFen")),
              "mismatched portable audit")
        bad=reject_mutants(here)
        r.note("Checking the extracted offline UI and its downloads")
        site=verify(here/NAME,read(here/"data/feed.json"),r.private,True)
        check(site["sha"]==read(here/"receipts/browser.json")["sha"] and not site["externalRequests"],"browser receipt")
        check(walk(here)==expected,"modified extraction")
        receipt=dict(**result,sha256=info["sha256"],index=info["index"],files=num,
            zipBytes=info["zipBytes"],version=info["version"],quality=info["quality"],package=package,
            tests=q["passed"],subtests=q["subtests"],site=site,adverse=bad,
            independentData=False,holdout=False,dispatch=False,command="python "+" ".join(args[1:]))
        dump(r.out/"acceptance.json",receipt)
        r.note("Technical PASS / business NO_GO, offline evidence accepted")


if __name__=="__main__":
    run(sys.argv[1])
