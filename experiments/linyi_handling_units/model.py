"""Isolate the interpretation of each bill. Use the existing vehicle, shelf and FIFO rules."""
from functools import lru_cache
from math import prod

from experiments.linyi_service import strip
from experiments.linyi_single_lane.source import check
from experiments.linyi_single_lane.replay import Replay


def ceil(n,d):
    return -(-n//d)


def prepare(row, label, case, design, settings):
    mode,max_layers,top = design["cases"][case]
    n = row["pieces"]
    g = row["grams"]
    cube = row["declared"]
    check(min(n,g,cube,*row["mm"])>0, "invalid bill")
    panel = mode != "legacy" and (label in design["plate"] or
                                  (mode=="including_template" and label in design["possible"]))
    combined = 1
    dims = row["mm"]
    if panel:
        a,b = design["small_mm"] if mode=="small" else design["base_mm"]
        if mode=="package":
            combined = ceil(cube,n*a*b*design["limit_by_group_mm"])
        dims = [a,b,ceil(cube,n*combined*a*b)]
    count = n*combined
    l,w,h = dims
    check(g >= count and prod(dims)*count >= cube, "lost volume or grams")
    # Split within each original registered piece and distribute remaining grams in stable order.
    mass = []
    for reg in range(n):
        amount = g//n+int(reg < g%n)
        mass.extend(amount//combined+int(j < amount%combined) for j in range(combined))
    eligible = max_layers>1 and label in design["light"] and not row.get("no_stack",False)
    columns = []
    j = 0
    while j<count:
        end = j+1
        if eligible:
            while end < min(j+max_layers,count):
                z = (end-j+1)*h
                if (sum(mass[j+1:end+1])>top or z>design["height_ratio"]*min(l,w)
                    or z+settings["lift_mm"]>min(v["door_mm"][1] for v in settings["fleet"][-2:])):
                    break
                end+=1
        columns.append(dict(id=f"{row['i']}.{j}",mm=[l,w,(end-j)*h],grossG=sum(mass[j:end]),
                            liftMm=settings["lift_mm"],first=j,end=end))
        j=end
    return dict(row, source_n=n, pieces=count, per_register=combined, panel=panel, can_stack=eligible,
                mm=dims, mass=mass, outer=prod(dims)*count, columns=columns,
                area=(l+strip.GAP)*(w+strip.GAP)*len(columns))


def reasons(row, vehicle, settings):
    # Exact empty floor capacity only for the fixed, identical horizontal rectangles.
    a,b,_ = row["mm"]
    length,_,height = vehicle["mm"]
    door,dh = vehicle["door_mm"]
    nx = (length-2*strip.END+strip.GAP)//(a+strip.GAP)
    ny = (door-strip.GAP)//(b+strip.GAP)
    check(row["columns"],"empty ticket")
    flags = dict(lift=max(row["mass"])>settings["lift"],width=b>door-2*strip.GAP,
                 height=max(z["mm"][2] for z in row["columns"])+settings["lift_mm"]>min(dh,height),
                 length=nx==0,grid=len(row["columns"])>nx*ny,weight=row["grams"]>vehicle["payload_g"],
                 volume=row["outer"]>vehicle["limit_mm3"])
    return [k for k,v in flags.items() if v]


class HandlingReplay(Replay):
    """Only replace unit generation. Replay.run and Replay.prefix are inherited unchanged."""
    def __init__(self, rows, settings):
        self.s=settings
        self.by_id={q["i"]:q for q in rows}
        self.fleet=settings["fleet"][-2:]
        self.why={}
        self.test=lru_cache(maxsize=4096)(self._test)
        for q in rows:
            key=q["i"]
            failures=reasons(q,self.fleet[-1],self.s)
            if failures:
                self.why[key]=failures
            elif not any(self.test((key,),m)[0] for m in range(2)):
                self.why[key]=["undecided"]

    def _test(self, keys, m):
        columns=[c for i in keys for c in self.by_id[i]["columns"]]
        v=self.fleet[m]
        z=strip.pack(columns,v)
        if z is None:
            return None,"shelf"
        xy=strip.center_block(columns,v,z["placements"])
        if not strip.projected(columns,v,xy)["centered"]:
            return None,"projection"
        return xy,"ok"

    def trace(self, rows, delay):
        # SL1 scalar shadow comparisons assume a single layer. They do not apply to this study.
        record=self.run(rows,delay)
        for t in record["trips"]:
            t["positions"]=self.test(tuple(t["ids"]),t["vehicle"][0])[0]
        return record
