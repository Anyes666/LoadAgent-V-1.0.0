"""Independent arithmetic preflight only. Does not run or import the workbench."""
from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations

D = Decimal
ROUTES = (("兰州",1586),("哈尔滨",1705),("沈阳于洪",1141),("长春",1414))
RATES = tuple(map(D, ("5","6.5","7.6","8.6")))
FROZEN = ((7950,10300,12050,13650),(8550,11100,12950,14650),
          (5700,7400,8650,9800),(7050,9200,10750,12150))

def quote(dist, rate):
    return int((dist * rate / 50).quantize(D("1"), rounding=ROUND_HALF_UP) * 50)

def overlap(a,b):
    # Equality at a face is touch, not overlap. No margins in this toy.
    return all(a[i] < b[i]+b[i+3] and b[i] < a[i]+a[i+3] for i in range(3))

def test_fixture():
    assert tuple(tuple(quote(d, r) for r in RATES) for _, d in ROUTES) == FROZEN
    layer = [(0,0,400,600),(400,0,400,600),(800,0,400,600),(0,600,600,400),(600,600,600,400)]
    boxes = [(x,y,z,l,w,200) for z in range(0,1000,200) for x,y,l,w in layer]
    assert len(boxes)==25
    assert all(x+l<=1200 and y+w<=1000 and z+h<=1000 for x,y,z,l,w,h in boxes)
    assert not any(overlap(a,b) for a,b in combinations(boxes,2))
    assert all(z==0 or (x,y,z-200,l,w,h) in boxes for x,y,z,l,w,h in boxes)
    assert D("18.5")*25 - D("8.28")*25 == D("255.50")
    assert 25*600*400*200 == 1200*1000*1000
    print("16 quotes reproduce frozen fee matrix")
    print("25 cartons, 300 disjoint pairs, 20 same-footprint supports")
    print("same geometry, 255.50 kg listed item-mass difference excluding pallet")
    print("No operational, safety or causality claim; verified geometry only.")

if __name__ == "__main__":
    test_fixture()
