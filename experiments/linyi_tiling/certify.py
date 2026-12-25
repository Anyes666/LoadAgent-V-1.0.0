"""Independent witness reconstruction for the frozen offline gaps."""
from collections import Counter,defaultdict
import json

from experiments.linyi_public_fifo.inputs import require,read
from experiments.linyi_public_fifo.fifo import columns
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_frontier.evidence import acquire
from experiments.linyi_frontier.library import Library
from experiments.linyi_frontier import refine
from experiments.linyi_frontier.frontier import MODES


def footprints(lib,g):
    stack=columns([lib.jobs[i] for i in g],lib.case.kinds,lib.case.vehicle)
    pieces=sorted(tuple(sorted(lib.case.kinds[k][:2])) for k,_ in stack)
    require(Counter(pieces)==Counter(dict(zip(lib.names,lib.signature(g)))),"column counts")
    return [list(p) for p in pieces]


def rebuild_selection(folder,src):
    """Only optimistic paths whose primary or secondary value remains unsettled."""
    selected={}
    all_cases={}
    for f in sorted((folder/"files").glob("*.json")):
        lib=Library(src[1][f.stem+"A"][0])
        result=read(f)["results"]
        require(list(result)==[f.stem+"A",f.stem+"B"],"coverage")
        all_cases.update(result)
        for key,body in result.items():
            for mode in MODES:
                pair=body["scenarios"][mode]
                if pair["both_proved"]:
                    continue
                for group in pair["lower"]["missing"]:
                    name=f.stem+"_"+"_".join(map(str,group))
                    rects=footprints(lib,tuple(group))
                    row=selected.setdefault(name,dict(file=f.stem,group=group,columns=rects,
                                             area=sum(a*b for a,b in rects),affects=[]))
                    row["affects"].append([key,mode,"waiting" if pair["trips_proved"] else "trips"])
    return selected,all_cases


def ground(shapes,placement,length,width):
    require(type(placement) in (list,tuple) and len(shapes)==len(placement)>0,"missing column")
    cells=set()
    for sides,coord in zip(shapes,placement,strict=True):
        require(len(coord)==4 and all(type(c) is int for c in coord),"non-integer coordinates")
        x,y,a,b=coord
        require(sorted((a,b))==sorted(sides) and min(a,b)>0,"lost or turned on side")
        require(0<=x<=length-a and 0<=y<=width-b,"outside")
        new={(i,j) for i in range(x,x+a) for j in range(y,y+b)}
        require(not (new&cells),"overlap")
        cells.update(new)
    require(len(cells)==sum(a*b for a,b in shapes),"wrong area")


def restore(lib,group,shapes,placement):
    g=tuple(group)
    case=lib.case
    L,W,H,M=case.vehicle
    ground(shapes,placement,L,W)
    require(footprints(lib,g)==[list(s) for s in shapes] and lib.necessary(g),"not same shipment")
    slots=defaultdict(list)
    for s,p in zip(shapes,placement):
        slots[tuple(s)].append(p)
    positions=[]
    mass=cube=0
    for k,members in columns([lib.jobs[i] for i in g],case.kinds,case.vehicle):
        t=case.kinds[k]
        x,y,a,b=slots[tuple(sorted(t[:2]))].pop()
        for z,box in enumerate(members):
            positions.append([*box,x,y,z*t.height,a,b,t.height])
            mass+=t.mass100
            cube+=a*b*t.height
    require(all(not t for t in slots.values()) and mass<=M and cube<=L*W*H and
            (len(positions),mass,cube)==tuple(map(sum,zip(*(case.ledger[i] for i in g)))),"ledger")
    check_layout(case,g,positions)
    return positions


def bounds(before,after):
    def objective(i): return i["trips"],i["total_wait_s"]
    require(before["reference"]==after["reference"],"reference changed")
    for mode in MODES:
        a,b=(s["scenarios"][mode] for s in (before,after))
        require(objective(a["lower"])==objective(b["lower"])<=objective(b["upper"])<=objective(a["upper"]),
                "improper improvement")


def refine_file(source,src,f,proofs,before):
    """Keep old verdicts on file. Only add new positive physical witnesses."""
    lib,bases=acquire(f,src)
    with (source/"files"/(f+".jsonl")).open(encoding="utf8") as h:
        for line in h:
            old=json.loads(line)
            lib.add(tuple(old["tickets"]),old["result"],["new",old["index"]])
    lib.index()
    old_records=lib.queries.copy()
    inventory=[]
    for name,row in proofs.items():
        group=tuple(row["group"])
        require(lib.classify(group)==0,"not unresolved initially")
        candidate=row["used"]
        if not candidate:
            continue
        layout=row["layout"]
        check_layout(lib.case,group,layout)
        inventory.append((lib.signature(group),group,name,layout))
    for sig,group,name,layout in inventory:
        lib.positive.setdefault(sig,(group,["tiling",name],layout))
    lib.index()
    require(lib.queries==old_records,"archived trace modified")

    def blocked(*args):
        raise AssertionError("No new original solver queries allowed")

    result=refine.run_file(lib,bases,src[2],src[3],0,blocked,blocked)
    require(result["queries"]==0,"unexpected solver query")
    for key,item in result["results"].items():
        bounds(before[key],item)
    return result
