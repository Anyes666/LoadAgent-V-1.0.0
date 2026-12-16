"""Single-pallet Java gauges and negative checks against preserved synthetic records."""
import gzip
import json
from copy import deepcopy

import pytest

from experiments.linyi_automation import physics_review as physics
from experiments.linyi_warehouse import chain


@pytest.fixture(scope="module")
def gauges(tmp_path_factory):
    root = tmp_path_factory.mktemp("chain")/"gauges"
    original_centre = physics.carton_position
    report = chain.probe(root, [(451, 371, 261, 3), (400, 300, 260, 9),
                                (400, 300, 202, 1), (200, 160, 260, 1)])
    assert physics.carton_position is original_centre
    assert report == json.loads((root/"chain_probe.json").read_text(encoding="utf-8"))
    traces = root/report["trace_file"]
    assert report["sha256"][traces.name] == chain.digest(traces)
    with gzip.open(traces, "rt", encoding="utf-8") as stream:
        rows = [json.loads(s) for s in stream]
    teaching = json.loads(chain.precision._frozen(chain.AUTO/"scene.json"))
    with pytest.raises(FileExistsError):
        chain.probe(root, [(400, 300, 260, 1)])
    return report, rows, chain._scene(teaching, rows[0]["sample"])


def test_independent_bays_and_partial_trace(gauges):
    report, rows, _ = gauges
    assert report["case_count"] == len(rows) == 4 and report["passed"] == 2
    assert report["anylogic_runs"] == report["enterprise_runs"] == report["full_scene_runs"] == 0
    for bay, case in enumerate(report["cases"][:2]):
        assert case["bay"] == bay and case["status"] == "PASS"
        assert case["native"]["completed"] == list(chain.UNIT_STAGES)
        assert case["native"]["truck_completed"] == list(chain.TRUCK_STAGES)
        assert all(c["status"] == "PASS" for c in case["checks"].values())
        assert len(case["piece_results"]) == case["pieces"] and case["label_delta_y_mm"] == 0
        assert all(p["source_delta_mm"] == p["destination_delta_mm"] == [0, 0, 0]
                   and p["attachment"]["status"] == "PASS" for p in case["piece_results"])
        checks = case["checks"]
        relay = checks["relay"]["metrics"]
        assert relay["staged_s"] > 0 and relay["landing_s"] > 0 and relay["truck_sync_samples"] > 0
        assert [name for name, _, _ in relay["supports"]] == [
            "PAD", f"C{bay+1}", f"G{bay+1}", "BS001.1", f"G{bay+1}", f"LAND{bay+1}", f"F{bay+1}", "T01"]
        assert all(a[2] == b[1] for a, b in zip(relay["supports"], relay["supports"][1:]))
        mechanics = checks["mechanics"]["metrics"]
        assert mechanics["handoffs"]["exit_couplings"] == 1
        volumes = mechanics["continuous_volumes"]
        assert volumes["fork_material_narrowphase_pairs"] > 0
        assert volumes["template_bearing_areas"]["F_mm2"] > 0
        assert checks["speed"]["metrics"]["checked_legs"] > 0
        assert checks["speed"]["metrics"]["timed_legs"] > 0
        assert checks["ledger"]["metrics"]["last_exit"] == relay["exit_s"]
    rejected, narrow = report["cases"][2:]
    assert rejected["native"]["failed_stage"] == "FILM" and rejected["status"] == "FAIL"
    assert rejected["checks"]["grasp"]["status"] == "PASS"
    assert rejected["checks"]["mechanics"]["status"] == "NOT_RUN"
    assert not any(leg[9] == "ON_BOARD" for leg in rows[2]["legs"])
    assert narrow["native"]["status"] == "PASS" and narrow["status"] == "FAIL"
    assert narrow["piece_results"][0]["min_rim_edge_margin_mm"] < 0


def test_mutated_handoffs_time_and_departure_fail(gauges):
    _, originals, scene = gauges
    row = deepcopy(originals[0])
    next(c for c in row["couplings"] if c[-1] == "LOAD")[2] -= 1
    with pytest.raises(physics.MechanicalError, match="正叉"):
        chain._physics_review()(scene, row)
    row = deepcopy(originals[0])
    next(s for s in row["legs"] if s[9] == "ON_BOARD")[7] += 0.5
    with pytest.raises(ValueError, match="lost support"):
        chain._relay(scene, row)
    row = deepcopy(originals[0])
    next(s for s in row["legs"] if s[9] == "INSERT")[2] -= 1
    with pytest.raises(ValueError, match="speed"):
        chain._speed(scene, row)
    row = deepcopy(originals[0])
    next(s for s in row["legs"] if s[9] == "LIFT_CASE")[2] -= 1
    with pytest.raises(ValueError, match="timed actuator"):
        chain._speed(scene, row)
    row = deepcopy(originals[0])
    row["couplings"].pop(0)
    with pytest.raises(ValueError, match="attachment"):
        chain._relay(scene, row)


def test_weighted_centres_keep_half_mm_and_exact_support_boundary():
    symmetric = chain.support_margins([451, 371, 261], [10, 10, 10, 10], tare_g=0)
    assert symmetric["status"] == "PASS" and symmetric["centroid_mm"] == [0, 0]
    one = chain.support_margins([451, 371, 261], [10], tare_g=0)
    assert one["centroid_mm"] == [-185.5, -225.5]
    edge = chain.support_margins([600, 300, 261], [23], tare_g=1)
    assert edge["status"] == "FAIL" and edge["min_margin_mm"] == 0
    assert chain.support_margins([600, 300, 261], [23], tare_g=2)["status"] == "PASS"
    with pytest.raises(ValueError):
        chain.support_margins([600, 300, 261], [False])


@pytest.mark.parametrize("cases", [[], [(400, 300, 260, 10)], [(800, 900, 260, 2)], [(400, False, 260, 1)]])
def test_invalid_gauges_do_not_create_files(tmp_path, cases):
    out = tmp_path/"invalid"
    with pytest.raises(ValueError):
        chain.probe(out, cases)
    assert not out.exists()
