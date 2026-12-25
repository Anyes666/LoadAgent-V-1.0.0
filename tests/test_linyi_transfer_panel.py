from copy import deepcopy

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_transfer import inputs, panel, replay, run
from experiments.linyi_transfer.hands import examples

CLOCK = dict(ready=1800,step=14400,due=172800,response=1800,gate=45,work=415,each=30)


def test_anchors_and_differences(tmp_path):
    data = examples()["pair_quiet"]
    cfg = read(inputs.HERE/"design.json")
    fields = {"customers":4,"boxes":4, "profiles":["A","B"]}
    result = panel.compute(tmp_path/"test", {"11A":(*data,1),"11B":(*data,1)},
                           dict(cfg,**fields),{"clock":CLOCK},Budget(), "transfer",lambda msg:None,lambda msg:None)
    assert result["fresh"] == 10 and result["audited_legacy"] == 0
    assert result["service"]["G2"]["swaps"] == 2
    summary = read(tmp_path/"test"/"analysis"/"summary.json")
    assert summary["all"]["pairs"]["G1_G2"]["all"]["metrics"]["trips"]["total"] == 2
    assert not summary["all"]["gates"]["four"]["passed"]
    assert read(tmp_path/"test"/"differences.json")["11A"]["changed"]["E1_E2"]["slot"] == 1
    with pytest.raises(FileExistsError):
        panel.compute(tmp_path/"test",{},cfg,{"clock":CLOCK},Budget(),"transfer",print,print)


def test_anchor_comparison_rejects_changed_prefix():
    x = dict(slot=0,ready=1,pending=0,certified=[1],forecast=[],budget=2,head=1,action="SEND",sent=[1])
    y = deepcopy(x)
    y["budget"] = 3
    with pytest.raises(ValueError):
        replay.first_change([x],[y])
    with pytest.raises(ValueError):
        replay.match_old([x],[y])


def test_reject_untrusted_reference():
    with pytest.raises(ValueError):
        run.approved("../RUN_wrong","pilot",{})
    with pytest.raises(ValueError):
        run.execute("transfer")


def test_invalid_arm_coverage():
    with pytest.raises(ValueError):
        panel.effects.analyze({"12A":{}},None)
