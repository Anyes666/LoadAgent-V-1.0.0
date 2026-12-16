"""Native synthetic teaching-gauge regressions. No business inputs are required."""
import gzip
import json

import pytest

from experiments.linyi_cargo_evidence.unit_probe import run_probe
from experiments.linyi_cargo_fit.inputs import digest


def test_native_gauges_record_independent_results_and_continue(tmp_path):
    uniform = [(400, 300, 260, n) for n in range(1, 10)]
    edge_cases = [(399, 371, 260, 3), (400, 320, 202, 2), (200, 160, 260, 2), (400, 320, 203, 2)]
    out = tmp_path/"gauges"
    report = run_probe(out, uniform + edge_cases)
    assert report == json.loads((out/"unit_probe.json").read_text(encoding="utf-8"))
    assert report["case_count"] == 13
    assert report["enterprise_runs"] == report["full_scene_runs"] == 0
    trace_file = out/report["trace_file"]
    assert report["sha256"][trace_file.name] == digest(trace_file)
    with gzip.open(trace_file, "rt", encoding="utf-8") as stream:
        records = [json.loads(row) for row in stream]
    for n, (case, raw) in enumerate(zip(report["cases"][:9], records[:9], strict=True), start=1):
        assert case["status"] == "PASS"
        assert case["native"]["completed"] == ["ISSUE", "ASSEMBLE", "RECYCLE", "FILM"]
        assert case["checks"]["grasp"]["metrics"]["vacuum_cases"] == n
        assert case["checks"]["carton_clearance"]["metrics"]["carton_pairs"] == n*(n-1)//2
        assert case["checks"]["grip_boxes"]["metrics"]["vacuum_head_carton_pairs"] > 0
        assert case["checks"]["film_courses"]["metrics"]["wraps_per_cycle"] == 6
        assert case["checks"]["label"]["metrics"]["label_cycles"] == 1
        assert len([leg for leg in raw["legs"] if leg[9] == "PRINT_PRESS"]) == 1
        assert len([c for c in raw["couplings"] if c[6] == "VACUUM"]) == n
        assert len(case["piece_results"]) == n
        assert all(p["status"] == "PASS" and p["cup_count"] == 4 for p in case["piece_results"])
    odd, too_short, narrow, final = report["cases"][9:]
    assert odd["native"]["status"] == "PASS" and odd["status"] == "FAIL"
    assert odd["checks"]["grasp"]["status"] == odd["checks"]["label"]["status"] == "FAIL"
    assert odd["label_delta_y_mm"] == 0.5
    assert all(p["source_delta_mm"] == p["destination_delta_mm"] == [0.5, 0, 0]
               and p["attachment"]["status"] == "PASS" for p in odd["piece_results"])
    assert too_short["native"]["failed_stage"] == "FILM"
    assert "wrap span outside nominal course" in too_short["native"]["reason"]
    assert too_short["checks"]["grasp"]["status"] == "PASS"
    assert too_short["checks"]["film_courses"]["status"] == too_short["checks"]["label"]["status"] == "NOT_RUN"
    assert not any(leg[9] == "PRINT_PRESS" for leg in records[10]["legs"])
    assert narrow["native"]["status"] == "PASS" and narrow["status"] == "FAIL"
    assert all(p["min_rim_edge_margin_mm"] < 0 and p["status"] == "FAIL" for p in narrow["piece_results"])
    assert final["status"] == "PASS" and final["label_delta_y_mm"] == 0
    with pytest.raises(FileExistsError):
        run_probe(out, uniform)


@pytest.mark.parametrize("case", [(400, 300, 260, 10), (800, 900, 260, 2), (400, False, 260, 1)])
def test_invalid_unit_contract_is_rejected_before_creating_batch(tmp_path, case):
    out = tmp_path/"invalid"
    with pytest.raises(ValueError):
        run_probe(out, [case])
    assert not out.exists()
