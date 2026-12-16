from decimal import Decimal

import pytest

from experiments.linyi_cargo_evidence.linked_timing import Departure
from experiments.linyi_cargo_evidence.trip_scope import _linked_loads, _summarize


def test_linkage_uses_unique_original_key_and_exact_nonblank_destination():
    tickets = [
        ("stop", "batch", 2, "1.1", 0.1),
        ("stop", "batch", 3, "2.9", 0.2),
        ("stop ", "batch", 1, 1, 1),
        ("stop", " batch", 1, 1, 1),
        ("stop", "duplicated", 1, 1, 1),
        (" ", "blank-destination", 1, 1, 1),
        ("stop", " ", 1, 1, 1),
    ]
    departures = [
        Departure(2, "batch", "stop", None),
        Departure(3, "duplicated", "stop", None),
        Departure(4, "duplicated", "other", None),
        Departure(5, "blank-destination", " ", None),
        Departure(6, " ", "stop", None),
    ]

    assert _linked_loads(tickets, departures) == {2: [
        (Decimal(2), Decimal("1.1"), Decimal("0.1")),
        (Decimal(3), Decimal("2.9"), Decimal("0.2")),
    ]}


def test_load_comparison_uses_complete_fields_and_decimal_equality():
    tickets = [
        ("stop", "equal", 2, 2, 0.1),
        ("stop", "equal", 3, 3, 0.2),
        ("stop", "short", 2, 2, 0.1),
        ("stop", "exceeds", 4, 4, 0.4),
        ("stop", "missing", 1, None, 0.1),
        ("stop", "missing", None, 1, 0.2),
    ]
    departures = [Departure(row, batch, "stop", None) for row, batch in enumerate(
        ("equal", "short", "exceeds", "missing"), 2
    )]
    registered = {
        2: (0, 0, 0, 5, 5, 0.3, 2),
        3: (0, 0, 0, 3, 3, 0.2, 2),
        4: (0, 0, 0, 3, 3, 0.3, 0),
        5: (0, 0, 0, 1, 1, "NaN", None),
    }
    loads = _linked_loads(tickets, departures)

    summary = _summarize(loads, registered)

    assert summary["linked_waybills"] == 6
    assert summary["linked_f08_batches"] == 4
    assert summary["batches_equal_on_all_four_fields"] == 1
    assert summary["sample_vs_f08_batches"] == {
        field: {"equal": 1, "short": 1, "exceeds": 1, "missing": 1}
        for field in ("T_waybills", "Q_pieces", "R_weight", "S_volume")
    }
    with pytest.raises(ValueError, match="linked F08 source row coverage mismatch"):
        _summarize(loads, {**registered, 6: registered[5]})


def test_margin_four_cells_share_a_deduplicated_denominator_and_preserve_missing():
    loads = {row: [(Decimal(1), Decimal(1), Decimal(1))] for row in range(2, 10)}
    loads[2] *= 2
    fields = [
        ("1000.01", "4000.01", 3000),   # Both equal the threshold.
        (0, 3000, "2999.99"),         # A real zero cost is observed.
        (1000, "3999.99", 3001),
        (0, 0, 0),
        (None, 10000, 10000),          # A blank cost stays blank.
        (1, 10000, None),
        (1, "not-a-number", 10000),
        (None, None, None),
    ]
    registered = {row: (*money, 1, 1, 1, 1) for row, money in enumerate(fields, 2)}

    summary = _summarize(loads, registered)

    assert summary["linked_waybills"] == 9
    assert summary["linked_f08_batches"] == 8
    assert summary["money"] == {
        "threshold_yuan": 3000,
        "field_coverage_batches": {
            "N_transport_fee": {"nonmissing": 6, "zero": 2},
            "O_actual_freight": {"nonmissing": 6, "zero": 1},
            "P_reported_margin": {"nonmissing": 6, "zero": 1},
            "O_minus_N": {"nonmissing": 5, "zero": 1},
        },
        "common_denominator_batches": 4,
        "missing_either_measure_batches": 4,
        "at_or_above_threshold_common_batches": {
            "both_ge": 1, "only_O_minus_N_ge": 1, "only_P_ge": 1, "neither_ge": 1,
        },
    }
