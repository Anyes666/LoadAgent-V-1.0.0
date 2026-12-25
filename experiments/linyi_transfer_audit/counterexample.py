"""Independent, small proof for the second ticket in development file 366. No routing or CP solver."""
from collections import Counter
from itertools import combinations, permutations, product
from math import prod
from pathlib import Path
from zipfile import ZipFile

from experiments.linyi_public_fifo.inputs import ROOT, parse, require, digest, read
from experiments.linyi_transfer.inputs import HERE, DESIGN


def _too_large(sizes, limit):
    for k in range(2,len(sizes)+1):
        for subset in combinations(range(len(sizes)),k):
            values = [sizes[i] for i in subset]
            if sum(values)>limit and sum(values)-min(values)<=limit:
                yield set(subset)


def _masks(shapes, length, width, pairs):
    """A set bit chooses separation along length. A clear bit chooses width."""
    forbidden = [[],[]]
    for d,cap in enumerate((length,width)):
        for group in _too_large([row[d] for row in shapes],cap):
            mask = sum(1<<i for i,(a,b) in enumerate(pairs) if a in group and b in group)
            forbidden[d].append(mask)
    def walk(yes,no):
        free = ((1<<len(pairs))-1) ^ (yes|no)
        best = free
        # For each oversize subset, at least one pair MUST be separated
        # on the other axis. Propagate forced choices before branching.
        for d,assigned in enumerate((yes,no)):
            for mask in forbidden[d]:
                if mask & (no if d==0 else yes):
                    continue
                missing=mask & free
                if not missing:
                    return
                if missing & (missing-1) == 0:
                    yield from walk(yes if d==0 else yes|missing, no|missing if d==0 else no)
                    return
                if missing.bit_count() < best.bit_count():
                    best=missing
        if not free:
            yield yes
        else:
            bit=best & -best
            yield from walk(yes|bit,no)
            yield from walk(yes,no|bit)
    return walk(0,0)


def axis_possible(sizes,cap,edges):
    """A feasible interval layout has an order by left edge. Earliest starts suffice for each order."""
    neighbors = [[] for _ in sizes]
    for i,j in edges:
        neighbors[i].append(j)
        neighbors[j].append(i)
    for order in permutations(range(len(sizes))):
        ends = [0]*len(sizes)
        for i in order:
            ends[i] = sizes[i]+max((ends[j] for j in neighbors[i]),default=0)
            if ends[i]>cap:
                break
        else:
            return True
    return False


def orientations(shapes, length, width):
    require(1<=len(shapes)<=7, "limited to a seven-column proof")
    options = [{(x,y) for x,y in (d,d[::-1]) if x<=length and y<=width} for d in shapes]
    # Equal rectangles may exchange their labels freely.
    patterns = sorted({tuple(sorted(p)) for p in product(*options)})
    pairs = list(combinations(range(len(shapes)),2))
    for rectangles in patterns:
        masks = list(_masks(rectangles,length,width,pairs))
        require(len(masks)==len(set(masks)), "duplicate assignment")
        counts = Counter()
        for mask in masks:
            for d,limit in enumerate((length,width)):
                edges=[v for i,v in enumerate(pairs) if bool(mask&(1<<i)) == (d==0)]
                if not axis_possible([r[d] for r in rectangles],limit,edges):
                    counts["length" if d==0 else "width"] += 1
                    break
            else:
                counts["feasible"] += 1
        yield dict(orientation=" ".join("%d×%d"%r for r in rectangles),
                   surviving_assignments=len(masks), impossible_length=counts["length"],
                   impossible_width_after_length=counts["width"], possible=counts["feasible"])


def prove():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==DESIGN and digest(ROOT/cfg["archive"])==cfg["archive_sha256"],
            "source integrity")
    f = "366_n060_m400_bt10.txt"
    with ZipFile(ROOT/cfg["archive"]) as z:
        instance=parse(z.read(f),f,dict(cfg,types=10))
    shapes = []
    for k,n in instance.customers[2].items():
        l,w,h,m,frag,b = instance.kinds[k]
        layers=2 if 2*h<=instance.vehicle.height and l*w*b>=m*100000 else 1
        shapes += [(l,w)]*((n+layers-1)//layers)
    rows=list(orientations(shapes,*instance.vehicle[:2]))
    require(len(rows)==24 and len(shapes)==7 and sum(map(prod,shapes))==1393
            and all(v["possible"]==0 for v in rows), "disputed witness")
    return rows
