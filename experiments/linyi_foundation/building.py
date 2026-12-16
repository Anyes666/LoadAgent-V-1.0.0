"""Warehouse teaching layout. East +x, south +y, distance mm, floor z=0.
Coordinates of working channels are explicit design hypotheses. No CAD geometry is redistributed.
Boxes are [center east, center south, bottom, dx, dy, dz, sRGB, group].
"""
from .fixture import require


def building(scene):
    g=scene["geom"]
    parts=[]
    def box(x,y,z,w,d,h,c,group="hall"):
        row=[round(v) for v in (x,y,z,w,d,h)]
        require(min(row[3:])>0,"几何退化")
        parts.append(row+[int(c,16),group])
    def line(x0,y0,x1,y1,z,c,b=68,group="paint"):
        box((x0+x1)/2,(y0+y1)/2,z,abs(x1-x0)+b,abs(y1-y0)+b,8,c,group)
    steel="426074";blue="174d6a";stripe="ffc242";paper="f9fcfb";silver="a3b6c2"
    box(36000,36000,-1100,72000,72000,1100,"d5dee2","floor")
    box(36200,-18600,-1400,79000,37200,300,"788893","yard")
    box(62100,-58400,-1400,21000,42400,300,"788893","yard")
    for xx in g["dock"]:
        for edge in (-1870,1870):
            line(xx+edge,-78100,xx+edge,-27800,-1096,paper,100,"yard")
            box(xx+edge,g["waitingY"],-1095,215,320,2920,"14615f","gate")
            box(xx+edge,g["waitingY"],1820,235,380,160,"ffb72a","gate")
        line(xx-1660,g["waitingY"]+550,xx+1660,g["waitingY"]+550,-1090,stripe,100,"yard")
    box(36000,78700,-1350,78000,13350,250,"91a3ad","yard")
    for i in range(8):
        x=4500+i*9000
        for m in (-1,1):
            line(x+m*2140,-27400,x+m*2140,-200,-1096,paper,95,"yard")
            line(x+m*2140,72200,x+m*2140,83100,-1096,"e3ebe9",80,"yard")
        if i==0:continue
        for y in (0,72000):
            active=(y==0 and x in g["dock"]) or (y and x==31500)
            tone="117d76" if active else "768f9e"
            for m in (-1,1):
                box(x+2170*m,y,0,220,350,3200,tone,"door")
                box(x+2170*m,y,280,260,370,590,stripe,"door")
            box(x,y,3170,4580,360,265,tone,"door")
            if not active:
                box(x,y,0,4100,170,3030,"b0bfc8","door")
                for j in (700,1500,2300):box(x,y,j,4100,193,38,"ced8dc","door")
            else:
                box(x,y,3410,3400,380,140,"64d6bf","door")
                box(x,y+(500 if y==0 else -500),-20,3100,1250,28,"708391","door")
            for m in (-1,1):
                box(x+m*1510,y,0,165,340,610,"efa942","door")
    for x in (0,72000):
        box(x,36000,0,270,72000,1280,steel,"wall")
        for y in range(0,72001,9000):
            box(x,y,0,340,340,4200,steel,"wall")
    for y in (0,72000):
        for x in range(9000,63001,9000):
            box(x,y,0,4360,265,1350,silver,"wall")
        box(5610,y,0,10900,280,1360,steel,"wall")
        box(70900,y,0,2100,265,1380,steel,"wall")
    # Clearly separate unused storage, active bays and vehicle interfaces.
    zones=[
        (3950,5600,20800,17740,"d1e3e4"),(7200,17850,20850,24060,"bbd7d1"),
        (23100,5550,45900,23550,"c5d1d7"),(5630,30400,45800,65400,"c2d0da"),
        (49600,6070,71560,23820,"bfdacf"),(49600,28300,71560,65550,"bfdacf")]
    for x0,y0,x1,y1,c in zones:
        box((x0+x1)/2,(y0+y1)/2,0,x1-x0,y1-y0,12,c,"zone")
    for y in (5300,66600):line(400,y,71000,y,19,paper)
    for x in (21500,46000,49600):line(x,6800,x,22800,19,paper)
    for x in (47760,):
        box(x,35500,12,3000,62900,14,"97adbb","route")
        for j in (-1,1):line(x+1460*j,5500,x+1460*j,66500,31,paper)
    box(36000,25880,21,71700,2960,10,"819daa","route")
    for y in (24440,27320):
        line(500,y,71200,y,35,paper)
    for x in (47760,58500):
        box(x,25880,39,2990,2890,9,"d19c4a","route")
        for j in range(5):line(x-1000+j*500,24620,x-1000+j*500,27140,52,"fbe2a6",125)
    for x in range(25600,46500,2000):line(x,25880,x+900,25880,41,paper,95)
    for x in (g["walkX"],):
        box(x,42250,17,860,49000,10,"58a494","walk")
    for y,end in ((23800,16200),(66600,13500)):
        box((4280+end)/2,y,26,end-4280,750,13,"5f9c92","walk")
    for x,y in g["cartHome"]:
        box(x,y,12,1650,1800,15,"379b8c","route")
    # High-bay storage is physically separate from the active cross-dock routes.
    for i in range(6):
        x=7630+6800*i
        for k in range(4):
            y=32500+k*7870
            for j in (-1,1):
                for offset in (-3180,3180):box(x+1000*j,y+offset,0,130,130,5050,blue,"rack")
            for z in (280,1480,2680,3880):
                box(x,y,z,2140,6420,115,"ce8234" if z>1000 else "9e6737","rack")
                if z==280:box(x,y,z+115,2000,6260,60,silver,"rack")
    for i in range(4):
        x=24800+i*5910
        for k in range(3):
            y=10300+k*4480
            box(x,y,0,1930,3790,260,"92aaba","reserve")
            for offset in (-830,830):box(x+offset,y,260,125,3780,85,"f4c472","reserve")
    # Four finite banks per side. A side-loading live roller table extends only at handoff.
    for b in range(2):
        x=g["slot"][b]
        main=g["dock"][b]
        for rail in (g["shuttle"][b],main):
            for off in (-1240,1240):
                for lo,hi in ((6100,24000),(27800,65700)):
                    line(rail+off,lo,rail+off,hi,35,"f5fafb" if rail==main else "e8af4e")
        for start in g["slotY"]:
            box(x,start+5100,18,2110,11700,21,"8aadaa","stage")
            for slot in range(g["slotLimit"]):
                y=start+slot*g["slotPitch"]
                box(x,y,40,1340,1340,145,steel,"stage")
                box(x,y,183,1280,1280,37,"d3e2e1","stage")
                for r in (-430,430):box(x+r,y,179,82,1280,41,"729397","stage")
        for sx in (-1100,1100):
            line(main+sx,440,main+sx,4500,16,stripe)
        box(main,2230,20,2110,2560,6,"82979f","dock")
        for sx in (-920,920):
            box(main+sx,2230,27,55,2500,10,paper,"dock")
    # The limited inbound queue, calibration gate, parallel inspection lane and cell.
    def belt(x0,y0,x1,y1,color="6b8a95",base=460,depth=1370):
        horizontal=y0==y1
        length=abs(x1-x0)+abs(y1-y0)
        x=(x0+x1)/2;y=(y0+y1)/2
        dx,dy=(length+depth,depth) if horizontal else (depth,length+depth)
        box(x,y,base-178,dx,dy,174,steel,"belt")
        box(x,y,base-12,dx-42,dy-42,12,color,"belt")
        for f in [-1,1]:
            box(x if horizontal else x+depth*f/2,y+depth*f/2 if horizontal else y,
                base-40,dx if horizontal else 48,48 if horizontal else dy,45,"d7e1dc","belt")
        for j in range(0,length,3000):
            sx=x0+(1 if x0<x1 else -1)*j if horizontal else x0
            sy=y0+(1 if y0<y1 else -1)*j if not horizontal else y0
            box(sx,sy,0,250 if horizontal else 920,920 if horizontal else 250,base-150,steel,"belt")
    belt(2200,68500,34500,68500)
    belt(34500,68500,45300,68500)
    for i in range(g["feederLanes"]):
        x=g["feeder"][0]+g["feederPitch"][0]*i
        belt(x,60500,x,68500,"628f95")
        for j in range(g["feederDepth"]):
            box(x,g["feeder"][1]-j*g["feederPitch"][1],455,1200,55,5,"e0dcc7","belt")
    for i in range(2):
        x=g["quarantine"][0]+1800*i
        box(x,63600,0,1460,1610,10,"d08473","quarantine")
        for sign in (-1,1):
            box(x+sign*700,63600,0,95,1710,26,"fcba47","quarantine")
    belt(2200,12000,2200,68500)
    belt(2200,12000,16650,12000)
    for i in range(12):
        box(13500+(i+1)*1750,68500,455,90,1240,5,"bbd6d9","belt")
    for i in range(6):
        x=5400+i*2250
        belt(x,12000,x,16500,"369189")
    belt(5400,16500,18700,16500)
    belt(18700,16500,18700,20800)
    belt(9000,16500,9000,20800)
    belt(12500,20800,20000,20800)
    belt(10750,18500,17100,18500,"6d9dba")
    belt(12500,18500,12500,20800)
    # The exchange pad lowers to a mobile deck, no fixed belt through the vehicle path.
    for sign in [-1,1]:
        box(13500,68500+sign*795,0,395,166,2370,blue,"scan")
        box(13500,68500+sign*790,970,430,180,110,"4de4cf","scan")
    box(13500,68500,2360,480,1810,260,blue,"scan")
    box(13500,68500,2290,285,690,70,"53e3cb","scan")
    # Operator stands at (13500, 66600). Keep the entire eastbound walk aisle clear.
    box(13500,65950,0,570,690,960,blue,"scan")
    box(13500,65950,960,530,420,215,"398288","scan")
    for x in (7980,13540):
        for y in (19600,22020):
            box(x,y,0,165,170,3420,blue,"gantry")
        box(x,20810,3320,235,2710,180,stripe,"gantry")
    for y in (19600,22020):
        box(10760,y,3220,5800,170,215,"34799a","gantry")
    box(16200,21930,0,330,260,2550,"204f68","film")
    box(16200,21930,2420,400,360,130,stripe,"film")
    box(15550,22950,0,400,460,1110,steel,"film")
    box(15550,22950,1075,435,500,70,"5cdaca","film")
    for x,y in [(21050,23100),(18950,23100),(7100,23000),(14000,22900)]:
        box(x,y,0,140,140,910,stripe,"film")
    return parts
