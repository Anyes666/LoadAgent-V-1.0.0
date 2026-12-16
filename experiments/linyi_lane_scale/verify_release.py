"""Standalone replay with Python 3.10+. No workbench, network, browser or third party packages."""
from pathlib import Path
import base64
import gzip
import hashlib
import importlib
import importlib.util
import json
import re
import sys

HOME=Path(__file__).resolve().parent
VIEW="临沂自主组车核查.html"


def require(test,message):
    if not test:
        raise ValueError(message)


def unique(pairs):
    v={}
    for k,x in pairs:
        require(k not in v,"duplicate JSON key")
        v[k]=x
    return v


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def equal(got,ref,label):
    def canonical(x):
        normalized=json.loads(json.dumps(x,ensure_ascii=False,allow_nan=False))
        return json.dumps(normalized,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    require(canonical(got)==canonical(ref),"mismatch "+label)


def audit(root):
    # Bind the outer index to the archive hash recorded separately by the operator.
    require(root.is_dir() and not root.is_symlink(),"expected release folder")
    files={}
    for path in root.rglob("*"):
        require(not path.is_symlink() and path.resolve().is_relative_to(root.resolve()),"unsafe path")
        if path.is_file() and path!=root/"sha256.json":
            files[path.relative_to(root).as_posix()]=sha(path.read_bytes())
    expected=read(root/"sha256.json")
    require(files and files==expected,"changed, extra or missing release payload")
    require(len({k.casefold() for k in files})==len(files),"duplicate portable name")
    return files


def embedded(html):
    src=html.read_text("utf8")
    hits=re.findall(r'<script id="bundle" type="application/octet-stream" data-sha="([0-9a-f]{64})">([A-Za-z0-9+/=]+)</script>',src)
    require(len(hits)==1,"ambiguous HTML payload")
    expected,content=hits[0]
    raw=gzip.decompress(base64.b64decode(content,validate=True))
    require(sha(raw)==expected,"bad HTML data digest")
    return json.loads(raw.decode("utf8"),object_pairs_hook=unique),expected


def loader(root):
    package=root/"source/experiments/linyi_lane_scale"
    name="sealed_linyi_scale"
    spec=importlib.util.spec_from_file_location(name,package/"__init__.py",
                                                submodule_search_locations=[str(package)])
    mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod
    spec.loader.exec_module(mod)
    return lambda key:importlib.import_module(name+"."+key)


def replay(root):
    files=audit(root)
    get=loader(root)
    d=get("inputs").sources(root=root)
    a={}
    def record(names,items):
        for name,item in zip(names.split(),items,strict=True):
            equal(item,read(root/"computed"/(name+".json")),name)
            a[name]=item
    record("census daily",get("census").compute(d))
    record("ledger reserved visits",get("settle").compute(d))
    record("capacity",[get("proof").compute(d,a["census"])])
    record("screens remaining",get("intervals").compute(d,a["capacity"]))
    resources=[a[k] for k in ("capacity","screens","remaining")]
    book=[a[k] for k in ("ledger","reserved","visits")]
    record("integral cuts",get("integral").residual(d,*resources))
    record("finance",[get("diagnosis").finance(d,*book)])
    record("parity",[get("parity").pricing(d,*book,a["census"])])
    record("proof",[get("witness").verify(d,*resources,a["integral"],a["cuts"])])
    writer=get("exports")
    require(set(writer.RESULTS)==set(a),"result coverage")
    feed=writer.reports(d,a)
    equal(feed["joint"],read(root/"computed/coupled.json"),"joint fee")
    require(set(p.stem for p in (root/"computed").iterdir())==set(a)|{"coupled"},"extra results")
    require(feed["release"] is False and feed["optimization"] is False and feed["revision"]==2,
            "research gate")
    data,h=embedded(root/VIEW)
    equal(data,feed,"UI data")
    build=read(root/"runs/build.json")
    require(build["payload"]==h and build["sha256"]==files[VIEW],"wrong UI")
    sections={"tables":feed["exports"],"figures":get("charts").figures(feed)}
    for k,values in sections.items():
        require(set(p.name for p in (root/k).iterdir())==set(values),"extra "+k)
        for name,s in values.items():
            require((root/k/name).read_bytes()==s.encode("utf8"),"changed "+name)
    require(len(feed["exports"])==26 and sum(feed["counts"].values())==10487 and
            len(sections["figures"])==4,"report sizes")
    # These are distribution checks, not dispatch or operating approval.
    ag=a["ledger"]["totals"]
    limits=feed["joint"]["conditions"]
    bound=a["proof"]
    require(bound["strict"]["gap"]>0 and bound["legacyTight"]["remaining"]==0
            and a["integral"]["wholeRemaining"]==0 and ag["actualProfitFen"] is None
            and ag["verifiedSupply"] is None and a["parity"]["actualDecision"] is None,
            "result boundary")
    require(files==audit(root),"changed during replay")
    return dict(technical="PASS",business="NO_GO",release=False,optimization=False,heldout=False,
        indexed=len(files),inputFiles=len(read(root/"lock.json")["sources"]),
        resultFiles=len(a)+1,templates=len(d["profiles"]),flow=ag["localTickets"],
        strict=a["census"]["flows"]["S1"],strictMarginCapFen=bound["strict"]["marginCap"],
        priorWindows=bound["legacyTight"]["windows"],remaining=a["integral"]["wholeRemaining"],
        accountingFen=ag["profitFen"],fixedShort=ag["fixedShort"],conditional=ag["conditionalTickets"],
        slotRateMaxFen=limits["local"]["maximumRateFenPerBillableTonne"],
        combinedRateMaxFen=limits["combined"]["maximumRateFenPerBillableTonne"],
        uniformRatesFen=[x["rate"] for x in limits["targets"]],ownCashFen=a["parity"]["cashCost"],
        fullRefundFen=a["reserved"]["prior"]["frozen"],zeroRefundFen=a["reserved"]["prior"]["zero"],
        tables=len(feed["exports"]),csvRows=sum(feed["counts"].values()),charts=len(sections["figures"]),
        payload=h,page=files[VIEW])


if __name__=="__main__":
    sys.dont_write_bytecode=True
    print(json.dumps(replay(HOME),ensure_ascii=False,indent=2,allow_nan=False))
