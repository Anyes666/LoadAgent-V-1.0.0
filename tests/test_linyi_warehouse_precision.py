"""Synthetic regression only. Neither a business database nor an AnyLogic GUI is required."""
import gzip
import json
from pathlib import Path

import pytest
from lxml import etree as xml

from experiments.linyi_automation import make
from experiments.linyi_cargo_evidence.unit_probe import run_probe
from experiments.linyi_cargo_fit.inputs import AUTO, digest, read
from experiments.linyi_warehouse import precision


def _rows(out, report):
    path = out / report["trace_file"]
    assert digest(path) == report["sha256"][path.name]
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _fixed_legs(row):
    return [s for s in row["legs"] if s[0] not in ("GRIP", "LABEL") and "#" not in s[0]]


def test_native_centres_and_all_four_stages(tmp_path):
    gauges = [(400, 300, 260, 9), (399, 371, 261, 3), (451, 371, 261, 4),
              (399, 370, 261, 2), (400, 300, 225, 2), (400, 320, 202, 2), (200, 160, 260, 2)]
    before, after = tmp_path / "original", tmp_path / "corrected"
    old, new = run_probe(before, gauges), precision.unit_probe(after, gauges)
    assert new == read(after / "unit_probe.json")
    assert new["case_count"] == 7 and new["passed"] == 5
    assert new["enterprise_runs"] == new["full_scene_runs"] == 0
    assert new["sha256"]["UnitProbe.java"] == digest(after / "UnitProbe.java")
    assert new["sha256"]["PrecisionTrace.java.txt"] == digest(precision.TRACE)
    assert new["sha256"]["precision.py"] == digest(Path(precision.__file__))
    original, corrected = _rows(before, old), _rows(after, new)
    assert [c["label_delta_y_mm"] for c in old["cases"][1:4]] == [0.5, 1.0, 0.5]
    assert json.dumps(original[0]) == json.dumps(corrected[0])
    for left, right in zip(original, corrected, strict=True):
        assert left["ops"] == right["ops"] and left["couplings"] == right["couplings"]
        assert left["completed"] == right["completed"]
        assert _fixed_legs(left) == _fixed_legs(right)
        for a, b in zip(left["legs"], right["legs"], strict=True):
            assert a[:3] == b[:3] and a[9:] == b[9:]
            assert all(type(x) is int or (type(x) is float and x % 1 == .5) for x in b[3:9])

    geom = read(AUTO / "scene.json")["geom"]
    for row, case in zip(corrected[:5], new["cases"][:5], strict=True):
        assert row["completed"] == ["ISSUE", "ASSEMBLE", "RECYCLE", "FILM"]
        assert case["status"] == "PASS" and case["label_delta_y_mm"] == 0
        assert all(check["status"] == "PASS" for check in case["checks"].values())
        assert len(case["piece_results"]) == case["pieces"]
        for item in case["piece_results"]:
            assert item["source_delta_mm"] == item["destination_delta_mm"] == [0, 0, 0]
            assert item["attachment"]["status"] == "PASS" and item["max_top_gap_mm"] == 0
        d, w, h = case["article_mm"]
        press, = (s for s in row["legs"] if s[9] == "PRINT_PRESS")
        expected = [geom["wrap"][0] - (1000//w - 1)*w/2, geom["wrap"][1] - (1200//d)*d/2,
                    geom["conveyor"] + 150 + h/2]
        assert press[3:6] == press[6:9] == expected

    low, narrow = new["cases"][-2:]
    assert low["native"]["failed_stage"] == "FILM" and "wrap span outside" in low["native"]["reason"]
    assert low["checks"]["label"]["status"] == "NOT_RUN"
    assert not any(s[9] == "PRINT_PRESS" for s in corrected[-2]["legs"])
    assert narrow["native"]["status"] == "PASS" and narrow["status"] == "FAIL"
    assert all(p["status"] == "FAIL" and p["min_rim_edge_margin_mm"] < 0 for p in narrow["piece_results"])
    with pytest.raises(FileExistsError):
        precision.unit_probe(after, gauges)


def test_project_replaces_only_the_two_code_fragments(tmp_path):
    before = tmp_path / "before"
    before.mkdir()
    base = make.make(before)
    model = precision.corrected_project(tmp_path / "after")
    assert (before / "building.json").read_bytes() == (model.parent / "building.json").read_bytes()
    built = xml.parse(str(model)).find(".//AdditionalClassCode").text
    assert built.startswith(precision.source())
    old_view = precision._frozen(AUTO / "View.java.txt").split("/*BUILDING_INPUT*/")
    new_view = precision.view_source().split("/*BUILDING_INPUT*/")
    assert len(new_view) == 2 and all(fragment in built for fragment in new_view)
    restored = model.read_bytes().replace(precision.source().encode(), (AUTO / "Facility.java.txt").read_bytes())
    for old, new in zip(old_view, new_view, strict=True):
        restored = restored.replace(new.encode(), old.encode())
    assert restored == base.read_bytes()
    with pytest.raises(FileExistsError):
        precision.corrected_project(model.parent)


@pytest.mark.parametrize("name", ["Facility.java.txt", "View.java.txt", "scene.json"])
def test_reject_changed_baseline(tmp_path, name):
    fake = tmp_path / name
    fake.write_bytes((AUTO / name).read_bytes() + b" ")
    with pytest.raises(ValueError, match="SHA-256"):
        precision._frozen(fake)


def test_handover_scene_pin_only_applies_to_teaching_source(tmp_path, monkeypatch):
    source = AUTO / "scene.json"
    assert digest(source) == precision.TEACHING_SCENE_SHA256
    assert json.loads(precision._frozen(source))["source"] == "SYNTHETIC_TRAINING"

    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="SHA-256"):
        precision._frozen(copy)

    monkeypatch.setattr(precision, "AUTO", tmp_path)
    copy.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="SHA-256"):
        precision._frozen(copy)


@pytest.mark.parametrize("cases", [[], [(False, 300, 250, 2)], [(400, 300, 260, 10)], [(800, 900, 260, 2)]])
def test_invalid_gauges_do_not_create_batch(tmp_path, cases):
    with pytest.raises(ValueError):
        precision.unit_probe(tmp_path / "invalid", cases)
    assert not (tmp_path / "invalid").exists()
