"""Boundary tests for the archived controls, recorded selection and timing."""
import gzip
import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.linyi_early_dispatch import panel, replay
from experiments.linyi_early_dispatch.hands import example_inputs
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read

CLOCK = read(Path(__file__).resolve().parents[1]/"experiments/linyi_rolling_v1/design.json")["clock"]


def _trace(tmp_path, name, arm):
    (tmp_path/"traces").mkdir(exist_ok=True)
    case,scans = example_inputs()[name]
    args = (tmp_path, name, arm, (case,scans,1), CLOCK, Budget(), 128, None)
    rows, scores = replay.one(*args)
    assert replay.one(*args,readonly=True) == (rows,scores)
    return rows


def test_file_registry_belongs_to_the_public_pair_only(tmp_path):
    (tmp_path/"traces").mkdir()
    case,scans = example_inputs()["quiet"]
    hashes = {}
    replay.one(tmp_path,"123A","G1",(case,scans,1),CLOCK,Budget(),128,hashes)
    assert hashes and {k[0] for k in hashes} == {123}
    original = dict(hashes)
    replay.one(tmp_path,"123B","G1",(case,scans,1),CLOCK,Budget(),128,hashes)
    assert hashes == original


def test_prefix_and_roundtrip(tmp_path):
    g = _trace(tmp_path,"four","G1")
    e = _trace(tmp_path,"four","E1")
    assert panel.check_prefix(g,e)==1 and panel.check_prefix(g,g) is None
    agg = panel.timing(e)
    assert agg["eligible"]["slots"]==1 and agg["calls"]["extra"]>0
    assert agg["all_slots"]["slots"]==18 and agg["active"]["slots"]==2
    assert sum(q["total_ns"]for q in agg["stages_ns"].values())+agg["overhead_ns"]==sum(v["ns"]for v in e)


@pytest.mark.parametrize("slot,field,value",[
    (0,"budget",0),(0,"action","WAIT"),(1,"forecast",[1]),(1,"certified",[1,2]),
    (1,"screen",None),(1,"why","CAP"),(1,"sent",[2])])
def test_earliest_deviation_must_be_an_eligible_early_dispatch(tmp_path,slot,field,value):
    g = _trace(tmp_path,"quiet","G1")
    e = _trace(tmp_path,"quiet","E1")
    e[slot][field]=value
    with pytest.raises(ValueError):
        panel.check_prefix(g,e)


def test_candidate_cannot_change_its_own_slot(tmp_path):
    _trace(tmp_path,"quiet","E1")
    f=tmp_path/"traces"/"quiet_E1.jsonl.gz"
    with gzip.open(f,"rt",encoding="utf-8")as stream:
        records=[json.loads(row)for row in stream]
    record=next(r for k,r in records if k=="candidate")
    record["slot"] += 1
    with pytest.raises(ValueError,match="misplaced"):
        list(replay._framed([json.dumps(r)for r in records]))


def test_prior_known_bound_truth_does_not_use_future(tmp_path):
    for key in ("q3_thin","q3_wide"):
        g = _trace(tmp_path,key,"G1")
        e = _trace(tmp_path,key,"E1")
        assert panel.check_prefix(g,e) is None
        assert e[1]["action"]=="WAIT"
        damaged=deepcopy(e)
        damaged[1]["action"]="SEND"
        damaged[1]["why"]="EARLY"
        damaged[1]["sent"]=damaged[1]["certified"]
        with pytest.raises(ValueError):
            panel.check_prefix(g,damaged)
