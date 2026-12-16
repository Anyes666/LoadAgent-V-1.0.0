"""Synthetic tests for exact-name, waybill-level reference comparisons."""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from experiments.linyi_cargo_fit import history_check as history


def test_history_comparison_deduplication_support_and_privacy(monkeypatch):
    def item(name, weight, volume, pieces=1, cancelled=False):
        return name, cancelled, history._number(pieces), history._number(weight), history._number(volume)

    f01 = [
        (f"raw-id-{i}", item("PrivateWidget", i, f"{i / 10:.1f}"))
        for i in range(1, 21)
    ]
    f02 = [
        f01[0],
        ("raw-id-a", item("PrivateWidget", 500, 50)),
        ("raw-id-a", item("PrivateWidget", 600, 60)),
        ("raw-id-b", item("PrivateWidget*", 10, 1)),
        ("raw-id-c", item("PrivateNoUnits", 10, 0)),
        ("raw-id-d", item("PrivateWidget", 1000, 100, cancelled=True)),
    ]

    def read_source(source, _path, _sha, counts):
        rows = {"F01": f01, "F02": f02}.get(source, [])
        counts.update(waybill_rows=len(rows), cancelled_rows=sum(fields[1] for _, fields in rows))
        return iter(rows)

    monkeypatch.setattr(history, "_read_source", read_source)
    monkeypatch.setattr(history, "COHORT_SIZE", 6)
    cohort = [
        ("Private\u2003Widget", "3.90", "3.810", 2),
        ("PrivateWidget", "39", ".38", 2),
        ("PrivateWidget*", 10, 1, 1),
        ("PrivateNoUnits", 10, 1, 1),
        ("PrivateWidget", 10, 1, "1.2"),
        ("privateWidget", 10, 1, 1),
    ]
    orders = {
        f"private-key-{i}": dict(name_for_rules=name, weight_raw=weight, volume_raw=volume, pieces=pieces)
        for i, (name, weight, volume, pieces) in enumerate(cohort, 1)
    }
    aliases = {key: f"C{i:04d}" for i, key in enumerate(orders, 1)}
    pinned = dict.fromkeys(history.SOURCE_DAY_LIMITS, (None, None))
    summary, details = history.analyze_history(dict(orders=orders, alias=aliases), pinned)

    assert summary["duplicate_waybill_rows_beyond_first"] == 2
    assert summary["conflicting_waybill_ids_excluded"] == 1
    assert summary["historical_waybills_with_name_and_both_valid_measures"] == 21
    assert summary["status_counts"] == {
        "IN_RANGE_BOTH": 1, "OUTSIDE_EITHER": 1, "LOW_SUPPORT": 1, "NO_REFERENCE": 2, "INVALID_CURRENT": 1,
    }
    assert details["C0001"] == {
        "same_name_waybills": 20,
        "usable_reference_waybills": 20,
        "weight_kg_per_piece_p05_p95": [1.95, 19.05],
        "volume_m3_per_piece_p05_p95": [0.195, 1.905],
        "weight_position": "IN_RANGE",
        "volume_position": "IN_RANGE",
        "status": "IN_RANGE_BOTH",
    }
    assert (details["C0002"]["weight_position"], details["C0002"]["volume_position"]) == ("ABOVE", "BELOW")
    assert details["C0003"]["weight_kg_per_piece_p05_p95"] is None
    assert details["C0004"]["same_name_waybills"] == 1 and details["C0004"]["usable_reference_waybills"] == 0
    payload = json.dumps([summary, details], allow_nan=False)
    assert not any(secret in payload for secret in ("PrivateWidget", "PrivateNoUnits", "raw-id", "private-key"))


def test_source_identity_scope_and_structural_exclusions_without_files(monkeypatch):
    workbook = MagicMock()
    workbook.sheetnames = ["运单列表"]
    sheet = workbook["运单列表"]
    sheet.values = iter([history.FIELDS])
    sheet.iter_rows.return_value = iter([
        (1, "synthetic-1", "已签收", "Test Item", 2, 3, 0.1, datetime(2025, 7, 1)),
        ("合计", "synthetic-footer", "", "", 2, 3, 0.1, datetime(2025, 7, 1)),
        (2, "synthetic-2", "已作废", "Test Item", 3, 4, 0.2, "2025-07-04 01:00:00"),
        (3, "synthetic-3", "已签收", "Test Item", 4, 5, 0.3, "2025-07-05 01:00:00"),
    ])
    data = b"synthetic xlsx bytes"
    monkeypatch.setattr(history, "PRIVATE", Path.cwd())
    monkeypatch.setattr(Path, "read_bytes", lambda _: data)
    monkeypatch.setattr(history.openpyxl, "load_workbook", lambda *args, **kwargs: workbook)
    source = Path.cwd() / "synthetic.xlsx"
    with pytest.raises(ValueError, match="hash mismatch"):
        list(history._read_source("F01", source, "bad", {}))
    counts = dict.fromkeys(("rows_after_header", "non_waybill_rows", "outside_source_date_or_invalid",
                            "waybill_rows", "cancelled_rows"), 0)
    rows = list(history._read_source("F01", source, hashlib.sha256(data).hexdigest(), counts))
    assert [(bill, fields[:2]) for bill, fields in rows] == [
        ("synthetic-1", ("TestItem", False)),
        ("synthetic-2", ("TestItem", True)),
    ]
    assert counts == {
        "rows_after_header": 4, "non_waybill_rows": 1, "outside_source_date_or_invalid": 1,
        "waybill_rows": 2, "cancelled_rows": 1,
    }
    workbook.close.assert_called_once()
