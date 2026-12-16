"""One through lane for loading at a fixed position. No packing solver."""
from math import prod
from .fixed_space import inspect, END, GAP

def eligible(p):
    return p["channel"]=="STANDARD" and p["solo"] and p["kind"]!="FORM" and not p["requiresDeclaration"]

def block(truck, old):
    length,width,_=truck["mm"]
    dx=(old["mm3"]+2200*2600-1)//(2200*2600)
    x=min(length-END-dx,(8*length-5*dx)//10)
    return dict(key="PRELOAD",owner="BASE",stop=1,xyz=[x,(width-2200)//2,0],
                mm=[dx,2200,2600],grams=old["grams"],lift_mm=0,cg2=[dx,2200])

def occupy(profile, handoff):
    units=profile["units"]
    g=sum(u["grossG"] for u in units)
    cube=sum(prod(u["mm"]) for u in units)
    dx=sum(GAP+u["mm"][0] for u in units)
    work=sum(sum(u["times"][k] for k in ("POSITION","PRESENT","LOAD")) for u in units)
    if not units or [cube,g,1]!=profile["packed"]:
        raise ValueError("unit/booking mismatch")
    return g,cube,dx,max(handoff,work)

def place(truck,preload,lines):
    units=[preload]
    x=preload["xyz"][0]
    for i,profile in lines:
        for j,u in enumerate(profile["units"]):
            a,b,h=u["mm"]
            x-=GAP+a
            units.append(dict(key=f"{i}.{j}",owner="LOCAL",stop=1,xyz=[x,(truck["mm"][1]-b)//2,0],
                   mm=[a,b,h],grams=u["grossG"],lift_mm=u["liftMm"],cg2=[a,b]))
    return dict(units=units,**inspect(truck,units))
