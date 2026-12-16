"""Synthetic LOAD-only control, rejected row and revised row."""
from copy import deepcopy
import json

import pytest

from experiments.linyi_warehouse import dockcycle as dock


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    root = tmp_path_factory.mktemp("dockcycle")
    fixture = dock.AUTO/"scene.json"
    scene = json.loads(dock.precision._frozen(fixture))
    all_cases = list(dock._samples(scene))
    selected = [all_cases[i] for i in (0, 1, 15, 16, 28)]
    raw, _ = dock._run(root, fixture, selected)
    models = {detail: dock.clearance.assets(scene, detail) for detail in (False, True)}
    rows = [json.loads(s) for s in raw.read_text(encoding="utf-8").splitlines()]
    results = [dock._review(scene, spec, row, models) for spec, row in zip(selected, rows, strict=True)]
    return scene, rows, results, models


def test_control_and_selected_hoist_durations(samples):
    _, rows, checks, _ = samples
    assert [r["duration_s"] for r in checks] == [80, 82, 82, 76, 52]
    assert checks[0]["timing"]["one_way_mm"] == 10730 and checks[0]["timing"]["side_shift_each_s"] == 4
    assert not checks[0]["high_detail"]["meets_50_mm"]
    for row in rows[1:]:
        assert not any(s[9] in ("SIDE_SHIFT", "CENTER") for s in row["legs"])
    assert [28+2*dock._travel(4630+d, 600) for d in dock.REVISED] == [82, 76, 72, 68, 62, 58, 52]


def test_wall_and_prior_pallet_clearances(samples):
    _, _, (_, old, first, second, last), _ = samples
    assert old["status"] == "FAIL"
    for level in ("low_detail", "high_detail"):
        assert old[level]["nominal_front_gap_mm"] == 50
        assert old[level]["front_component_gaps_mm"]["truck[2]"] == -6
        assert old[level]["front_component_gaps_mm"]["truck[3]"] == -18
        assert any("truck[3]" in s for s in old[level]["collisions_or_violations"])
        assert first[level]["physical_front_gap_mm"] == 82 and last[level]["rear_gap_mm"] == 750
        assert last[level]["prior_count"] == 6 and second[level]["prior_count"] == 1
        for result in (first, second, last):
            assert result[level]["status"] == "PASS"
            assert result[level]["door_side_gap_mm"] == 672 and result[level]["door_top_gap_mm"] == 740
            assert result[level]["fork_bearing_area_mm2"] > 0
        for result in (second, last):
            assert result[level]["prior_pallet_gap_mm"] == 50
            assert result[level]["fork_tip_to_prior_mm"] == 97
            assert result[level]["chassis_to_prior_mm"] == 1301


def test_changed_prior_position_motion_or_coupling_rejected(samples):
    scene, rows, _, models = samples
    collision = deepcopy(rows[-1])
    collision["sample"]["prior_depth_mm"][-1] -= 110
    result = dock._review(scene, collision["sample"], collision, models)
    assert result["status"] == "FAIL" and result["high_detail"]["fork_tip_to_prior_mm"] == -13
    assert any("seated[5]" in s for s in result["high_detail"]["collisions_or_violations"])
    bad = deepcopy(rows[2])
    bad["couplings"][0][2] += 1
    with pytest.raises(ValueError, match="pickup"):
        dock._motion(scene, bad)
    bad = deepcopy(rows[2])
    bad["duration_s"] -= 1
    with pytest.raises(ValueError, match="duration"):
        dock._motion(scene, bad)
