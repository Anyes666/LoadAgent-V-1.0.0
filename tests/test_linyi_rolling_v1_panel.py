"""Log, ordering and stage fences. No access to the controlled clocks."""
from pathlib import Path
from copy import deepcopy
import gzip

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import read
from experiments.linyi_six_recheck.journal import journal, read_trace
from experiments.linyi_rolling_v1.examples import fixtures
from experiments.linyi_rolling_v1.panel import _control_match, _record, _timing, invariance
from experiments.linyi_rolling_v1.review import validate
from experiments.linyi_rolling_v1.run import prerequisites
from experiments.linyi_rolling_v1.simulation import simulate

CLOCK = read(Path(__file__).parents[1]/"experiments/linyi_rolling_v1/design.json")["clock"]


@pytest.mark.parametrize("arm", ["G0","P","T0","J0","G1"])
def test_sealed_trace_roundtrip_and_privacy(arm, tmp_path):
    case, scans = fixtures()["q2_joint"]
    tr = tmp_path/"traces"
    tr.mkdir()
    path = tr/f"001A_{arm}.jsonl.gz"
    with journal(path) as emit:
        rows = simulate(case, scans, 1, CLOCK, arm, emit)
    ev, queries = read_trace(tmp_path, "001A", arm, scans, CLOCK["step"])
    _control_match(ev, rows, arm)
    out = validate(case, scans, 1, CLOCK, arm, ev, queries, Budget())
    stats = _record(case, scans, 1, CLOCK, ev, queries)
    assert all(stats[k] == v for k, v in out.items())
    with gzip.open(path, "rt") as fd:
        data = fd.read()
    for restricted in ('"scan"', '"registration"', '"waits"', '"longest"', '"synthetic_scans"'):
        assert restricted not in data
    with pytest.raises(ValueError, match="unrevealed"):
        read_trace(tmp_path, "001A", arm, [999999]*4, CLOCK["step"])
    changed = deepcopy(ev)
    changed[1]["action"] = "unreported"
    with pytest.raises(ValueError, match="mismatch"):
        _control_match(changed, ev, arm)


def test_unchanged_proof_is_not_a_forecast():
    case, scans = fixtures()["q3_wide"]
    e = simulate(case, scans, 1, CLOCK, "G1", lambda *_: None)
    t = simulate(case, scans, 1, CLOCK, "T0", lambda *_: None)
    assert invariance(e,t) == {"openings": [], "change": None}
    t[1]["action"] = "SEND"
    with pytest.raises(ValueError, match="first-divergence"):
        invariance(e,t)


def test_no_main_without_successful_predecessors():
    with pytest.raises(ValueError, match="missing"):
        prerequisites("main", None, {})
    with pytest.raises(ValueError, match="spurious"):
        prerequisites("small", "anything", {})


def test_report_units_and_nearest_rank():
    assert _timing([]) is None
    x = _timing([10,30,20,40])
    assert x["p95_ns"] == 40 and x["median_ns"] == x["mean_ns"] == 25
    assert x["total_ns"] == 100
