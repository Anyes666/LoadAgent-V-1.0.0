"""Read only sealed records; verify every job and state, then compute the enterprise evidence tables."""
import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import openpyxl

from .batch import HERE, ROOT, Trial, FIT, check, read, dump, digest
from .prepare import clock
from . import accounting, oracle, ple, whole, road


def check_cohort(payload, rows):
    index={r["ticket"]:r for r in rows}
    check(len(index)==len(rows)==len(payload["tickets"])==1399,"universe")
    same=0
    collected=set()
    keys=(("pieces","pieces"),("weightG","weight_g"),("declaredMm3","declared_mm3"),("route","route"),
          ("flags","flags"),("stop","stop"),("lane","lane"),("hint","hint"))
    for record in payload["tickets"]:
        check(record["id"] not in collected and record["id"] in index,"cohort identity")
        r=index[record["id"]]
        same+=r["same_department"]
        collected.add(record["id"])
        check(all(record[x]==r[y] for x,y in keys),"quantity or route drift")
        check(record["scans"]==[clock(v) for v in r["estimated_times"]],"clock drift")
        check(r["ticket_one_vehicle"] and not r["release"] and not r["actual"]["actual_scan"],"source status")
        if record["kind"]!="HOLD":
            check(not r["flags"] and ((record["kind"]=="AUTO" and r["narrow"] and r["check"]["nominal_pack"])
                  or (record["kind"]=="FORM" and r["route"]=="FORM")),"inadmissible route")
        pos=1
        for u in record["units"]:
            check(u["first"]==pos and u["last"]-pos+1==u["pieces"],"piece lineage")
            pos=u["last"]+1
        if record["units"]:
            check(pos==1+r["pieces"],"partial ticket")
    check(collected==set(index) and same==829,"site and identity")
    return dict(population=len(index),source_match=len(collected),same_department=same,
                stop_only=len(index)-same,case_clock_values=len(index)*3)


def quote_coverage(t):
    # Test the feasibility of pricing a 9.6m scenario from the two registration files.
    hashes=read(FIT/"manifest.json")["data_hash"]
    c=Counter(rows=0,empty=0,matching=0,fees=0,matchingFees=0)
    for f in road._source_files(t.pin,hashes):
        wb=openpyxl.load_workbook(f,read_only=True,data_only=True)
        try:
            iterator=wb.worksheets[0].values
            head=next(iterator)
            key,ln,fee=[head.index(f) for f in ("发车批次","车长","车费合计")]
            for row in iterator:
                if not str(row[key] or "").strip():continue
                value=str(row[ln] or "").replace("米","").strip()
                amount=str(row[fee] if row[fee] is not None else "").strip()
                try:
                    eligible=bool(value) and Decimal(value)==Decimal("9.6")
                    positive=bool(amount) and Decimal(amount)>0
                except InvalidOperation as exc:
                    raise ValueError("unrecognised vehicle field") from exc
                c.update(rows=1,empty=int(not value),matching=int(eligible),fees=int(positive),
                         matchingFees=int(eligible and positive))
        finally:
            wb.close()
    check(c["rows"]==95 and c["matching"]==0,"unexpected vehicle pricing evidence")
    return c


def comparison(accounts):
    out={}
    for a,b in (("LEGACY","BOX"),("BOX","BASE"),("BASE","ONE"),("BASE","C202"),("BASE","C303")):
        l,r=accounts[a],accounts[b]
        i={k for k,v in l["orders"].items() if v["dwellS"] is not None}
        j={k for k,v in r["orders"].items() if v["dwellS"] is not None}
        both=sorted(i&j)
        out[a+"_"+b]=dict(left=a,right=b,eligibleLeft=len(i),eligibleRight=len(j),added=len(j-i),lost=len(i-j),
            common=len(both),dwellDeltaS=accounting.sample(r["orders"][k]["dwellS"]-l["orders"][k]["dwellS"] for k in both),
            commonLateLeft=sum(l["orders"][k]["overdueS"]>0 for k in both),
            commonLateRight=sum(r["orders"][k]["overdueS"]>0 for k in both))
    return out


def verified(t,run,old=False):
    _,d,m=t.upstream(run)
    check(m["mode"]=="whole","whole warehouse batch required")
    native=d/m["native"]
    parent,private,pm=t.upstream(m["parent_run"],["payload.json","money.json","roads.json","summary.json"])
    for f in ("result.json","clock.json","complete.txt","engine.json"):
        t.pin(run+"/"+f,native/f,m["private_hashes"][m["native"]+"/"+f],"PLE native receipt")
    model=t.pin(run+"/model",d/m["model"],m["model_sha256"],"controlled PLE project")
    cfg=read(t.pin(run+"/config",parent/"config.json",pm["config_hash"],"engineering assumptions"))
    data=read(private/"payload.json")
    amounts=read(private/"money.json");roads=read(private/"roads.json")
    check(whole.raw_hash(data)==m["embedded_sha256"],"embedded source")
    check(data["params"]==m["effective_parameters"],"effective parameters")
    fingerprint,ids=ple._embedded(model)
    check(fingerprint==m["embedded_sha256"],"independent extraction")
    ple._verify(native,fingerprint,ids)
    result=read(native/"result.json")
    clocks=read(native/"clock.json")
    check(list(result)==ids and len(ids)==6,"coverage")
    reports={}; accounts={}
    for s in data["scenarios"]:
        k=s["id"]
        t.m["stage"]="independent ledger "+k
        reports[k]=oracle.verify(data,s,result[k],clocks[k])
        accounts[k]=accounting.account(data,s,result[k],cfg,amounts,roads)
    check(set(amounts)=={x["id"] for x in data["tickets"]},"financial join")
    return data, result, reports, accounts, cfg


def audit(t, current, baseline):
    data, rows, reports, values, cfg=verified(t,current)
    original,_=t.base_data()
    coverage=check_cohort(data,original)
    check(cfg==read(HERE/"scenario.json"),"current configuration")
    t.m["stage"]="commercial and clock evidence"
    proof=quote_coverage(t)
    results={k:z["summary"] for k,z in values.items()}
    side={}
    issue_changes=[]
    if baseline:
        older, oldrows, oldreports, oldvalues, oldcfg=verified(t,baseline,True)
        check(data["scenarios"]==older["scenarios"],"scenario policy differences")
        t.m["stage"]="explain every changed input"
        screens=[]
        for source in (baseline,current):
            ledger=read(t.inputs[source])
            ref=ledger["parent_run"]
            rec=read(t.inputs[ref])
            path=ROOT.parent/rec["private_output"]/"fixture_profiles.json"
            screens.append(read(t.pin(source+"_profiles",path,rec["private_hashes"][path.name])))
        for x,y in zip(data["tickets"],older["tickets"],strict=True):
            if x.get("issues")!=y.get("issues"):
                # Compare the complete old/new screen: a previously blocked oversized ticket
                # may additionally lose the longest vehicle under larger end clearance.
                v,w=(book[x["id"]]["base"]["screen"] for book in screens)
                check(x["kind"]==y["kind"]=="HOLD" and x["reason"]==y["reason"]=="FORM_LIMIT"
                      and set(x["issues"])==set(y["issues"])|{"NO_VEHICLE_SCREEN"}
                      and set(y["issues"])=={"SLOTS","ROW_LENGTH"} and v["unit_count"]==w["unit_count"]>7
                      and w["row_length_mm"]-v["row_length_mm"]==2*(data["params"]["truck"]["endMm"]-
                         older["params"]["truck"]["endMm"]) and v["row_length_mm"]<=17500<w["row_length_mm"]
                      and v["vehicle_reasons"]["17.5米"]==[] and w["vehicle_reasons"]["17.5米"]==["ROW_LENGTH"]
                      and all(v["vehicle_reasons"][k]==w["vehicle_reasons"][k] for k in v["vehicle_reasons"]
                              if k!="17.5米"),"unexplained screen change")
                issue_changes.append(dict(kind=x["hint"],units=v["unit_count"],previousMm=v["row_length_mm"],
                    revisedMm=w["row_length_mm"],nominalVehicleMm=17500,disposition="HOLD_IN_BOTH"))
            check({k:v for k,v in x.items() if k not in ("units","issues")}==
                  {k:v for k,v in y.items() if k not in ("units","issues")},"cohort recategorization")
            for a,b in zip(x["units"],y["units"],strict=True):
                check({k:v for k,v in a.items() if k!="times"}=={k:v for k,v in b.items() if k!="times"},
                      "changed packaging or mass")
                check(all(a["times"][s]==v for s,v in b["times"].items() if s!="LOAD"),"unplanned timing differences")
        for k,a in results.items():
            old=oldvalues[k]["summary"]
            side[k]={field:[old[field],a[field]] for field in
                     ("trips","timely","late","lastExit","outsideWaitCount","upperBoundMaxFen","humanS")}
            side[k]["oldVerified"]=oldreports[k]["status"]
            side[k]["changedExitTickets"]=sum(x["exit"]!=y["exit"] for x,y in zip(rows[k]["orders"],
                                                                            oldrows[k]["orders"],strict=True))
    dump(t.out/"verification.json",dict(scenarios=reports,cohort=coverage,priceCoverage=proof,changes=side,
         changed_screen_flags=issue_changes,versions=[baseline,current],parameterVersion=cfg["parametersVersion"]))
    dump(t.out/"summary.json",dict(scenarios=results,pairs=comparison(values),source=current))
    dump(t.out/"resources.json",{k:d["resources"] for k,d in values.items()})
    dump(t.private/"accounting.json",values,True)
    small={k:(v["timely"],v["late"],v["held"]["n"],v["trips"]) for k,v in results.items()}
    print("timely / late / held / trips",small,flush=True)


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("run")
    a.add_argument("--first")
    ns=a.parse_args()
    src=[HERE/(p+".py") for p in ("audit","accounting","oracle","whole","road","money","ple","prepare","carriers")]
    src+=[HERE/"scenario.json",HERE/"carriers.json",HERE/"contract.md",ROOT/"tests/test_linyi_warehouse_oracle.py",
          HERE.parent/"linyi_mech/supply.py",HERE.parent/"linyi_v21/cargo.py",HERE.parent/"linyi_v21/resources.py"]
    with Trial("verify","audit "+ns.run+(" --first "+ns.first if ns.first else ""),
               dict(native=ns.run,control=ns.first,seeds=[101,202,303],fleet="9.6米"),src) as task:
        task.m["environment"]["openpyxl"]=openpyxl.__version__
        audit(task,ns.run,ns.first)
