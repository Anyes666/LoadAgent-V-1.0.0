"""Transfer plant in millimetres. Static structure and kinematic subassemblies share datum planes."""
from math import ceil
from .fixture import require
from .hall import architecture
from .machines import machines

NAVY="213e51"
RIM="4c6878"
COVER="afc5cb"
LIGHT="d6e1e1"
MINT="08b7a1"
PINE="087675"
AMBER="f8ab25"
DARK="172a33"
WHITE="ecf3ef"
BLUE="386f91"
WIRE="85f9da"


def row(x,y,z,w,d,h,c,tag):
    coords=[round(i) for i in (x,y,z,w,d,h)]
    require(min(coords[3:])>0,"设备构件尺寸")
    return coords+[int(c,16),tag]


def conveyor_plan(scene):
    """Intervals are footprint edges, not point waypoints. The high-level return line has a separate lift."""
    g=scene["geom"]
    roll,chain=g["conveyor"],g["chain"]
    infeed=[g["feeder"][0]+j*g["feederPitch"][0] for j in range(g["feederLanes"])]
    sort=[g["preSort"][0]+j*g["prePitch"] for j in range(g["sortLimit"])]
    corners={68500:[2200,*infeed],12000:[2200,*sort],16500:[*sort,20000],
             18500:[12500],20800:[9900,12500,20000]}
    tables=[["L%d.%d"%(x,y),x,y,roll] for y,items in corners.items() for x in items]
    # Fixed powered sections. A lift table occupies the last 640 mm on each side of a junction.
    lines=[["X",68500,1600,infeed[-1]+600,roll],["X",12000,1600,sort[-1]+600,roll],
           ["X",16500,sort[0]-600,20600,roll],["X",18500,11900,19100,roll],
           ["X",20800,6090,10500,roll],["X",20800,11900,20600,roll],
           ["X",20800,-2110,4910,g["overpass"]],["Y",2200,12650,67850,chain]]
    lines.extend(["Y",x,59850,67850,chain] for x in infeed)
    lines.extend(["Y",x,12650,15850,chain] for x in sort)
    lines.extend([["Y",9900,17150,20150,chain],["Y",12500,19150,20150,chain],
                  ["Y",20000,17150,20150,chain],["Y",20000,21450,21600,chain]])
    return dict(tables=tables,lines=lines)


def building(scene,detail=False):
    parts=architecture(scene,detail)
    g=scene["geom"]
    def b(x,y,z,w,d,h,c,group="structure"):
        parts.append(row(x,y,z,w,d,h,c,group))
    def foot(x,y,top,w=90):
        b(x,y,0,w,w,top,NAVY)
        if detail:
            b(x,y,0,w+72,w+72,22,RIM)
            b(x,y,80,w+10,w+10,54,AMBER)
    plan=conveyor_plan(scene)
    for axis,q,l,r,top in plan["lines"]:
        mid=(l+r)/2
        span=r-l
        if axis=="X":
            holes=[x for _,x,y,z in plan["tables"] if y==q and z==top and l<x<r]
            for side in [-1,1]:
                b(mid,q+side*666,top-174,span,68,143,NAVY,"xFrame")
                if detail:
                    b(mid,q+side*704,top-92,span,11,44,PINE,"xFrame")
                    for x in range(l+500,r-230,1440):
                        b(x,q+side*727,top-190,225,88,142,RIM,"xFrame")
                        b(x,q+side*778,top-125,65,22,21,WIRE,"xFrame")
            b(mid,q,top-226,span,1180,80,RIM,"xFrame")
            if detail:
                # Shaft bearings sit below the plane. Leave two real slots for the rising chains.
                gaps=sorted((x+side*415-60,x+side*415+60) for x in holes for side in (-1,1))
                edge=l
                for left,right in gaps+[(r,r)]:
                    if left>edge:
                        pitch=(left-edge)/ceil((left-edge)/95)
                        for j in range(ceil((left-edge)/95)):
                            width=min(78,int(pitch)-6)
                            b(edge+pitch*(j+.5),q,top-width,width,1270,width,"b9ccd0","roller")
                    edge=right
            else:
                for x in holes:
                    b(x,q,top-91,700,1260,91,COVER,"rollerDeck")
                edge=l
                for x in sorted(holes)+[r+475]:
                    gap=x-475-edge
                    if gap>0:
                        n=ceil(gap/207)
                        for j in range(n):b(edge+gap*(j+.5)/n,q,top-87,max(1,int(gap/n)-9),1250,87,COVER,"rollerDeck")
                    edge=x+475
        else:
            for side in [-1,1]:
                x=q+side*g["strand"]
                b(x,mid,top-144,96,span,118,NAVY,"yFrame")
                b(x,mid,top-26,92,span,26,RIM,"chain")
                if detail:
                    for y in range(l+22,r-15,74):
                        b(x,y,top-16,98,39,16,COVER,"cleat")
                    b(x+side*51,mid,top-120,9,span,47,PINE,"yFrame")
            if span>300:b(q,mid,top-220,836,span,36,RIM,"yFrame")
        if span<300:continue
        intervals=ceil(span/(2350 if detail else 3000))
        for i in range(intervals+1):
            f=l+125+(span-250)*i/intervals
            if axis=="X":
                if top>1000 and (abs(f-2200)<780 or abs(f)<210):continue
                for d in (-1,1):foot(f,q+d*613,top-144,72)
                b(f,q,top-265,82,1260,52,RIM)
            else:
                for d in (-1,1):foot(q+d*415,f,top-126,74)
                b(q,f,top-256,896,94,47,RIM)
    # Laser inspection portal and encoder on the receiving deck.
    for sign in (-1,1):
        y=68500+sign*865
        foot(13500,y,2890,168)
        b(13500,y,570,211,209,1700,PINE)
        b(13500,y,1400,256,244,215,AMBER)
        b(13450,y-sign*155,1450,205,65,97,DARK)
        b(13500,y,2900,152,135,115,MINT)
        b(13500,y,2560,1690,120,136,RIM)
    b(13500,68500,2810,360,1880,154,PINE)
    b(13500,68500,2730,224,520,80,DARK)
    b(13500,68500,2684,182,284,46,RIM)
    b(13500,68500,2668,110,238,16,WIRE)
    # Housings above the weighed deck. The travelling green line is a light projection.
    for side in (-1,1):
        b(13500+side*452,68500,2720,82,76,90,NAVY)
        b(13500+side*452,68500,2810,722,74,90,RIM)
        b(13500+side*452,68500,2692,73,66,28,COVER)
        b(13500+side*452,68500,2682,54,54,10,MINT)
    # High level tray return lift. Only the lift bed moves, between two fixed guide frames.
    for side in (-1,1):
        for x in (5020,5980):
            foot(x,20800+side*794,3860,124)
            # Shoe to 730, guide strip 730..732, fixed column starts at 732.
            b(x,20800+side*731,80,53,2,3600,COVER)
        b(5500,20800+side*795,3750,1190,172,225,PINE)
    # Pallet magazine bridge. The replenishment path is open on the +x side.
    for x in (11570,13430):
        for y in (17650,19350):
            foot(x,y,2270,104)
            b(x,y,390,118,118,330,AMBER)
        b(x,18500,2220,162,1810,144,NAVY)
    b(12500,18500,2220,2000,279,175,PINE)
    # Cartesian vacuum palletiser. Twin X rails, moving Y bridge and telescoping Z slide.
    for sign in (-1,1):
        y=20800+sign*978
        for x in (8780,13600):
            foot(x,y,3370,134)
            b(x,y,440,148,148,410,AMBER)
        b(11190,y,3240,5060,204,210,NAVY)
        b(11190,y,3450,5060,92,55,COVER)
        if detail:
            b(11190,y+sign*109,3340,4932,14,63,MINT)
            for x in range(8960,13630,412):b(x,y+sign*118,3290,70,15,17,LIGHT)
    # Rotary arm stretch wrapper, overhead gearbox and print/apply pedestal on the north side.
    for sign in (-1,1):
        y=20800+sign*1230
        foot(17360,y,3090,188)
        b(17360,y,2570,244,238,490,PINE)
    b(17360,20800,3020,212,2750,236,NAVY)
    b(16740,20800,3030,1440,328,219,PINE)
    b(16200,20800,2900,476,476,240,RIM)
    b(16200,20800,3240,394,394,258,DARK)
    # The print carriage runs against the face of a narrow rear rail at y=19274.
    # Reserve y=19460..19478 even at full retraction for the exposed piston.
    # The rear magazine pallets reach y=19100, the feeder motor ends at 19289.
    # Carry the offset head rail on a cantilever above motor height.
    b(16200,19415,0,1210,220,460,RIM)
    b(16200,19335,460,1210,360,60,RIM)
    b(16200,19210,520,1160,100,478,WHITE)
    b(16100,19267,600,934,14,283,NAVY)
    for x in (15696,16682):
        b(x,19545,35,104,40,424,PINE)
    if detail:
        b(16200,19220,998,1164,135,27,NAVY)
        for x in range(15740,16520,53):
            b(x,19262,924,16,4,49,RIM)
        b(16520,19521,490,106,12,10,MINT)
    # AMR landing, dual independent rails with an unobstructed centre opening.
    for d in (-1,1):
        x=20000+415*d
        for y in (21690,22810):
            b(x,y,0,98,135,96,NAVY)
            b(x,y,96,92,116,32,AMBER)
        b(20000+880*d,22500,0,123,120,728,NAVY)
        b(20000+880*d,22500,728,131,124,174,MINT)
    for x,y in g["cartHome"]:
        b(x,y+746,0,1090,325,415,NAVY)
        b(x,y+642,150,654,208,120,AMBER)
        b(x,y+642,420,531,83,32,MINT)
    for x in g["dock"]:
        for d in (-1,1):
            b(x+d*1840,0,0,134,196,3600,NAVY,"bay")
            b(x+d*1610,-210,-915,323,340,818,DARK,"bay")
            b(x+d*1840,144,1890,165,149,409,RIM,"bay")
            b(x+d*1840,221,1960,73,25,120,MINT,"bay")
        b(x,0,3430,3980,474,470,NAVY,"bay")
        b(x,-650,-1100,332,282,12,RIM,"bay")
        # Optical portal at dispatch. The sensing line has no traversing solid.
        for side in (-1,1):
            b(x+side*1840,-138,2620,132,80,225,DARK,"bay")
            b(x+side*1840,-192,2710,91,28,62,WIRE,"bay")
        for y in (g["gateY"],g["waitingY"]):
            exit_port=y==g["gateY"]
            if exit_port:
                b(x,y,3350,4040,286,206,NAVY,"gate")
                b(x,y+151,3374,1772,16,130,PINE,"gate")
            for s in (-1,1):
                pole=x+s*1870
                if exit_port:b(pole,y,-1100,224,286,4450,NAVY,"gate")
                b(pole,y,-1100,446,550,208,RIM,"gate")
                b(pole,y,-892,249,338,235,AMBER,"gate")
                b(pole,y+155,2330,138,42,78,RIM,"gate")
                b(pole,y+234,2310,212,167,136,DARK,"gate")
                b(pole,y+319,2338,119,21,72,COVER,"gate")
                if detail:
                    for dz in (0,210,420):b(pole,y+147,-597+dz,231,41,91,AMBER,"gate")
                    b(pole,y+224,2236,80,176,74,RIM,"gate")
                    b(pole,y+384,2236,80,191,52,RIM,"gate")
                    b(pole,y+465,2130,134,101,133,PINE,"gate")
    return parts


def templates(scene,detail=False):
    result=machines(scene,detail)
    def b(x,y,z,w,d,h,color,kind="box"):
        part.append(row(x,y,z,w,d,h,color,kind))
    def define(name):
        result[name]=[]
        return result[name]

    # Empty pallet feed, with retracting tines and telescoping slide blocks.
    for side,name in [(-1,"splL"),(1,"splR")]:
        part=define(name)
        b(0,0,70,59,740,173,AMBER)
        for y in (-280,280):
            b(-side*127,y,67,254,115,48,NAVY)
            b(0,y,158,56,110,177,AMBER)
        b(0,0,232,58,531,100,NAVY)
    # Transfer drive face is always local z=0. The low-level centre corridor at the PAD remains open.
    for name in ("pad","pop"):
        part=define(name)
        for sign in (-1,1):
            x=sign*415
            b(x,0,-108,98,1240,82,PINE)
            b(x,0,-26,94,1240,26,RIM)
            if detail:
                for y in range(-592,600,74):b(x,y,-17,96,38,17,COVER)
                b(x+sign*51,0,-87,4,997,25,AMBER)
            for y in (-560,560):b(x,y,-140,92,112,40,NAVY)
        # Four separate rams fit the roller slots. A transverse bridge would cut the rollers.
    part=define("liftTray")
    b(0,0,-176,1140,1240,90,NAVY)
    for sign in (-1,1):
        b(0,sign*649,-143,1162,78,129,AMBER)
        for x in (-480,480):b(x,sign*709,-141,129,42,261,RIM)
    for x in range(-528,529,96):b(x,0,-84,84,1264,84,COVER,"y")
    part=define("pickBridge")
    for s in (-1,1):
        b(0,s*978,0,683,269,203,PINE)
        b(s*145,0,97,136,2210,175,NAVY)
        b(s*145,0,272,86,1870,47,COVER)
        b(195,s*975,204,290,191,220,RIM)
    part=define("pickSlide")
    b(0,0,0,505,410,105,AMBER)
    b(0,0,105,353,289,167,RIM)
    b(0,0,272,218,224,186,NAVY)
    part=define("vacuum")
    b(0,0,48,205,226,34,AMBER)
    b(0,0,82,129,159,91,PINE)
    b(0,0,173,104,119,55,DARK)
    for x in (-63,63):
        for y in (-72,72):
            b(x,y,0,59,59,16,DARK,"z")
            b(x,y,16,24,24,32,COVER,"z")
    part=define("rotArm")
    b(0,0,0,424,424,150,NAVY,"z")
    b(0,465,10,172,1120,110,AMBER)
    b(0,955,-2230,125,115,2240,NAVY)
    b(0,887,-2230,64,22,2200,COVER)
    b(0,955,-2255,145,150,136,AMBER)
    part=define("filmRoll")
    # Two vertical faces form a heated nip at y=814 on the rotating carriage.
    # Static cradle, film roll, feed strip and the fixed half of the clamp.
    b(0,981,-127,216,122,254,PINE)
    b(0,867,-129,106,106,262,WHITE,"z")
    b(0,867,133,71,71,43,RIM,"z")
    b(0,908,141,49,135,24,RIM)
    b(0,967,127,51,53,14,PINE)
    b(106,815,-117,212,2,234,LIGHT)
    b(228,823,-123,32,18,246,NAVY)
    b(228,841,-117,32,18,234,AMBER)
    b(228,897,123,52,156,23,NAVY)
    b(152,960,122,115,32,27,NAVY)
    b(228,797,138,52,76,29,RIM)
    part=define("filmNip")
    b(0,-8,-123,32,16,246,AMBER)
    b(0,-17,123,28,34,14,RIM)
    b(0,-17,137,22,18,25,DARK)
    part=define("press")
    b(0,-32,-62,173,48,124,DARK)
    b(0,-4,-45,150,8,90,LIGHT)
    b(0,-99,-44,116,86,92,AMBER)
    part=define("pressGuide")
    b(0,0,-116,228,186,232,BLUE)
    b(0,0,116,176,152,46,LIGHT)
    part=define("idTag")
    b(0,-3,-43,136,6,86,"fffefa")
    for x in range(-52,57,11 if detail else 22):
        b(x,-7,-26,4+x%3,3,34,NAVY)
    b(-22,-7,16,75,3,10,PINE)
    part=define("truckLock")
    # Flush rising restraint. The rear bar is centred 170 mm inside the truck.
    # Contact from below at z=-520 and on the road side (y=-710) prevents roll-away.
    b(0,0,-30,301,220,30,AMBER)
    b(0,-85,0,240,50,96,RIM)
    part=define("level")
    b(0,248,-88,3000,496,88,RIM)
    for sign in (-1,1):b(sign*1010,440,-165,140,880,77,NAVY)
    for s in (-1,1):b(s*1452,248,-28,68,496,28,AMBER)
    if detail:
        for x in range(-1260,1261,90):b(x,248,-1,35,466,1,COVER)
    part=define("shutter")
    b(0,0,0,3522,96,94,AMBER)
    b(0,0,94,3518,91,68,DARK)
    part=define("trailerRoll")
    b(0,-41,0,2350,69,52,RIM)
    b(0,-41,52,2350,65,36,AMBER)
    part=define("scanner")
    b(0,0,0,1810,14,9,WIRE)
    for key,val in result.items():
        require(val and all(len(u)==8 and min(u[3:6])>0 for u in val),"组件 "+key)
    return result


def assets(scene,detail=False):
    return {"plant":building(scene,detail),"plan":conveyor_plan(scene),"templates":templates(scene,detail)}
