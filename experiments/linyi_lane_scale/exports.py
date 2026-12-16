"""Bind summaries handed to the offline UI to the same records as the tables."""
import csv
from io import StringIO
from .archive import ROOT,Run,check,read,dump,digest,VERSION
from .inputs import sources
from .settle import CE,upstream
from .unlimited import LE,tests
from .windows import UC
from .finish import CL
from .market import IN
from .recheck import MK,prior
from .tables import rows_for_tables,POOLS
from . import coupled

JT="RUN_20261216_102055_joint"
J_SHA="ee017b3c0c4484ab9d38b4c39e98ed4100c501d961fb1fe78438b3dd215c13d2"

WI="RUN_20261216_095856_witness"
W_SHA="84b7cf7a9d46522b82e390999050ba56e65043cfed79a98f06f607e4a1e39255"

RESULTS={
    "census":CE,"daily":CE,"ledger":LE,"reserved":LE,"visits":LE,
    "capacity":UC,"screens":CL,"remaining":CL,"integral":IN,"cuts":IN,
    "finance":IN,"parity":MK,"proof":WI,
}


def dependency(r):
    prior(r)
    upstream(r,WI,W_SHA,"witness",["witness.py","recheck.py"])


def collect(r):
    dependency(r)
    return {k:read(r.get(tag,k+".json")) for k,tag in RESULTS.items()}


def reports(d,values):
    vehicles=[v for v in d["CONT_vehicles"]["templates"] if v["source"]=="CONTRACT"]
    local=dict(network=d["network"],vehicles=vehicles,rate=d["rate"],**values)
    content=dict(rows_for_tables(local))
    check(len(content)==24,"main table count")
    joint=coupled.compute(d,values)
    for i,(name,body) in enumerate(coupled.export(joint).items(),25):
        content[str(i)+name[1:]]=body
    check(len(content)==26,"table count")
    rows={}
    for i,(name,s) in enumerate(content.items(),1):
        scan=list(csv.reader(StringIO(s.lstrip("\ufeff"))))
        check(name.startswith(f"{i:02d}_") and len(scan)>1 and
              all(len(r)==len(scan[0]) for r in scan),"csv controls")
        rows[name]=len(scan)-1
    data=dict(version=VERSION,revision=2,joint=joint,release=False,optimization=False,
        network=d["network"],vehicles=vehicles,pools=POOLS,tariffs=values["census"]["tariffs"],
        locations=values["census"]["locations"],matrix=values["census"]["matrix"],
        capacity=values["capacity"]["rows"],screens=values["screens"]["rows"],
        daily=values["daily"],integral=values["integral"],ledger=values["ledger"],
        finance=values["finance"],reserved=values["reserved"],parity=values["parity"],
        proof=values["proof"],exports=content,counts=rows)
    check(data["proof"]["legacyTight"]["remaining"]==0 and
          data["integral"]["wholeRemaining"]==0,"unresolved earlier check")
    return data


def main():
    w=ROOT/"tests/test_linyi_lane_scale_witness.py"
    with Run("tables","exports",extra=[w],publication="local only") as r:
        tests(r,w.name)
        upstream(r,JT,J_SHA,"joint",["coupled.py","coupled.md"])
        data=reports(sources(r),collect(r))
        check(data["joint"]==read(r.get(JT,"coupled.json")),"post hoc result changed")
        for k,s in coupled.export(data["joint"]).items():
            check(r.get(JT,k).read_bytes()==s.encode("utf8"),"supplement changed")
        for name,s in data["exports"].items():
            dest=r.private/"tables"/name
            dest.parent.mkdir(exist_ok=True)
            with dest.open("xb") as f:
                f.write(s.encode("utf8"))
        dump(r.private/"feed.json",data,True)
        dump(r.out/"tablebook.json",dict(rows=data["counts"],total=sum(data["counts"].values()),
                                          feed=digest(r.private/"feed.json")))
        r.note("All tables parsed; combined rows "+str(sum(data["counts"].values())))


if __name__=="__main__":
    main()
