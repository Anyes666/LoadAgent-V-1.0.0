"""Use synthetic cargo names and an in-memory F11 fixture."""

from io import BytesIO
import json

import openpyxl
import pytest

from experiments.linyi_operations import semantics


@pytest.mark.parametrize(("name", "hint", "stop", "generic", "signals"), [
    ("重型平板车", "PANEL", True, False, ["PANEL_VEHICLE_MISMATCH", "VEHICLE_OR_POWERED_EQUIPMENT"]),
    ("平板车", "ODD", False, False, ["VEHICLE_OR_POWERED_EQUIPMENT"]),
    ("空油桶", "DRUM", True, False, ["OIL_CONTAINER_CONTENTS"]),
    ("油桶盖", "DRUM", False, False, []),
    ("袋 子", "BAG", False, True, ["GENERIC_FORM_TERM"]),
    ("袋子、碎布", "BAG", False, False, []),
    ("配件", "UNKNOWN", False, True, ["GENERIC_GOODS_TERM"]),
    ("纸箱", "CASE_HINT", False, False, ["PACKAGING_OR_PRODUCT"]),
    ("空调、铜芯电缆", "COIL", False, False, ["HOUSEHOLD_APPLIANCE", "CABLE_OR_REEL"]),
    ("电动三轮车", "ODD", False, False, ["VEHICLE_OR_POWERED_EQUIPMENT", "POTENTIAL_ENERGY_EQUIPMENT"]),
    ("工业发电机组", "ODD", False, False, ["VEHICLE_OR_POWERED_EQUIPMENT"]),
    ("ＵＰＳ", "UNKNOWN", False, False, ["POTENTIAL_ENERGY_EQUIPMENT"]),
    ("便携移动电源", "UNKNOWN", True, False, ["ENERGY_STORAGE", "POTENTIAL_ENERGY_EQUIPMENT"]),
    ("移动电源线", "UNKNOWN", False, False, []),
    (" ", "UNKNOWN", True, False, ["NAME_MISSING"]),
])
def test_name_signals(name, hint, stop, generic, signals):
    assert semantics._assess(name, {"flags": [], "hint": hint}) == {
        "stop": stop, "generic": generic, "signals": signals,
    }


def _workbook():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Synthetic"
    sheet["J1"] = "货物名称"
    sheet["J2"] = "油罐"
    sheet["J3"] = "平板车"
    sheet["J4"] = "普通原件"
    sheet["J5"] = "锂电池"
    data = BytesIO()
    book.save(data)
    data.seek(0)
    return data


def test_audit_returns_anonymous_counts_and_preserves_legacy_flags(monkeypatch):
    refs = {f"C{i}": {"ticket": f"C{i}", "sheet": "Synthetic", "row": row}
            for i, row in enumerate((2, 4, 5), 1)}
    tickets = [dict(id="C3", hint="UNKNOWN", flags=["CONTENTS"], kind="HOLD"),
               dict(id="C1", hint="DRUM", flags=[], kind="FORM"),
               dict(id="C2", hint="UNKNOWN", flags=["FRAGILE"], kind="HOLD")]
    original = json.dumps(tickets)
    with _workbook() as data:
        monkeypatch.setattr(semantics, "_source", lambda pin, indexed: (data, refs))
        public, controlled = semantics.audit(None, tickets)
    assert json.dumps(tickets) == original
    assert controlled == {
        "C1": {"stop": True, "generic": False, "signals": ["OIL_CONTAINER_CONTENTS"]},
        "C2": {"stop": False, "generic": False, "signals": ["LEGACY_RISK"]},
        "C3": {"stop": True, "generic": False, "signals": ["LEGACY_RISK", "ENERGY_STORAGE"]},
    }
    assert [public[k] for k in ("tickets", "legacyRisk", "newHardStop", "hardStopUnion", "generic")] == [3, 2, 2, 3, 0]
    assert public["byKind"]["AUTO"]["newHardStop"] == 0
    assert public["signalCounts"]["PANEL_VEHICLE_MISMATCH"] == 0
    assert public["signalDefinitions"]["LEGACY_RISK"]["level"] == "LEGACY_HARD_STOP"
    assert public["actualCargoVerification"] is None and public["physicalRelease"] is False
    printed = json.dumps(public, ensure_ascii=False)
    assert all(value not in printed for value in ("C1", "C2", "C3", "普通原件", "Synthetic"))


def test_read_names_rejects_wrong_sheet():
    refs = {"C1": {"ticket": "C1", "sheet": "Wrong", "row": 2}}
    with _workbook() as data, pytest.raises(ValueError, match="来源索引"):
        semantics._read_names(data, refs)
