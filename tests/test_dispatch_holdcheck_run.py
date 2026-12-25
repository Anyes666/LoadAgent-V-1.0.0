"""Synthetic driver invariants. No held-out input is read here."""
import copy
import pytest

from experiments.dispatch_holdcheck import run, stats


def example(clean=True, gain=1):
    exits = {j:10 for j in range(1, 61)}
    all_methods = {name:exits.copy() for name in stats.METHODS}
    all_methods["G5"][1] -= gain
    plans = {name:dict(loads=[[]], trips=1, unsent=0, later=0, saved_s=int(name=="G5")*gain,
                       changes=[] if name!="G5" else [[1,2,"W",2]]) for name in stats.METHODS if name!="R"}
    meta = dict(unknown=0, fallback=0, trips=1, left=[])
    meters = dict(F=dict(unknown=int(not clean),caps=0), W=dict(unknown=0,caps=0))
    return all_methods, plans, meta, 3, meters


def test_blind_control_and_metadata():
    for clean in (False, True):
        args = example(clean)
        assert run.paired(*args)["clean"] == clean
        args[-1]["W"]["caps"] = 1
        assert not run.paired(*args)["clean"]
        args[1]["F0"]["changes"] = [[1, 2, "F", 2]]
        with pytest.raises(ValueError, match="unannounced leak"):
            run.paired(*args)


def test_strict_panels_must_pass_separately():
    cfg = dict(types=[3,100], minimum=10, primary_pair="F_G", primary_h=5)
    samples = {str(i)+suffix:run.paired(*example()) for i in range(10) for suffix in "AB"}
    decide = lambda rows:run.decision(stats.summarize(rows),cfg)
    ok = decide(samples)
    assert ok["3"]["passed"] and not ok["100"]["passed"]
    smaller = copy.deepcopy(samples)
    smaller["9A"]["clean"] = False
    assert not decide(smaller)["3"]["passed"]
    one = {k:run.paired(*example(gain=int(k[0]=="9"))) for k in samples}
    assert not decide(one)["3"]["passed"]
    samples["1A"]["methods"]["G1"]["exit"][2] += 1
    assert not decide(samples)["3"]["no_added_harm"]


def test_readback_does_not_overwrite(tmp_path):
    path = tmp_path/"trace.json.gz"
    x = {"deltas":{"1":300}, "calls":[2]}
    assert run.readback(path,x) == run.readback(path) == x
    with pytest.raises(FileExistsError):
        run.readback(path,x)


def test_disallow_substitution_even_if_same_count():
    args = example()
    args[0]["W4"][61] = args[0]["W4"].pop(60)
    with pytest.raises(ValueError,match="unsent mismatch"):
        run.paired(*args)
