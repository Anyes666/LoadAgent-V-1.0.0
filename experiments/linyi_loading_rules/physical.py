"""Fixed layouts of an already identified indivisible ticket set. No load or truck search."""
from math import prod
from .restraint import screen

GAP=50
END=150
DEFAULT="OLD"


def need(condition, message):
    if not condition:
        raise ValueError(message)


def carton(gate, box):
    need(box in ("OLD","C36","C65"), "carton variant")
    return (gate=="L1" and box in ("C36","C65")) or (gate=="B1" and box=="C65")


def box_attrs(p, record, mode):
    # Returns outer volume, gross mass, material, replaceable repacking labor in person-seconds.
    if not carton(record["gate"],mode):
        price={"LOOSE":300,"BUNDLE":500,"SKID":3500,"FRAME":3500}[p["kind"]]
        return p["packed"][0],p["packed"][1],price*len(p["units"]),0
    need(p["pieces"]==len(p["units"])==p["units"][0]["pieces"]==1 and
         p["kind"] in ("LOOSE","BUNDLE") and record["cohort"]=="STRICT","unsupported bare carton")
    cube=prod(p["units"][0]["articleMm"])
    need(p["declaredMm3"]<=cube<p["packed"][0] and p["packed"][1]>p["weightG"],"bare estimate")
    return cube,p["weightG"],0,360


def unit(p, item, bare, turn, order, seq):
    """All dimensions in mm. Store each doubled local first moment in gram mm."""
    a,b,h=item["mm"]
    dx,dy,dz=item["articleMm"]
    nx,ny,nz=item["grid"]
    pieces=item["pieces"]
    w,extra=divmod(p["weightG"],p["pieces"])
    mass=0
    moment=[0,0,0]
    dz0=p["recipe"]["baseMm"]-20
    need(nx*ny*nz>=pieces and nx*dx<=a and ny*dy<=b and nz*dz+dz0<=h and dz0>=0,
         "original grid")
    for k in range(pieces):
        grams=w+int(item["first"]+k<=extra)
        mass+=grams
        z,r=divmod(k,nx*ny)
        y,x=divmod(r,nx)
        moment[0]+=grams*(a-nx*dx+(2*x+1)*dx)
        moment[1]+=grams*(b-ny*dy+(2*y+1)*dy)
        moment[2]+=grams*(2*dz0+(2*z+1)*dz)
    need(mass==item["netG"] and mass+item["tareG"]==item["grossG"],"unit mass")
    if bare:
        need(p["pieces"]==pieces==1 and p["kind"] in ("LOOSE","BUNDLE"),"not single")
        a,b,h=dx,dy,dz
        moment=[mass*v for v in (a,b,h)]
    else:
        moment=[m+item["tareG"]*v for m,v in zip(moment,(a,b,h))]
        mass+=item["tareG"]
    if turn:
        # Rigid +90 degree rotation about z: (x,y) -> (b-y,x).
        moment=[2*mass*b-moment[1],moment[0],moment[2]]
        a,b=b,a
    need(all(0<=m<=2*mass*x for m,x in zip(moment,(a,b,h))), "shifted moment")
    return dict(order=order,seq=seq,kind=p["kind"],mm=[a,b,h],g=mass,cg=moment,lift=item["liftMm"],
                work=sum(item["times"].values()),bare=bare,
                stack=not bare and p["kind"] in ("LOOSE","BUNDLE") and not p["recipe"]["topProhibited"])


def prepare(lines, mode):
    """A line is (index in the demand stream, profile, evidence group)."""
    result=[]
    seen=set()
    for index,p,record in lines:
        need(index not in seen and record["cohort"]=="STRICT" and p["units"],"ineligible or duplicate")
        seen.add(index)
        need(p["recipe"]["orientation"]=="XYZ" and p["recipe"]["crossUnitStack"] is False and
             p["recipe"]["crossOrderStack"] is False and p["actualRestraint"] is None,"unapproved source change")
        bare=carton(record["gate"],mode["box"])
        pack=[unit(p,obj,bare,mode["turn"],index,k) for k,obj in enumerate(p["units"])]
        v,g,*_=box_attrs(p,record,mode["box"])
        need((sum(prod(z["mm"]) for z in pack),sum(z["g"] for z in pack))==(v,g),"package totals")
        result.extend(pack)
    need(result,"empty group")
    return result


def can_grow(pile,next_unit,mode,height):
    if len(pile)>=mode["layers"] or not next_unit["stack"]:
        return False
    first=pile[0]
    if not all(u["stack"] and u["order"]==first["order"] and u["kind"]==first["kind"]
               and u["mm"][:2]==first["mm"][:2] for u in [*pile,next_unit]):
        return False
    head=sum(u["mm"][2] for u in pile)+next_unit["mm"][2]
    lift=max(u["lift"] for u in [*pile,next_unit])
    # Equal assumed limit at every interface; all masses are positive, the bottom is binding.
    above=next_unit["g"]+sum(u["g"] for u in pile[1:])
    return above<=mode["topG"] and head+lift<=height and head<=3*min(first["mm"][:2])


def pillars(units,mode,truck):
    need((mode["layers"],mode["topG"]) in ((1,0),(2,60000),(2,120000),(3,120000)),"layer scope")
    ceiling=min(truck["mm"][2],truck["door_mm"][1])
    groups=[]
    for item in units:
        if groups and can_grow(groups[-1],item,mode,ceiling):
            groups[-1].append(item)
        else:
            groups.append([item])
    cols=[]
    for items in groups:
        a,b=items[0]["mm"][:2]
        height=sum(i["mm"][2] for i in items)
        cols.append(dict(items=items,mm=[a,b,height],lift=max(i["lift"] for i in items),
                         g=sum(i["g"] for i in items)))
    return cols


def place(cols,truck,parallel,block_start=None):
    """Fixed order from cab to door. No backfill. A longer next column starts a new row."""
    length,width,_=truck["mm"]
    lane=truck["door_mm"][0]-2*GAP
    rows=[]
    for i,col in enumerate(cols):
        a,b,_=col["mm"]
        if not rows or not parallel or a>rows[-1][0] or rows[-1][1]+GAP+b>lane:
            rows.append([a,b,[i]])
        else:
            rows[-1][1]+=b+GAP
            rows[-1][2].append(i)
    span=sum(row[0] for row in rows)+GAP*(len(rows)-1)
    far=(length-span)//2+span if block_start is None else block_start-GAP
    for no,(depth,wide,indices) in enumerate(rows):
        x=far-depth
        off=(width-wide)//2
        for j in indices:
            cols[j].update(x=x,y=off,row=no)
            off+=cols[j]["mm"][1]+GAP
        far=x-GAP
    return span,len(rows)


def walk_in(cols,truck,start):
    length,width,height=truck["mm"]
    dw,dh=truck["door_mm"]
    need((width-dw)%2==0 and 0<dw<=width and 0<dh<=height,"door dimensions")
    parked=[]
    for c in cols:
        x,y=c["x"],c["y"]
        a,b,h=c["mm"]
        if h>3*min(a,b):
            return "RATIO"
        if 2*(y-GAP)<width-dw or 2*(y+b+GAP)>width+dw or h+c["lift"]>min(dh,height):
            return "DOOR"
        if x<END or x+a>length-END or (start is not None and x+a+GAP>start):
            return "SPAN"
        for pre_x,lo,hi in parked:
            # Swept box from the rear door through the far edge of this column.
            if y<hi+GAP and lo<y+b+GAP and x+a+GAP>pre_x:
                return "SWEEP"
        parked.append((x,y,y+b))
    return "OK"


def centered(g,mx,my,truck):
    length,width,_=truck["mm"]
    return 2*length*g<=5*mx<=8*length*g,abs(my-width*g)<=400*g


def moments(cols,truck,base=None):
    g=mx=my=px=py=0
    if base:
        x,y,_=base["xyz"]
        a,b,_=base["mm"]
        g=base["grams"]
        px=mx=g*(2*x+a)
        py=my=g*(2*y+b)
        if not all(centered(g,mx,my,truck)):
            return "BASE_CG",[]
    for c in cols:
        x,y=c["x"],c["y"]
        a,b,_=c["mm"]
        g+=c["g"]
        mx+=c["g"]*(2*x+a)
        my+=c["g"]*(2*y+b)
        px+=c["g"]*2*x+sum(u["cg"][0] for u in c["items"])
        py+=c["g"]*2*y+sum(u["cg"][1] for u in c["items"])
    u,v=centered(g,mx,my,truck)
    j,k=centered(g,px,py,truck)
    state=next((why for ok,why in ((u,"CG_X"),(v,"CG_Y"),(j,"PIECE_X"),(k,"PIECE_Y")) if not ok),"OK")
    return state,[g,mx,my,px,py]

def risks(cols):
    # Every possible separation interface, whole column and each suffix.
    levels=0
    alerts={"exceeded":0,"critical":0,"positive_margin":0}
    floor_alert=upper_alert=0
    demands=[0]*3
    for c in cols:
        for j in range(len(c["items"])):
            levels+=1
            g=z=ax=ay=az=0
            for u in c["items"][j:]:
                g+=u["g"]
                ax+=u["cg"][0]
                ay+=u["cg"][1]
                az+=u["cg"][2]+2*z*u["g"]
                z+=u["mm"][2]
            test=screen(*c["mm"][:2],z,g,[ax,ay,az])
            status=test["worst_tipping"]["status"]
            alerts[status]+=1
            if status!="positive_margin":
                if j:
                    upper_alert+=1
                else:
                    floor_alert+=1
            for k,mu in enumerate(("0.2","0.4","0.6")):
                demands[k]=max(demands[k],test["directions"]["front"]["sliding_residual_n"][mu])
    need(sum(alerts.values())==levels and alerts["exceeded"]+alerts["critical"]==floor_alert+upper_alert,"interfaces")
    return [levels,alerts["exceeded"],alerts["critical"],floor_alert,upper_alert,*demands]


def evaluate(units,mode,truck,base=None):
    length,width,height=truck["mm"]
    need(all(type(n) is int and n>0 for n in (*truck["mm"],*truck["door_mm"],truck["payload_g"],
                 truck["limit_mm3"])) and units,"truck or input")
    mass=sum(u["g"] for u in units)
    cube=sum(prod(u["mm"]) for u in units)
    start=None
    base_ok=True
    if base:
        dx,dy,dz=base["mm"]
        start,y,z=base["xyz"]
        dw,dh=truck["door_mm"]
        mass+=base["grams"]
        cube+=dx*dy*dz
        base_ok=(start>=END and start+dx<=length-END and z==0 and 2*(y-GAP)>=width-dw
                 and 2*(y+dy+GAP)<=width+dw and dz<=min(dh,height))
    cols=pillars(units,mode,truck)
    span,rows=place(cols,truck,mode["parallel"],start)
    status="OK"
    if mass>truck["payload_g"]:
        status="MASS"
    elif cube>truck["limit_mm3"]:
        status="CUBE"
    elif not base_ok:
        status="BASE"
    else:
        status=walk_in(cols,truck,start)
    cg=[]
    if status=="OK":
        status,cg=moments(cols,truck,base)
    if status=="OK":
        inflated=sum((c["mm"][0]+GAP)*(c["mm"][1]+GAP) for c in cols)
        need(inflated<=(length-250)*(truck["door_mm"][0]-50),"inflated floor")
    q=dict(code=status,depth=span,rows=rows,columns=len(cols),stacked=len(units)-len(cols),
           turned=len(units) if mode["turn"] else 0,units=len(units),mass=mass,cube=cube,cg=cg,
           seconds=sum(u["work"] for u in units),area=sum(c["mm"][0]*c["mm"][1] for c in cols),
           pressure=risks(cols) if status=="OK" else None,restraint="UNKNOWN",operational=False)
    return q,cols


def positions(cols):
    """Short replay log. (ticket index, unit index, x, y, z, length, width, height, mass, row)."""
    out=[]
    for c in cols:
        z=0
        for u in c["items"]:
            out.append([u["order"],u["seq"],c["x"],c["y"],z,*u["mm"],u["g"],c["row"]])
            z+=u["mm"][2]
    return out
