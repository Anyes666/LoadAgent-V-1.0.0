"""Conditional packaging, no physical certifications. All linear dimensions use whole mm."""
from collections import Counter
from copy import deepcopy
from math import prod
from experiments.linyi_service import box_cycles
from experiments.linyi_continuous import loading
from .archive import DESIGN, check

C=DESIGN["cargo"]
# Unresolved forms are referred rather than treated as cuboids by default.
SPECIAL={"BAG","COIL","DRUM","PANEL","LONG","ODD","SHAPE"}
REVIEW={"AMBIGUOUS","GENERIC","OTHER"}
KINDS={"LOOSE":"原箱逐件", "BUNDLE":"组合包装", "SKID":"标准底托", "FRAME":"加强底座",
       "FORM":"原专具", "RISK":"专项隔离", "SHAPE":"专项形态", "LIMIT":"超出参数域"}
DIV=box_cycles.apportion

def ceil(n,d):
    return (n+d-1)//d

def grade(b, risk, top):
    """One template per ticket. No selection by profitability, lane, chronology or result."""
    if risk["hold"]:
        return "RISK",None
    if b["kind"]=="FORM":
        return "FORM",None
    if risk["family"] in SPECIAL or b["reason"] in {"DENSITY","FORM_LIMIT"}:
        return "SHAPE",None
    n=b["pieces"]
    g,v=ceil(b["weightG"],n),ceil(b["declaredMm3"],n)
    if g>C["heavy_net_g"] or v>1200*1000*(C["unit_height_mm"]-180):
        return "LIMIT",None
    # Scenario: upright, known shipping box families. Round only UP in height.
    if v<=120_000_000:
        a,d=600,400
    elif v<=300_000_000:
        a,d=800,600
    else:
        a,d=1200,1000
    h=5*ceil(v,5*a*d)
    if g<=25000 and v<=120_000_000 and n<=8:
        k,cap,tare,head,layers="LOOSE",75000,C["loose_tare_g"],40,3
        cap_top=min(50000,top)
    elif g<=60000 and v<=300_000_000:
        k,cap,tare,head,layers="BUNDLE",C["bundle_net_g"],C["bundle_tare_g"],40,3
        cap_top=min(100000,top)
    elif g<=C["regular_net_g"]:
        k,cap,tare,head,layers="SKID",C["regular_net_g"],C["regular_tare_g"],180,4
        cap_top=top
    else:
        k,cap,tare,head,layers="FRAME",C["heavy_net_g"],C["heavy_tare_g"],180,1
        cap_top=0
    nx,ny=(1,1) if k in ("BUNDLE","LOOSE") else (1200//a,1000//d)
    hcap=1500 if k=="LOOSE" else 1800 if k=="BUNDLE" else C["unit_height_mm"]
    # Never let a free column stand more than 3:1 on its short side.
    if k in ("LOOSE","BUNDLE"):
        hcap=min(hcap,3*(min(a,d)+40))
    nz=min(layers,(hcap-head)//h,1+cap_top//g)
    count=min(cap//g,nx*ny*nz)
    if count<1:
        return "LIMIT",None
    return k,dict(mm=[a,d,h],grid=[nx,ny,nz],maxPieces=count,baseMm=head,
                  tareG=tare,maxNetG=cap,maxTopG=cap_top,maxHeightMm=hcap,
                  maxPieceG=g,topProhibited=nz==1,orientation="XYZ",
                  crossUnitStack=False,crossOrderStack=False,measuredTopG=None,measuredMm=None,
                  actualApproval=False,source="CONDITIONAL_FACTORY_BOX_AND_RESTRAINT")

def make_units(b,k,p):
    dx,dy,dz=p["mm"]
    nx,ny,_=p["grid"]
    n=b["pieces"]
    for idx,first in enumerate(range(1,n+1,p["maxPieces"]),1):
        last=min(n,first+p["maxPieces"]-1)
        count=last-first+1
        layers=ceil(count,nx*ny)
        net=DIV(b["weightG"],n,first,last)
        raw=DIV(b["declaredMm3"],n,first,last)
        small=k in {"LOOSE","BUNDLE"}
        a,w=(dx+40,dy+40) if small else (1200,1000)
        outer=[a,w,layers*dz+p["baseMm"]]
        present,load={"LOOSE":(26,40+24*count),"BUNDLE":(35,75),"SKID":(42,90),"FRAME":(50,100)}[k]
        yield dict(id=b["id"]+"."+str(idx),carrier=k,first=first,last=last,pieces=count,
             netG=net,tareG=p["tareG"],grossG=net+p["tareG"],declaredMm3=raw,
             mm=outer,liftMm=85,articleMm=p["mm"],grid=[nx,ny,layers],
             times=dict(POSITION=8,PRESENT=present,LOAD=load),proof="CAL_SCENARIO_ONLY")

def construct(b,risk,truck,top=None):
    """Produce a *potential* unit recipe. A tender may instead use original packaging."""
    k,p=grade(b,risk,C["stack_top_g"] if top is None else top)
    if k=="FORM":
        units=deepcopy(b["units"])
        p=deepcopy(b["article"])
    else:
        units=list(make_units(b,k,p)) if p else []
    row={key:b[key] for key in ("id","lane","stop","pieces","weightG","declaredMm3","netFreightFen",
         "freightFen","intakeN","checkUnsent")}
    row.update(previous=b["send"],risk=risk["family"],hard=risk["hold"],reason=risk["reason"],
               previousKind=b["kind"],evidence=risk["evidence"],kind=k,recipe=p,units=units,
               requiresDeclaration=risk["family"] in REVIEW,raw=[b["declaredMm3"],b["weightG"],1],
               measuredRestraint=None,realClearance=False)
    raw=row["raw"]
    row["packed"]=[sum(prod(u["mm"]) for u in units),sum(u["grossG"] for u in units),1]
    row["area"]=sum(prod(u["mm"][:2]) for u in units)
    row["solo"]=bool(units and loading.plan([row],truck))
    # Keep only physically transportable, high-density large lots in the direct-contract pool.
    rule=DESIGN["bulk"]
    num,den=rule["min_density"]
    row["bulk"]=bool(row["solo"] and k in {"FRAME","SKID","BUNDLE"} and
        b["weightG"]>=rule["min_kg"]*1000 and raw[1]*1_000_000*den>=raw[0]*num)
    row["channel"]="ISO" if row["hard"] else "EXPERT" if not row["solo"] or k=="FORM" else "STANDARD"
    row["auto"]=bool(row["channel"]=="STANDARD" and b["kind"]=="AUTO" and not row["requiresDeclaration"])
    return row

def pieces(row,u):
    """Grid locations relative to each shipping unit. Layers cannot bridge two tickets."""
    p=row["recipe"]
    n=row["pieces"]
    nx,ny,_=u["grid"]
    dx,dy,dz=u["articleMm"]
    for z in range(u["pieces"]):
        serial=u["first"]+z
        layer,col=divmod(z,nx*ny)
        ix,iy=col%nx,col//nx
        yield (serial,DIV(row["weightG"],n,serial,serial),DIV(row["declaredMm3"],n,serial,serial),
               (u["mm"][0]-dx*nx)//2+ix*dx,(u["mm"][1]-dy*ny)//2+iy*dy,p["baseMm"]-20+dz*layer)

def verify(row):
    """Check each projection, support and actual top load independently from group formation."""
    units=row["units"]
    if not units:
        check(not row["solo"] and not row["bulk"] and not row["recipe"],"missing recipe")
        return
    check(not row["hard"] and not row["realClearance"],"red or released")
    first=1
    for unit in units:
        check(unit["first"]==first and unit["last"]-first+1==unit["pieces"] and
              unit["grossG"]==unit["netG"]+unit["tareG"],"identity")
        first=unit["last"]+1
        if row["kind"]=="FORM":
            check(unit["proof"]=="HYPOTHETICAL_FIXTURE" and not row["bulk"],"retained fixture")
            continue
        p=row["recipe"]
        check(unit["articleMm"]==p["mm"] and max(unit["mm"])<=C["unit_height_mm"] and
              unit["mm"][2]<=p["maxHeightMm"] and unit["netG"]<=p["maxNetG"] and
              unit["tareG"]==p["tareG"] and unit["grid"][2]<=p["grid"][2],"unit limits")
        items=list(pieces(row,unit))
        check(sum(z[1] for z in items)==unit["netG"] and
              sum(z[2] for z in items)==unit["declaredMm3"],"apportionment")
        nx,ny,_=unit["grid"]
        dx,dy,dz=unit["articleMm"]
        ax,ay,az=unit["mm"]
        check(nx*dx<=ax and ny*dy<=ay,"grid fit")
        for i,(_,g,v,x,y,z) in enumerate(items):
            check(0<g<=p["maxPieceG"] and 0<v<=dx*dy*dz and x>=0 and x+dx<=ax and
                  y>=0 and y+dy<=ay and z>=0 and z+dz<=az-20,"piece limits")
            if i>=nx*ny:
                check(items[i-nx*ny][3:]==(x,y,z-dz),"full contact")
            else:
                check(z==p["baseMm"]-20,"base")
            check(sum(a[1] for a in items[i+nx*ny::nx*ny])<=p["maxTopG"],"top load")
        check(len(box_cycles.plan(unit))==(len(items) if row["kind"]=="LOOSE" else 1),"motion")
    check(first==row["pieces"]+1 and sum(u["netG"] for u in units)==row["weightG"]
          and sum(u["declaredMm3"] for u in units)==row["declaredMm3"],"conservation")

def profile(rows):
    units=[u for b in rows for u in b["units"]]
    return dict(n=len(rows),cases=sum(x["pieces"] for x in rows),units=len(units),
        weightG=sum(x["weightG"] for x in rows),declaredMm3=sum(x["declaredMm3"] for x in rows),
        netFreightFen=sum(x["netFreightFen"] for x in rows),
        freightFen=sum(x["freightFen"] for x in rows),
        packedMm3=sum(prod(u["mm"]) for u in units),occupiedMm2=sum(prod(u["mm"][:2]) for u in units),
        tareG=sum(u["tareG"] for u in units),grossG=sum(u["grossG"] for u in units),
        tareAboveRaw=sum(sum(u["tareG"] for u in x["units"])>x["weightG"] for x in rows),
        firstCarrier=dict(Counter(x["units"][0]["carrier"] for x in rows if x["units"])))

def compare(before,rows):
    sets={"potential":[b for b in rows if b["units"]],"solo":[b for b in rows if b["solo"]],
          "directTender":[b for b in rows if b["bulk"]],
          "retained":[b for b in rows if b["solo"] and b["previous"]],
          "new":[b for b in rows if b["solo"] and not b["previous"]],
          "lost":[b for b in rows if not b["solo"] and b["previous"]]}
    keep={b["id"] for b in sets["retained"]}
    sets.update(old=[b for b in before if b["send"]],oldOnRetained=[b for b in before if b["id"] in keep])
    return dict(counts=dict(Counter(b["kind"] for b in rows)),channels=dict(Counter(b["channel"] for b in rows)),
        byKind={k:profile([b for b in rows if b["kind"]==k]) for k in KINDS},
        oldUnsent=dict(Counter(b["kind"] for b in rows if b["checkUnsent"])),
        byStatus={k:profile(s) for k,s in sets.items()},
        needsDeclaration=sum(x["requiresDeclaration"] for x in sets["solo"]),
        stacked=sum(any(u.get("grid",[0,0,0])[2]>1 for u in x["units"]) for x in sets["solo"] if x["kind"]!="FORM"))
