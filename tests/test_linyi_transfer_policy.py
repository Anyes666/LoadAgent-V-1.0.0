"""No actual registration times, private data or transfer examples."""
from itertools import combinations

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.hands import ticket
from experiments.linyi_transfer import inputs, hands
from experiments.linyi_transfer.policy import ARMS, Dispatch, _options, simple_early
from experiments.linyi_transfer.replay import one

C = dict(ready=1800,step=14400,due=172800,response=1800,gate=45,work=415,each=30)


def test_inventory_selection():
    names = [f"{i}_n060_m400_bt3.txt" for i in range(361,401)]
    spec = read(inputs.HERE/"design.json")["split"]
    ranked = inputs.choose(names, spec)
    assert inputs.choose(names[::-1], spec) == ranked
    assert [sum(int(b) for _,b in ranked[i:i+5]) for i in range(0,40,5)] == [3,2]*4
    with pytest.raises(ValueError):
        inputs.choose(names[:-1],spec)
    with pytest.raises(ValueError):
        inputs.choose(names[:-1] + names[:1],spec)


def test_fingerprints_quota_orientation_order():
    a, b, c = (10,5,10,100), (5,10,10,100), (6,10,10,100)
    f=lambda specs,n:inputs.fingerprints(single_boxes(specs,n))
    assert f((a,c),1) == f((b,c),7)
    assert f((a,c),1)["unordered"] == f((c,b),3)["unordered"]
    assert f((a,c),1)["ordered"] != f((c,b),3)["ordered"]
    assert f((a,c),1)["unordered"] != f((c,c),1)["unordered"]


@pytest.mark.parametrize("arm", ARMS)
def test_online_boundary(arm):
    case, scans = hands.examples()["pair_quiet"]
    driver = Dispatch(arm,case.vehicle,case.kinds,C,lambda *args:None)
    with pytest.raises(ValueError):
        driver.decide(State((ticket(case,1,14401),),14400,3))
    with pytest.raises(ValueError):
        driver.decide(State((ticket(case,2,3000),ticket(case,1,3000)),14400,3))


def test_equal_cardinality_search():
    case, scans = hands.examples()["extra_third"]
    row = tuple(ticket(case,i,t) for i,t in enumerate(scans,1))
    for size in range(2,len(row)):
        lists = [g for g in combinations(row[:size+1],size) if g[0] == row[0]]
        for idx,g in enumerate(lists):
            assert list(_options(row,tuple(t.number for t in g))) == lists[idx:]


def test_simple_rule_never_uses_screen_or_future():
    x = dict(forecast=[1,3],ready=2,certified=[1],meter={},budget=2)
    assert simple_early(x) and simple_early(dict(x,screen={"bounds":[]}))
    for v in ({"budget":1},{"meter":{"touches":1}},{"ready":1},{"forecast":[]}):
        assert not simple_early(dict(x,**v))


def test_sealed_hands(tmp_path):
    out = hands.run(tmp_path, C, Budget(), 128)
    assert out["hand_cases"] == len(hands.examples())
    assert out["offline"] == 3*out["hand_cases"]
    folder = tmp_path/"hands"
    case,scans=hands.examples()["pair_wave"]
    ev,score = one(folder,"pair_wave","E2",(case,scans,1),C,Budget(),128,replay=True)
    assert score["unsent"] == [6]
    with pytest.raises(FileExistsError):
        one(folder,"pair_wave","E2",(case,scans,1),C,Budget(),128)
