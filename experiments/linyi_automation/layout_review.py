"""Axis-aligned swept solids and direct supports in the LY-AUTO teaching warehouse.

Checks the two actual asset lists. A union of translated rectangular solids on a
single axis is the full swept solid, so these checks do not step over short hits.
The moving-to-moving tests are separate in line_review, rotary_review and
physics_review. Paint is a surface decal. The slab, motor housings and yard are solids.
"""
from collections import Counter, defaultdict
from math import floor

from .building import assets
from .fixture import require

EPS = 1e-5


def bounds(row, offset=(0,0,0), stroke=(0,0,0)):
    x,y,z,w,d,h=row[:6]
    lo=(x-w/2,y-d/2,z)
    hi=(x+w/2,y+d/2,z+h)
    require(sum(i!=0 for i in stroke)<=1, "single-axis sweep only")
    return (tuple(a+b+min(0,c) for a,b,c in zip(lo,offset,stroke))+
            tuple(a+b+max(0,c) for a,b,c in zip(hi,offset,stroke)))


def cells(box):
    for i in range(floor(box[0]/1500),floor(box[3]/1500)+1):
        for j in range(floor(box[1]/1500),floor(box[4]/1500)+1):
            yield i,j


def penetration(a,b):
    overlap=tuple(min(p,q)-max(l,r) for p,q,l,r in zip(a[3:],b[3:],a,b))
    return overlap if min(overlap)>EPS else None


def inspect(scene, construction):
    fixed=construction["plant"]
    indexed=defaultdict(set)
    solids=[]
    for i,p in enumerate(fixed):
        box=bounds(p)
        solids.append(box)
        if p[7] in ("zone","paint","floor_detail"):continue
        for cell in cells(box):indexed[cell].add(i)
    pairs=0
    swept=Counter()
    collisions=Counter()
    samples={}
    shapes=construction["templates"]
    def check(k,name,a):
        nonlocal pairs
        swept[k]+=1
        indices=set()
        for cell in cells(a):indices.update(indexed.get(cell,()))
        for i in sorted(indices):
            pairs+=1
            overlap=penetration(a,solids[i])
            if overlap:
                tag=k+"/"+fixed[i][7]
                collisions[tag]+=1
                samples.setdefault(tag,dict(part=name,bounds_mm=a,obstacle=fixed[i][:6],
                                            overlap_xyz_mm=overlap))
    def stroke(k,ident,o,v):
        for j,row in enumerate(shapes[k]):check(k,ident+"."+str(j),bounds(row,o,v))
    g=scene["geom"]
    roll,chain=g["conveyor"],g["chain"]
    for k,x,y,z in construction["plan"]["tables"]:
        stroke("pop",k,(x,y,z),(0,0,chain-z))
        for u in (-415,415):
            for v in (-545,545):
                check("pop_jack",k,bounds((x+u,y+v,314,60,32,chain-140-314)))
    x,y=g["handoff"]
    stroke("pad","PAD",(x,y,300),(0,0,chain-300))
    for u in (-415,415):
        for v in (-560,560):
            check("pad_jack","PAD",bounds((x+u,y+v,128,74,93,chain-140-128)))
    stroke("liftTray","RETURN",(*g["returns"],roll),(0,0,g["overpass"]-roll))
    for x in g["dock"]:
        stroke("shutter","DOOR",(x,0,0),(0,0,3250))
        stroke("truckLock","LOCK",(x,-650,-1050),(0,0,530))
        stroke("level","LIP",(x,0,0),(0,-g["truckGap"],0))
        check("curtain","CURTAIN",bounds((x,0,162,3520,78,3268)))
        check("tail","TAIL",bounds((x,256,-88,3000,480,88)))
        check("plunger","PLUNGER",bounds((x,-650,-1088,162,143,538)))
    n=(g["sparePallets"]+scene["sec"]["emptyLot"])//scene["sec"]["emptyLot"]
    check("stock","E0..E39",bounds((g["magFirst"],g["magY"],roll,1000,1200,
            scene["sec"]["emptyLot"]*150+80),stroke=((n-1)*g["magPitch"],0,0)))
    return dict(swept_solids=dict(swept),candidate_pairs=pairs,collisions=dict(collisions),
                penetration_count=sum(collisions.values()),first_witness=samples)


def mounted(scene, model):
    """Check contact of non-colliding parts at the functional interfaces."""
    tpl=model["templates"]
    g=scene["geom"]
    plant=[bounds(p) for p in model["plant"]]
    def seats(box,lower=True):
        z=box[2 if lower else 5]
        return any(abs(q[5 if lower else 2]-z)<EPS and
                   all(q[j]<=box[j]+EPS and q[j+3]+EPS>=box[j+3] for j in (0,1)) for q in plant)
    bases=0
    for k,x,y,z in [*model["plan"]["tables"],["PAD",*g["handoff"],300]]:
        pad=k=="PAD"
        for u in (-415,415):
            for v in (-1,1):
                by,w,d,bottom=(560,74,93,128) if pad else (545,60,32,314)
                jack=bounds((x+u,y+by*v,bottom,w,d,z-140-bottom))
                require(seats(jack),f"{k} floating jack base")
                feet=[bounds(p,(x,y,z)) for p in tpl["pad" if pad else "pop"]]
                require(any(abs(b[2]-jack[5])<EPS and
                        all(b[j]<=jack[j]+EPS and b[j+3]+EPS>=jack[j+3] for j in (0,1))
                        for b in feet),f"{k} piston misses shoe")
                bases+=1
    level=bounds(tpl["level"][0])
    require(level==(-1500,0,-88,1500,496,0) and g["truckGap"]==480,"bridge fit")
    bearings=[]
    for x in g["dock"]:
        for s in (-1,1):
            rail=bounds((x+s*1010,480,-223,206,960,58))
            require(rail in plant,"missing recessed sill rail")
            runner=next(bounds(p,(x,-480,0)) for p in tpl["level"] if p[0]==s*1010)
            require(abs(rail[5]-runner[2])<EPS and runner[0]>=rail[0] and runner[3]<=rail[3],"slide bearing")
            bearings.append(min(rail[4],runner[4])-max(rail[1],runner[1]))
    require(min(bearings)>0,"bridge loses its runners")
    hook=[bounds(p,(0,-650,-520)) for p in tpl["truckLock"]]
    contacts=0
    for tr in scene["trips"]:
        vehicle=[bounds(p,(0,-g["truckGap"],0)) for p in tpl["truck_"+tr["id"]]]
        bar=next(p for p in vehicle if p[1]==-710 and p[2]==-520 and p[3]==1050)
        require(not any(penetration(a,b) for a in hook for b in vehicle),tr["id"]+" hook inside vehicle")
        require(hook[0][5]==bar[2] and hook[0][1]<bar[4] and hook[0][4]>bar[1]
                and hook[1][4]==bar[1] and hook[1][5]>bar[2],"retaining surfaces")
        contacts+=1
    return dict(jacks_seated=bases,min_slide_overlap_mm=min(bearings),rear_bar_interfaces=contacts)


def check_traffic(scene,model):
    """Full straight reverse/exit envelope. Also check the side curtain and trailer header."""
    g=scene["geom"]
    tpl=model["templates"]
    traffic=[bounds(p) for p in model["plant"] if p[7] in {"yard","floor","gate","bay","wall","hall"}]
    travel=g["truckGap"]
    paths=elements=0
    clearance=1e9
    for trip in scene["trips"]:
        x=g["dock"][trip["bay"]]
        length,width,h=trip["box"]
        aperture=trip["door"][1]
        door=tpl["trailerRoll"]
        bar=max(p[2]+p[5] for p in door)
        require(bar==88 and aperture+bar==h-12,"shutter exceeds roof or leaves a gap")
        # Web skins, roof and the open native cutaway share these jambs.
        header=[(0,-127,h-100,2550,96,100),(0,-41,h-12,2360,72,12)]
        jambs=[(s*1257,-109,247,88,132,h-250) for s in (-1,1)]
        stiffeners=[(s*1257,-length/2,h-105,82,length,100) for s in (-1,1)]
        solids=tpl["truck_"+trip["id"]]+header+jambs+stiffeners
        profile=[bounds(p,stroke=(0,0,aperture)) for p in door]
        profile.append(bounds((0,-41,bar,2348,61,aperture)))
        for p in solids:
            require(not any(penetration(bounds(p),b) for b in profile),trip["id"]+" curtain jam")
        upper=(0,-length/2,h+74,2550,length,19)
        for p in [*solids,*door,upper,(0,-length/2,h,2550,length,74),
                  (0,-41,bar,2348,61,aperture)]:
            a=bounds(p,(x,g["inboundY"],0),(0,-travel-g["inboundY"],0))
            for b in traffic:
                if min(b[3],a[3])<=max(a[0],b[0]) or min(b[4],a[4])<=max(a[1],b[1]):continue
                require(not penetration(a,b),f"{trip['id']} portal interference {p} {b}")
                if b[2]>0:clearance=min(clearance,b[2]-a[5])
            elements+=1
        paths+=1
    return dict(truck_strokes=paths,truck_parts=elements,
                portal_clearance_with_web_roof_mm=clearance,rolled_shutter_above_sill_mm=aperture+bar)


def film_courses(scene, record):
    """The wrap must not cover fork apertures or unroll above the load.

    Height and angle use one motion fraction. The slope dz per full turn is
    constant on each run even during acceleration. Overlap is nominal only,
    not a test of attachment, tension or containment in transit.
    """
    g=scene["geom"]
    lots={u["id"]:u for u in scene["lots"]}
    moving=defaultdict(list)
    for leg in record["legs"]:
        if leg[0]=="FILM":moving[leg[10]].append(leg)
    require(set(moving)=={r[0] for r in record["ops"] if r[1]=="FILM"},"missing winding cycles")
    low=[]
    overlap=[]
    for k,rows in moving.items():
        require([r[9] for r in rows]==["FILM_UP","FILM_DOWN","CUT_FILM","RING_STOP"],"wrap phases "+k)
        a,b,cut,stop=rows
        roof=lots[k]["envelope"][2]+g["conveyor"]
        minimum=g["conveyor"]+g["underDeck"]
        bottom,top=a[5]-117,a[8]+117
        low.append(bottom-minimum)
        require(minimum<bottom<g["conveyor"]+150,k+" film covers fork slot or misses cover board")
        require(roof==top and a[8]>=a[5] and a[5]==b[8]==cut[5]==cut[8]==stop[5]==stop[8]
                and a[8]==b[5],k+" film travel above load")
        for leg in (a,b):
            turns=(leg[6]-leg[3])/1000
            require(turns==3,k+" winding count")
            overlap.append(234-abs(leg[5]-leg[8])/turns)
    require(min(overlap)>=0,"nominal course gap")
    return dict(cycles=len(low),wraps_per_cycle=6,web_width_mm=234,
                min_fork_slot_gap_mm=min(low),minimum_nominal_overlap_mm=min(overlap),
                proof_of_strength=False)


def review(scene):
    report={}
    for flag in (False,True):
        model=assets(scene,flag)
        result=inspect(scene,model)
        require(not result["collisions"],"stroke interference "+str(result["first_witness"])[:550])
        result.update(mounted(scene,model))
        result.update(check_traffic(scene,model))
        report["high_detail" if flag else "low_detail"]=result
    return report
