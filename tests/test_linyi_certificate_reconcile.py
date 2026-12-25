"""A second, small enumeration of geometric conflicts, and evaluation of artificial traces."""
from copy import deepcopy
from itertools import product, combinations
from math import prod
from pathlib import Path

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_transfer import inputs, hands, panel
from experiments.linyi_transfer_audit.counterexample import _masks, axis_possible, orientations
from experiments.linyi_transfer_audit import reconcile

C = dict(ready=1800,step=14400,due=172800,response=1800,gate=45,work=415,each=30)


@pytest.mark.parametrize("shapes", [
    [(2,3),(3,2),(3,3)], [(1,3),(2,2),(3,1),(2,3)], [(5,1),(2,3),(2,3)],
    [(2,2),(3,1),(2,1),(2,3),(3,2)], [(4,2),(3,2),(1,1),(1,2)], [(1,1)]*5])
def test_mask_enumeration(shapes):
    pairs=list(combinations(range(len(shapes)),2))
    possible=[]
    for mask in range(1<<len(pairs)):
        ok=True
        for size in range(2,len(shapes)+1):
            for group in combinations(range(len(shapes)),size):
                colors={bool(mask&(1<<pairs.index(p))) for p in combinations(group,2)}
                if colors=={True} and sum(shapes[i][0] for i in group)>5:
                    ok=False
                if colors=={False} and sum(shapes[i][1] for i in group)>4:
                    ok=False
        if ok:
            possible.append(mask)
    assert sorted(_masks(shapes,5,4,pairs)) == possible


def test_independent_axis_orders():
    assert axis_possible([4,3,4],7,[(0,1),(1,2)])
    assert not axis_possible([4,3,4],7,[(0,1),(1,2),(0,2)])
    assert any(row["possible"] for row in orientations([(36,13),(39,12)],60,25))
    assert all(not row["possible"] for row in orientations([(36,13),(36,13)],60,25))


def test_reconstruct(tmp_path):
    cfg=read(inputs.HERE/"design.json")
    params=dict(cfg,customers=6,boxes=6)
    group = hands.examples()["pair_wave"]
    items = {n:(*group,1) for n in ("123A","123B")}
    panel.compute(tmp_path/"bt",items,params,{"clock":C},Budget(),"transfer",lambda *a:None,lambda *a:None)
    reconstructed={}
    for key in items:
        reconstructed[key],ui,rects = reconcile.collect(tmp_path/"bt",key,items[key],Budget(),params,C,False)
        assert ui["methods"]["E2"]["left"] == [6]
        assert rects["upper"] == 3
    report=read(tmp_path/"bt"/"analysis"/"summary.json")
    assert reconcile.verify_effects(reconstructed,report)==92
    altered=deepcopy(report)
    altered["all"]["pairs"]["R_E1"]["all"]["metrics"]["trips"]["total"]=99
    with pytest.raises(ValueError):
        reconcile.verify_effects(reconstructed,altered)
