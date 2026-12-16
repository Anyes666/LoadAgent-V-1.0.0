"""Linear resource certificates for fixed scans, without searching for a dispatch."""
from itertools import accumulate
from .archive import check
from .proof import axis

SCALE=10**7


def rates(policy):
    pairs=[(k*1000,0) for k in policy["mass_yuan_t"]]+[(0,k) for k in policy["cube_yuan_m3"]]
    pairs+=[(a*1000,b) for a,b in policy["mixed"]]
    check(len(pairs)==36 and all(min(a,b)>=0 for a,b in pairs),"legacy coefficients")
    return pairs


def mass_volume(entries,spans,rows,v,coeff):
    if not spans:
        return
    cols=("a","b","c","ac")
    terms=[tuple(e[3][h] for e in entries) for h in range(len(cols))]
    for a,b in coeff:
        cap=v.mass*a+v.volume*b
        used=[e[1].g*a+e[1].v*b for e in entries]
        for name,amounts in zip(cols,terms,strict=True):
            if all(row[name]*SCALE<=cap for row in rows):
                continue
            pref=list(accumulate((max(0,z*SCALE-u) for z,u in zip(amounts,used)),initial=0))
            for (_,lo,hi),r in zip(spans,rows,strict=True):
                cost=(cap+pref[hi]-pref[lo])//SCALE
                if cost<r[name]:
                    r[name]=cost


def projected(t,v,k):
    # The caller removes all tickets violating door and individual size first.
    return sum(axis(x,v.length-250,k)*axis(y,v.width-50,4) for x,y,_ in t.unit)


# Fixed pairs (yuan per tonne, yuan per 4 transformed cells). Values are proof weights.
PAIR=[(a,b) for a in (0,100,150,180,190,200,205,210,215,220,225,230,235,240,245,250,260,270,280,300,350)
             for b in (0,25,40,50,60,65,70,75,80,90,100,110,120,125,130,140,150,175,180,200,225,250)]


def confirm(keep,attrs,v,caps):
    k=(v.length-250)//625
    shape=[(e[1].g,250000*projected(e[1],v,k)) for e in keep]
    # Bin identical (geometry, gross mass, income) terms. No fractional itinerary is generated.
    for c,name in enumerate(("a","b","c","ac")):
        values={}
        for dims,group in zip(shape,attrs,strict=True):
            g,u=dims
            key=g,u,group[c]*10000
            if group[c]>0:
                values[key]=values.get(key,0)+1
        current=caps[name]
        factor=2 if name=="ac" else 1
        for a,b in PAIR:
            x,y=a*factor,b*factor
            used=v.mass*x+1000000*k*y
            if used>=current*10000:
                continue
            for (g,u,n),count in values.items():
                part=n-x*g-y*u
                if part>0:
                    used+=part*count
                    if used>=current*10000:
                        break
            current=min(current,used//10000)
        caps[name]=current
    return caps
