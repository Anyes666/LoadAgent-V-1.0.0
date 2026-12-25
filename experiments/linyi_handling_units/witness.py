"""One retrospective, hand-constructed, single-layer placement. No search."""
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import json
import shutil
import traceback
import platform

from experiments.linyi_service import strip
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, sha
from experiments.linyi_single_lane.run import now, git, hashes
from experiments.linyi_single_lane.analysis import save
from .verify import audit

HERE=Path(__file__).resolve().parent
PARENT="RUN_20261216_205407_units"
PIN="7328401596c81e519250f543f00ff2e7cc055ea30740ecb5b3f56938bf4efe71"


def columns(q,ids):
    return [c for i in ids for c in q[i]["columns"]]


def manual(q,ids,vehicle):
    # No order identifiers in the template. Relative positions refer to a single
    # pre-identified local disagreement. All lengths are computed from the envelopes.
    cargo=[q[i] for i in ids]
    check(len(cargo)==16 and all(len(z["columns"])==z["pieces"] for z in cargo),"single level fixture")
    def select(*positions):
        return [c for j in positions for c in cargo[j]["columns"]]
    rods=select(0)
    panels=select(1)
    medium=select(2,3)
    small=select(4,5,7,8,10,11,14,15)
    wide=select(6)
    mixed=select(9,12)
    final=select(13)
    check(list(map(len,[rods,panels,medium,small,wide,mixed,final]))==[2,3,4,37,6,3,4],"example shape")
    gap=strip.GAP
    def length(col):
        return col["mm"][0]+gap
    def width(col):
        return col["mm"][1]+gap
    usable=vehicle["door_mm"][0]-gap
    side=width(panels[0])
    far=length(rods[0])
    placed=[]
    def row(x,left,right,items):
        size=sum(map(width,items))
        check(right-left>=size and items,"row width")
        y=left+(right-left-size)//2
        for c in items:
            placed.append([c["id"],x,y,0])
            y+=width(c)
        return x+max(map(length,items))
    row(0,side,usable,rods)
    x=row(0,0,side,panels[:1])
    x=row(x,0,side,panels[1:2])
    check(row(x,0,side,small[:2])<=far,"front clearance")
    x=row(far,usable-side,usable,panels[2:])
    pocket=far
    for offset in (2,4,6,8):
        pocket=row(pocket,0,usable-side,small[offset:offset+2])
    check(pocket<=x,"rear clearance")
    x=row(x,0,usable,medium)
    for j in range(10,len(small),4):
        x=row(x,0,usable,small[j:j+4])
    for group in [wide[:3],wide[3:],mixed,final]:
        x=row(x,0,usable,group)
    dx=(vehicle["mm"][0]-x+gap)//2
    dy=(vehicle["mm"][1]-vehicle["door_mm"][0])//2+gap
    for part in placed:
        part[1]+=dx
        part[2]+=dy
    # Entry at x=0, deepest first.
    return sorted(placed,key=lambda v:(-v[1],v[2]))


def geometric(q,trip,fleet):
    v=fleet[trip["vehicle"][0]]
    all_units=columns(q,trip["ids"])
    lookup={c["id"]:c for c in all_units}
    pos=trip["positions"]
    check(len(lookup)==len(all_units)==len(pos) and {p[0] for p in pos}==set(lookup),"position conservation")
    seq=[lookup[p[0]] for p in pos]
    check(strip.check_sweep(seq,v,pos),"sweep")
    cg=strip.projected(seq,v,pos)
    check(cg["centered"],"lateral or longitudinal offset")
    return cg


def adjust(q,trip,fleet,layout=None):
    v=fleet[trip["vehicle"][0]]
    cargo=columns(q,trip["ids"])
    check(all(q[i]["pieces"]==len(q[i]["columns"]) and q[i]["scan"]+1800<=trip["call"]
              for i in trip["ids"]),"unavailable at call or non-floor")
    if layout is None:
        plan=strip.pack(cargo,v)
        check(plan is not None,"remaining cargo")
        layout=strip.center_block(cargo,v,plan["placements"])
    trip["positions"]=layout
    meta=geometric(q,trip,fleet)
    entry={c["id"]:(i,c) for i in trip["ids"] for c in q[i]["columns"]}
    trip["lifts"]=[]
    for uid,x,y,z in layout:
        i,c=entry[uid]
        check(c["end"]==c["first"]+1 and c["grossG"]<=2000000,"lift")
        trip["lifts"].append([i,c["first"],c["first"],x,y,z,c["grossG"]])
    trip["exit"]=trip["dock"]+415+30*len(layout)
    trip["free"]=trip["exit"]+172800
    trip["cost"]["work"]=trip["exit"]-trip["dock"]+90
    trip["cost"]["freight_wait"]=sum((trip["call"]-1800-q[i]["scan"]+17)//18 for i in trip["ids"])
    return meta


def ledger(q,trips,held,fleet):
    released={}
    free={}
    last=0
    bill=Counter()
    for t in trips:
        v=fleet[t["vehicle"][0]]
        key=tuple(t["vehicle"])
        check(t["call"]>=free.get(key,0) and t["dock"]>=last,"time conflict")
        check(t["arrival"]==t["call"]+1800 and t["dock"]==max(last,t["arrival"]+45),"dock")
        check(t["exit"]==t["dock"]+415+30*len(t["lifts"]) and t["free"]==t["exit"]+172800,"time")
        check(sorted((l[0],l[2]) for l in t["lifts"])==sorted((i,j) for i in t["ids"] for j in range(q[i]["pieces"])),"unit retention")
        geometric(q,t,fleet)
        waiting=0
        for i in t["ids"]:
            check(i not in released and t["call"]>=q[i]["scan"]+1800,"lost, duplicate or unavailable")
            released[i]=t["exit"]
            waiting+=-(-(t["call"]-1800-q[i]["scan"])*200//3600)
        check(t["cost"]==dict(transport=v["cost_fen"],vehicle_wait=-(-(t["dock"]-t["arrival"])*6000//3600),
                              freight_wait=waiting,work=505+30*len(t["lifts"])),"ledger")
        bill.update(t["cost"])
        last=t["exit"]
        free[key]=t["free"]
    check(list(released)==[i for i in range(len(q)) if i not in held],"bill conservation and sequence")
    return released,bill


def certificate(data,fleet):
    q=data["goods"]
    old=data["trace"]["trips"]
    held=data["trace"]["unresolved"]
    trips=deepcopy(old)
    left,right=trips[11:13]
    check(left["call"]==460800 and right["call"]==604800,"case time")
    check(len(left["ids"])==6 and len(right["ids"])==13,"case split")
    head=columns(q,left["ids"]+right["ids"][:1])
    check(strip.pack(head,fleet[1]) is None,"first rejection")
    moved=right["ids"][:10]
    left["ids"]+=moved
    right["ids"]=right["ids"][10:]
    cg1=adjust(q,left,fleet,manual(q,left["ids"],fleet[1]))
    cg2=adjust(q,right,fleet)
    before,c0=ledger(q,old,held,fleet)
    after,c1=ledger(q,trips,held,fleet)
    check(all(t["call"]==r["call"] and t["vehicle"]==r["vehicle"] for t,r in zip(trips,old,strict=True)),
          "changed appointments")
    check(all(t==r for j,(t,r) in enumerate(zip(trips,old,strict=True)) if j not in (11,12)),"other trips")
    on=lambda r:{i for i,exit_time in r.items() if exit_time<=q[i]["scan"]+172800}
    return dict(cg=[cg1,cg2],move_tickets=len(moved),move_pieces=sum(q[i]["pieces"] for i in moved),
                first_grams=sum(q[i]["grams"] for i in left["ids"]),
                saved=len(on(after)-on(before)),lost=len(on(before)-on(after)),
                first_max_age=max(after[i]-q[i]["scan"] for i in left["ids"]),
                worst_delay_shift=max(after[i]-before[i] for i in before),
                original_late=len(before)-len(on(before)),held=len(held),
                timely=len(on(after)),late=len(after)-len(on(after)),trips=len(trips),
                delta_fen={k:c1[k]-c0[k] for k in c0},
                events=[[t["call"],t["exit"],len(t["ids"]),len(t["lifts"])] for t in [*old[11:13],left,right]],
                posthoc=True,formal_optimization=False,release=False),trips


def main():
    start=now()
    rid=start.strftime("RUN_%Y%m%d_%H%M%S_witness")
    parent=ROOT/"artifacts/linyi_handling_units"/PARENT
    dest=parent.parent/rid
    tmp=PRIVATE/"LoadAgent_单专线装载单位_DEV"/rid
    m=dict(run_id=rid,started_at=start.isoformat(),mode="POSTHOC_LAYOUT_WITNESS",status="PARTIAL",
           git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),stage="prepare",
           parent=PARENT,parent_hash=PIN,algorithm_version="HU-1.manual",random_seed=None,
           solver="one explicit fixture, no solver",business_rules="D2, booked trucks and clocks fixed",
           command="python -B -S -X utf8 -m experiments.linyi_handling_units.witness",cwd=str(ROOT),
           environment=dict(python=platform.python_version(),os=platform.platform(),deps="stdlib"),
           private_output=tmp.relative_to(ROOT.parent).as_posix(),data_hash={},config_hash=sha(HERE/"postcheck.md"))
    dest.mkdir(parents=True)
    def mark():
        (dest/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    created=False
    print(rid,flush=True)
    try:
        mark()
        tmp.mkdir(parents=True)
        created=True
        check(sha(parent/"manifest.json")==PIN,"parent")
        p=read(parent/"manifest.json")
        inp=ROOT.parent/p["private_output"]
        src=dest/"source"
        for key in [*p["source_hashes"],"experiments/linyi_handling_units/postcheck.md","experiments/linyi_handling_units/witness.py"]:
            (src/key).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/key,src/key)
        m["source_hashes"]=hashes(src)
        check(all(m["source_hashes"][k]==v for k,v in p["source_hashes"].items()),"parent source")
        check(hashes(inp)==p["private_hashes"],"parent output")
        for path,expected in [(inp/"D2.json",p["private_hashes"]["D2.json"]),(parent/"settings.json",p["outputs"]["settings.json"])]:
            check(sha(path)==expected,"source data")
            m["data_hash"][path.relative_to(ROOT.parent).as_posix()]=expected
        m["stage"]="verify"
        mark()
        summary,trips=certificate(read(inp/"D2.json"),read(parent/"settings.json")["fleet"][-2:])
        save(tmp/"fixed_trips.json",trips)
        save(dest/"proof.json",summary)
        check(hashes(inp)==p["private_hashes"],"parent changed")
        print(json.dumps(summary))
        (dest/"run.log").write_text("Verified counterexample in a fixed schedule. No release.\n",encoding="utf-8")
        m.update(exit_code=0,status="SUCCESS",stage="complete")
    except Exception as e:
        m.update(status="FAILED",exit_code=1,error=type(e).__name__,missing="certificate or later checks")
        (dest/"run.log").write_text("Failed at "+m["stage"]+" "+type(e).__name__,encoding="utf-8")
        if created:
            (tmp/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(),private_hashes=hashes(tmp) if created else {},
                 outputs={p.name:sha(p) for p in dest.iterdir() if p.is_file() and p.name!="manifest.json"})
        mark()


if __name__=="__main__":
    main()
