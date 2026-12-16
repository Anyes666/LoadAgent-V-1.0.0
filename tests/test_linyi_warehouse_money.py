"""Focused amount parsing and cohort tests with a synthetic workbook in memory."""

from decimal import Decimal
from io import BytesIO

import openpyxl
import pytest

from experiments.linyi_warehouse.money import AMOUNT_SEMANTICS, _fen, _read_amounts


@pytest.mark.parametrize(("record", "expected"), [("10.1", 1010), (Decimal("-0.01"), -1),
                                                 ("25.1200", 2512), (0, 0), (None, None), (" ", None)])
def test_writes_exact_fen_and_preserves_blank(record, expected):
    assert _fen(record, "测试") == expected


@pytest.mark.parametrize("record", ["0.009", "-1.005", "NaN", "Infinity", "无法结算", True])
def test_rejects_sub_fen_and_invalid_amounts(record):
    with pytest.raises(ValueError, match="F11 测试金额"):
        _fen(record, "测试")


def test_reads_four_fields_only_for_selected_rows():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Synthetic"
    for cell, value in {"T1": "合计运费", "AE1": "单票毛利", "AN1": "净运费", "AR1": "结算干线费",
                        "C2": "synthetic-private-id", "T2": 12.34, "AE2": -0.08, "AN2": 10, "AR2": 3,
                        "T3": "unselected-invalid-amount", "T4": 1.21, "AN4": 1.2, "AR4": 0}.items():
        sheet[cell] = value
    refs = {ticket: dict(ticket=ticket, sheet="Synthetic", row=row, source_key="synthetic-private-key")
            for ticket, row in [("C0001", 4), ("C0002", 2)]}
    with BytesIO() as stream:
        book.save(stream)
        stream.seek(0)
        result = _read_amounts(stream, refs)
        assert result == {
            "C0001": dict(freightFen=121, reportedTicketFen=None, settledLineFen=0, netFreightFen=120),
            "C0002": dict(freightFen=1234, reportedTicketFen=-8, settledLineFen=300, netFreightFen=1000),
        }
        assert result["C0001"].keys() == AMOUNT_SEMANTICS.keys()
