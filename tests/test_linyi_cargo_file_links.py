"""Synthetic reconciliation checks. These tests open no private workbooks."""
import json
from datetime import datetime

import pytest

from experiments.linyi_cargo_fit.file_links import _cohort, _sheet


HEADER = ("运单号", "货号", "开单时间", "到站", "货物名称", "件数", "重量", "体积", "货到打卡", None)
ORDER = ("B-001", "C-001", "2026-04-01 10:00:00", "office", "item", 5, 8, 0.3, None, None)
OPENED = datetime(2026, 4, 1, 10)
DETAIL = ("运单号", "开单时间", "到站", "货物名称", "件数", "重量(KG)", "体积", "装车时间", "入库时间")


def audit(rows, source="F01", header=1, footer=False):
    stat, bills, cargo, signatures = _cohort(iter([HEADER, ORDER]), {"id": {"row": 2}})
    assert stat["unique_signatures"] == stat["waybills"] == 1
    frozen = dict(header=header, rows=len(rows), valid=len(rows)-header-int(footer),
                  nonrecord_rows=[len(rows)] if footer else [], blank_rows=[])
    summary, _ = _sheet(iter(rows), source, frozen, bills, cargo, signatures)
    public = json.dumps(summary, allow_nan=False)
    assert all(x not in public for x in ("B-001", "C-001", "office", "item", "2026-04-01"))
    return summary


def test_precise_waybill_and_complete_signature_required():
    def record(key, volume):
        return (key, OPENED, "office", "item", 5, "8.0", volume, OPENED, OPENED)

    conflict = audit([DETAIL, record("B-001", 0.4), record("B-002", 0.3), record("B-003", None)])
    assert conflict["exact_waybill_orders"] == conflict["strong_signature_orders"] == 1
    assert conflict["incomplete_signatures"] == 1
    assert conflict["direct_orders"] == 0 and not any(conflict["recovered_orders"].values())
    linked = audit([DETAIL, record(" B-001 ", "0.30")])
    assert linked["direct_orders"] == linked["recovered_orders"]["loading"] == 1
    assert linked["recovered_orders"]["scan"] == 0


def test_trip_cell_coincidence_does_not_assign_departure():
    rows = [("发车批次", "发车时间", "备注", "车长"), ("C-001", OPENED, "B-001", 5), ("B-001",)]
    trip = audit(rows, "F10", footer=True)
    assert trip["waybill_cells"] == 2 and trip["waybill_cell_orders"] == 1
    assert trip["cargo_code_cell_orders"] == 1
    assert trip["detail_rows"] == 1 and trip["incomplete_signatures"] is None
    assert trip["field_columns"]["dimensions"] == 0 and trip["field_columns"]["departure"] == 1
    assert not trip["waybill_column"] and not trip["direct_orders"]
    assert not any(trip["recovered_orders"].values())


def test_manifest_uses_waybill_quantities_and_excludes_planned_departure():
    cols = ("运单号", "开单时间", "到站", "货物名称", "运单件数", "运单重量(KG)", "运单体积",
            "装车件数", "装车重量(KG)", "装车体积", "预计发车时间")
    row = ("B-001", OPENED, "office", "item", 5, 8, 0.3, 3, 6, 0.2, OPENED)
    result = audit([("C-001",), (), (), (), (), cols, row, ("合计",)], "F12", header=6, footer=True)
    assert result["cargo_code_cells"] == 1
    assert result["detail_rows"] == result["direct_orders"] == 1
    assert not result["recovered_orders"]["departure"]


def test_ambiguous_cohort_keys_and_unexpected_schema_fail_closed():
    with pytest.raises(ValueError, match="invalid F11 key"):
        _cohort(iter([HEADER, ORDER, ORDER]), {"a": {"row": 2}, "b": {"row": 3}})
    with pytest.raises(ValueError, match="waybill schema"):
        audit([("查单号",), ("B-001",)])
