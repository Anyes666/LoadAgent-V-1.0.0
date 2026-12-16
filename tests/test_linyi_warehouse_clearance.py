"""The same two synthetic ledgers before and after the independent cap relocation."""
import builtins
import gzip
import json
from copy import deepcopy

import pytest

from experiments.linyi_automation import building as base, physics_review, rotary_review
from experiments.linyi_warehouse import chain, clearance as cap, precision


@pytest.fixture(scope="module")
def comparison(tmp_path_factory):
    root = tmp_path_factory.mktemp("clearance")
    old, new = root/"old", root/"new"
    original = chain.probe(old, [(799, 671, 560, 1), (879, 739, 616, 1)])
    teaching = cap.read(cap.AUTO/"scene.json")
    frozen = {f.name: cap.digest(f) for f in old.iterdir() if f.is_file()}
    original_import = builtins.__import__
    revised = cap.recheck(new, old)
    assert revised == cap.read(new/"clearance_probe.json")
    assert frozen == {f.name: cap.digest(f) for f in old.iterdir() if f.is_file()}
    assert builtins.__import__ is original_import and rotary_review.building is base.building
    assert physics_review.carton_position is not chain.line._center
    with gzip.open(new/revised["trace_file"], "rt", encoding="utf-8") as stream:
        rows = [json.loads(s) for s in stream]
    assert cap.digest(new/revised["trace_file"]) == frozen[original["trace_file"]]
    return root, teaching, rows, original, revised


def test_original_strikes_retained_and_new_join_is_continuous(comparison):
    _, teaching, rows, original, revised = comparison
    assert original["passed"] == revised["original_passed"] == 0
    assert revised["passed"] == 2 and revised["native_runs_this_recheck"] == 0
    for i, (before, after) in enumerate(zip(original["cases"], revised["cases"], strict=True)):
        evidence = after["checks"]["mount"]["metrics"]
        assert after["before"]["failures"]["components"] == before["checks"]["components"]["reason"]
        assert "pressGuide[0] / fixed[8077]" in before["checks"]["components"]["reason"]
        assert evidence["original_first_witness"]["time_s"] == pytest.approx([324.941690, 324.801545][i], abs=1e-6)
        assert evidence["original_peak_endpoint_overlap_mm"] == [228, 13.5, [8, 27][i]]
        assert evidence["revised_cap_collision_segments"] == 0
        assert evidence["guide_rail_min_height_mm"] == [109, 81][i]
        assert evidence["guide_rail_min_width_mm"] == 228
        for level in ("low_detail", "high_detail"):
            assert evidence[level]["slide_gap_mm"] == 14.5
            assert evidence[level]["magazine_gap_mm"] == 24.5
            assert evidence[level]["cap_support_mm2"] == 115420
        assert set(before["checks"]) < set(after["checks"])
        assert all(check["status"] == "PASS" for check in after["checks"].values())
        scene = chain._scene(teaching, rows[i]["sample"])
        # The two local imports inside the unchanged physics and line reviewers
        # see the revised plant as well. The imported teaching module stays old.
        assert (after["checks"]["conveyors"]["metrics"]["structure_low"]["static_components"]
                == before["checks"]["conveyors"]["metrics"]["structure_low"]["static_components"]+1)
        with pytest.raises(ValueError, match=r"fixed\[8077\]"):
            rotary_review.review(scene, rows[i])


def test_project_and_both_detail_levels_share_cap(comparison):
    root, scene, _, _, revised = comparison
    project = cap.corrected_project(root/"revised")
    blocks = project.parent/"building.json"
    assert cap.digest(blocks) == revised["teaching_assets_sha256"]["building.json"]
    assert cap.read(blocks) == cap.assets(scene, False)
    text = project.read_text(encoding="utf-8")
    assert cap._literal(blocks.read_text(encoding="utf-8")) in text and precision.source() in text
    with pytest.raises(FileExistsError):
        cap.corrected_project(project.parent)
    assert all(level["penetration_count"] == 0 for level in cap.layout_review(scene).values())
    for detail in (False, True):
        before = base.assets(scene, detail)
        after = cap.assets(scene, detail)
        assert before["templates"] == after["templates"] and before["plan"] == after["plan"]
        index = cap._index(after["plant"], cap.CAP)
        assert tuple(after["plant"][index][:6]) == (16200, 19192, 998, 1164, 135, 27)
        if detail:
            assert index == cap._index(before["plant"], cap.OLD_CAP)
            after["plant"][index][1] += 28
        else:
            after["plant"].pop(index)
        assert after == before


def test_disconnected_guide_and_new_obstacle_are_rejected(comparison):
    _, teaching, rows, _, _ = comparison
    model = cap.assets(teaching)
    model["plant"].append([16200, 19190, 1010, 12, 14, 8, 0, "structure"])
    with pytest.raises(ValueError, match="penetrates"):
        cap._structure(teaching, model)
    bad = deepcopy(rows[0])
    for leg in bad["legs"]:
        if leg[0] == "LABEL":
            leg[5] += 400
            leg[8] += 400
    with pytest.raises(ValueError, match="lost its rail contact"):
        cap.mount_review(teaching, bad)
