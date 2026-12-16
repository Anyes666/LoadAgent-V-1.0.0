import csv
from hashlib import sha256
import json

import openpyxl
import pytest

from experiments.linyi_warehouse import road


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def proxy_files(tmp_path, monkeypatch):
    root = tmp_path / "workbench"
    enterprise = tmp_path / "controlled"
    enterprise.mkdir()
    mapping = root / road.POINT_MAP
    mapping.parent.mkdir(parents=True)
    with mapping.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("到达部门原标签", "研究点号"))
        writer.writerows((("mock exact", "L01-P01"), ("mock second", "L01-P02"), ("mock empty", "L02-P01")))
    inventory = root / road.INVENTORY
    inventory.parent.mkdir(parents=True)

    monkeypatch.setattr(road, "ROOT", root)
    monkeypatch.setattr(road, "ENTERPRISE", enterprise)
    monkeypatch.setattr(road, "FIT", root)

    def setup(first, second):
        hashes = {"stop_mapping": _digest(mapping)}
        records = []
        for source, rows in (("F09", first), ("F10", second)):
            book = openpyxl.Workbook()
            sheet = book.active
            sheet.append(("发车批次", "发车部门", "到达部门", "发车时间", "到达时间", "卸车完成时间"))
            for row in rows:
                sheet.append(row)
            path = enterprise / f"mock-{source[1:]}.xlsx"
            book.save(path)
            book.close()
            hashes[source] = _digest(path)
            records.append({"source": source, "file": path.name, "sha256": hashes[source]})
        inventory.write_text(json.dumps(records), encoding="utf-8")
        hashes["r32_inventory"] = _digest(inventory)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"status": "SUCCESS", "data_hash": hashes}), encoding="utf-8")
        monkeypatch.setattr(road, "FIT_PIN", _digest(manifest))
        aliases = set()

        def pin(alias, path, expected=None, origin="derived, controlled"):
            assert origin and expected == _digest(path)
            assert alias not in aliases
            aliases.add(alias)
            return path

        return pin, aliases

    return setup


def test_proxies_keep_exact_labels_positive_pairs_and_temporal_coverage(proxy_files):
    first = [
        ("mock-1", "mock origin", "mock exact", "2026-03-31 23:00:00", "2026-03-31 23:00:04", "2026-03-31 23:00:05"),
        ("mock-2", "mock origin", "mock exact ", "2026-03-31 19:00:00", "2026-03-31 19:01:01", None),
        ("mock-3", "mock origin", "mock exact", "2026-04-01 00:00:00", "2026-04-01 00:00:00", None),
        ("mock-4", "mock origin", "mock second", "2026-04-01 12:00:00", "invalid", None),
        (None, "mock origin", "mock exact", "2026-04-02 19:00:00", "2026-04-02 19:01:01", None),
    ]
    second = [
        ("mock-5", "another mock origin", "mock exact", "2026-03-31 23:59:58", "2026-04-01 00:00:03", "2026-04-01 00:00:03"),
        ("mock-6", "mock origin", "mock exact", "2026-04-01 12:00:00", "2026-04-01 11:59:00", None),
    ]
    pin, aliases = proxy_files(first, second)
    results = road.proxies(pin)
    assert aliases == {"road_fit_manifest", "road_inventory", "road_point_map", "road_F09", "road_F10"}
    point = results["L01-P01"]
    assert (point["registered_n"], point["n"], point["missing_or_nonpositive_n"]) == (4, 2, 2)
    assert (point["min_s"], point["median_s"], point["max_s"]) == (4, 5, 5)
    assert point["departure_before_cutoff_n"] == 2
    assert point["paired_before_cutoff_n"] == 1
    assert point["origin_department_n"] == point["arrival_to_unload_zero_1s_n"] == 2
    assert point["unit"] == "s"
    assert results["L01-P02"]["registered_n"] == 1
    assert results["L01-P02"]["median_s"] is None
    assert results["L02-P01"]["evidence"] == "NO_VALID_REGISTRATION_PAIR"
    assert results["L02-P01"]["registered_n"] == 0
    assert "mock" not in json.dumps(results)


def test_proxies_reject_ambiguous_duplicate_batch_across_sources(proxy_files):
    row = ("mock repeated batch", "mock origin", "mock exact", None, None, None)
    pin, _ = proxy_files([row], [row])
    with pytest.raises(ValueError, match="duplicate vehicle registration batch"):
        road.proxies(pin)
