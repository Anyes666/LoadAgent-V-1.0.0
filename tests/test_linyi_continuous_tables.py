"""Exercise the table export using only tiny, sealed synthetic inputs."""

import csv
import json
from hashlib import sha256

import pytest

from experiments.linyi_continuous import tables


def _save(root, name, data, hashes):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    path.write_bytes(payload)
    hashes[name] = sha256(payload).hexdigest()


@pytest.fixture
def batch(tmp_path):
    source, public = (tmp_path / name / "FAKE_INPUTS" for name in ("source", "public"))
    box = dict(id="C0001.1", carrier="LOOSE", pieces=2, first=1, last=2, articleMm=[400, 400, 400],
               mm=[440, 440, 840], grid=[1, 1, 2], times={"LOAD": 88, "POSITION": 8, "PRESENT": 26},
               netG=201, grossG=201, tareG=0, declaredMm3=128000001)
    admitted = dict(id="C0001", lane="L01", stop="L01-P01", scans=[200], weightG=201,
                    declaredMm3=128000001, pieces=2, send=True, fit=[1] * len(tables.CODES),
                    checkUnsent=False, checkReason=None, units=[box], stock={},
                    clues={"group": "REMAINDER"}, article={"carrier": "LOOSE", "measuredTopLimitG": None},
                    steps=[[{"op": "UNLOAD", "seconds": 90}, {"op": "SCAN", "seconds": 8}], [], [], []],
                    unexported_waybill="test-source-waybill")
    held = dict(admitted, id="C0002", send=False, fit=[0] * len(tables.CODES), checkUnsent=True,
                checkReason="GENERIC", units=[], article={}, pieces=1, weightG=70,
                declaredMm3=100, scans=[300])
    fleet = [dict(code=code, mm=[2, 3, 4], note="  =1+1") for code in tables.CODES]
    orders = [dict(id=key, base=base, day=day, arrival_s=day * 86400 + sec) for key, base, day, sec in (
        ("C0001", "C0001", 0, 200), ("C0002", "C0002", 0, 300),
        ("D06-0001", "C0001", 6, 200), ("D07-0001", "C0001", 7, 200), ("D14-0001", "C0002", 14, 300),
    )]
    manifest = dict(status="SUCCESS", mode="inputs", run_id=source.name, private_hashes={}, outputs={})
    for key, data in {
        "templates": [admitted, held],
        "pieces": [dict(ticket="C0001", piece=i, unit="C0001.1", weightG=101 if i == 1 else 100,
                        declaredMm3=64000001 if i == 1 else 64000000) for i in (1, 2)]
                  + [dict(ticket="C0002", piece=1, weightG=70, declaredMm3=100, unit=None)],
        "orders": orders,
        "row_index": {b["id"]: dict(source="F11", opened_s=100, name_group="REMAINDER", row=99)
                      for b in (admitted, held)},
        "model": {"fleet": fleet},
    }.items():
        _save(source, key + ".json", data, manifest["private_hashes"])
    for key, data in {
        "vehicles.json": {"templates": fleet},
        "dataset.json": {"reasons": {"GENERIC": 1}, "total": len(orders), "windows": [7, 14, 30],
                         "days": [{"tickets": sum(o["day"] == i for o in orders)} for i in range(30)]},
        "lineage.json": {"totals": {"tickets": 2, "pieces": 3}},
        "support.json": {"anchor": "2026-04-01", "development_seed": 123},
        "history.json": {"control": {"transferred": 1}},
        tables.TAIL: {"downstream": dict(setupS=300, receiptS=180, unloadPerUnitS=90)},
    }.items():
        _save(public, key, data, manifest["outputs"])
    (public / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source, public, tmp_path / "private" / "tables"


def _read(out, name):
    path = out / tables.NAMES[name]
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def test_export_links_counts_times_and_dictionary(batch):
    source, public, out = batch
    summary = tables.export(source, public, out)
    assert {key: summary[key] for key in ("templates", "pieces", "units", "orders", "vehicles")} == dict(
        templates=2, pieces=3, units=1, orders=5, vehicles=15)
    assert summary["check_unsent"] == 1 and summary["prefix_orders"] == {7: 3, 14: 4, 30: 5}
    _, (admitted, held) = _read(out, "templates")
    assert admitted["opened_at"] == "2026-04-01T00:01:40+08:00"
    assert admitted["estimated_arrival_s"] == "200"
    assert admitted["actual_arrival_s"] == admitted["measured_top_limit_g"] == ""
    assert admitted["origin_unload_s"] == "90" and admitted["intake_s"] == "98"
    assert admitted["fit_contract_4200"] == "1" and held["fit_slot_17500"] == "0"
    assert held["check_reason"] == "GENERIC" and held["nominal_load_x0_s"] == ""
    assert "test-source-waybill" not in (out / tables.NAMES["templates"]).read_text(encoding="utf-8-sig")
    _, (box,) = _read(out, "units")
    assert box["nominal_load_x0_s"] == admitted["nominal_load_x0_s"] == "202"
    assert box["destination_unload_marginal_s"] == "90"
    _, pieces = _read(out, "pieces")
    assert pieces[0]["unit_id"] == box["unit_id"] and pieces[-1]["unit_id"] == ""
    _, orders = _read(out, "orders")
    assert [r["in_7d"] for r in orders] == ["1", "1", "1", "0", "0"]
    _, vehicles = _read(out, "vehicles")
    assert vehicles[0]["note"] == "'  =1+1"
    _, dictionary = _read(out, "dictionary")
    assert len(dictionary) == summary["dictionary"]
    for table, filename in tables.NAMES.items():
        cols, _ = _read(out, table)
        assert cols == [entry["field"] for entry in dictionary if entry["table"] == filename]
    assert all(row["source"] and row["unit"] and row["meaning"] for row in dictionary)
    assert "deadline_s" in (out / "使用说明.md").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        tables.export(source, public, out)


def test_export_rejects_changed_sealed_input_before_writing(batch):
    source, public, out = batch
    (source / "pieces.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="pieces.json"):
        tables.export(source, public, out)
    assert not out.exists()


def test_export_rejects_duplicate_instances_even_with_new_hash(batch):
    source, public, out = batch
    manifest_path = public / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    rows = json.loads((source / "orders.json").read_bytes())
    rows[-1]["id"] = rows[-2]["id"]
    _save(source, "orders.json", rows, manifest["private_hashes"])
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="重复主键"):
        tables.export(source, public, out)
    assert not out.exists()
