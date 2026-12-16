from copy import deepcopy

import pytest

from experiments.linyi_own.external import settle


def _pool(key="L01-P01/STANDARD/N", quota=1, cap=None):
    return dict(key=key, quota=quota, cap=cap or [2_000_000, 20_000_000_000, 2, 6740, 0],
                fee=700000, anchor=None)


def _row(i, handover=1, pool=0, *, grams=1_000_000, cube=1_000_000_000, work=10, limit=None):
    cut = (handover // 14400 + 1) * 14400
    return dict(i=i, handover=handover, cutoff=cut, exit=cut + 7200,
                limit=handover + 172800 if limit is None else limit,
                pool=pool, book=[cube, grams, 1], work=work, net=1000 + i)


def test_fifo_respects_global_ids_and_reprices_tickets_individually():
    rows = [_row(17, 10, work=40), _row(31, 10, grams=500_000, cube=9_600_000_000, work=25),
            _row(8, 5, work=20), _row(22, 14400)]
    before = deepcopy(rows)
    summary, buses, tickets = settle(rows, [_pool()], [1, 2])

    assert rows == before
    assert [(b["cut"], b["ids"]) for b in buses] == [(14400, [8, 17]), (14400, [31]), (28800, [22])]
    assert tickets == [
        dict(i=17, bus=0, price=1, loadStart=14835, loadEnd=14875),
        dict(i=31, bus=1, price=2, loadStart=14815, loadEnd=14840),
        dict(i=8, bus=0, price=1, loadStart=14815, loadEnd=14835),
        dict(i=22, bus=2, price=1, loadStart=29215, loadEnd=29225),
    ]
    assert buses[0]["load"] == [2_000_000, 2_000_000_000, 2, 60, 0]
    assert buses[0]["net"] == 2025
    assert buses[0]["extra"] == 12210
    assert buses[0]["inc"] == -12208
    assert buses[0]["topup"] == 12208
    assert buses[0]["minBase"] == 312208
    assert buses[0]["requiredPrior"] == 300000
    assert summary["purchase"] == 5
    assert summary["topup"] == summary["extra"] - 5
    assert summary["requiredPrior"] == 900000
    assert summary["needsPrior"] == 3
    assert summary["late"] == summary["fixedShort"] == summary["classShort"] == 0


def test_window_and_day_limits_deduct_only_accepted_calls_in_each_scope():
    rows = [_row(i, handover, pool) for i, handover, pool in (
        (9, 1, 0), (1, 1, 0), (2, 1, 1), (3, 14400, 0), (4, 14400, 1),
        (5, 28800, 0), (6, 28800, 1), (7, 28800, 2), (8, 28800, 3), (10, 86399, 0),
    )]
    cap = [2_000_000, 20_000_000_000, 1, 6740, 0]
    pools = [_pool(key, quota, cap) for key, quota in (
        ("L01-P01/STANDARD/N", 0), ("L01-P02/STANDARD/N", 0), ("L01-P01/STANDARD/L", 0),
        ("L01-P01/EXPERT/N", 0), ("L01-P01/STANDARD/R", 1000),
    )]
    summary, buses, tickets = settle(rows, pools, [30000, 1])
    by_id = {b["ids"][0]: b for b in buses}

    assert {i: b["fixedShortReason"] for i, b in by_id.items() if b["fixedConditional"]} == {9: "window", 5: "day", 6: "day"}
    assert {i: b["classShortReason"] for i, b in by_id.items() if b["classConditional"]} == {2: "window", 5: "day", 6: "day"}
    assert {i for i, b in by_id.items() if b["conditionalPurchase"]} == {2, 5, 6, 9}
    assert (summary["fixedShort"], summary["fixedTickets"]) == (3, 3)
    assert (summary["classShort"], summary["classTickets"]) == (3, 3)
    assert summary["conditionalShort"] == summary["conditionalTickets"] == 4
    assert summary["fixedSupply"]["windowLimit"] == summary["classSupply"]["windowLimit"] == 4
    assert (summary["activeDays"], summary["maxDay"], summary["maxWindow"]) == (2, 9, 4)
    assert len(tickets) == summary["used"] == 10
    assert summary["purchase"] == 300000
    assert summary["requiredPrior"] == 10 * (300000 - (30000 - 12110))


def test_stock_is_half_open_and_late_tickets_still_depart_and_pay():
    cap = [425734456, 1146210913377, 2, 6740, 0]
    rows = [_row(30, 10, grams=425734456, cube=1146210913377, limit=21599),
            _row(44, 21600, grams=425734455, cube=1146210913376, limit=36000)]
    summary, buses, tickets = settle(rows, [_pool(cap=cap)], [400000, 1])

    assert summary["peak"] == [1146210913377, 425734456, 1]
    assert summary["firstOver"] == 10
    assert summary["overSeconds"] == 21590
    assert summary["stockPass"] is False
    assert (summary["late"], summary["lateIds"], summary["maxLateSeconds"]) == (1, [30], 1)
    assert [b["departure"] for b in buses] == [21600, 36000]
    assert summary["purchase"] == sum(t["price"] for t in tickets)
    assert summary["requiredPrior"] == summary["needsPrior"] == summary["topup"] == 0


def test_load_is_sealed_before_gate_at_the_exact_work_limit():
    rows = [_row(0, work=6730), _row(1), _row(2)]
    _, buses, tickets = settle(rows, [_pool(cap=[3_000_000, 20_000_000_000, 3, 8000, 0])], [1, 1])
    assert [b["ids"] for b in buses] == [[0, 1], [2]]
    assert tickets[1]["loadEnd"] == buses[0]["departure"] - 45
    assert tickets[2]["loadStart"] == tickets[0]["loadStart"]


@pytest.mark.parametrize(("changes", "pool", "error"), [
    ({"handover": 14400}, _pool(), "appointment"),
    ({"exit": 21601}, _pool(), "appointment"),
    ({"pool": -1}, _pool(), "pool"),
    ({}, _pool("L01-P01/STANDARD/R"), "pool"),
    ({"book": [20_000_000_001, 100, 1]}, _pool(), "exceeds one"),
    ({"book": [100, 2_000_001, 1]}, _pool(), "exceeds one"),
    ({"work": 6741}, _pool(cap=[3_000_000, 20_000_000_000, 3, 8000, 0]), "exceeds one"),
])
def test_inconsistent_or_impossible_bookings_are_rejected(changes, pool, error):
    with pytest.raises(ValueError, match=error):
        settle([_row(0) | changes], [pool], [1, 1])


def test_empty_and_duplicate_inputs():
    summary, buses, tickets = settle([], [], [1, 1])
    assert buses == tickets == []
    assert summary["peak"] == [0, 0, 0]
    assert all(summary[key] == 0 for key in (
        "used", "purchase", "topup", "extra", "requiredPrior", "needsPrior", "late", "overSeconds",
        "fixedShort", "fixedTickets", "classShort", "classTickets", "activeDays", "maxDay", "maxWindow",
    ))
    with pytest.raises(ValueError, match="Duplicate"):
        settle([_row(5), _row(5, 10)], [_pool()], [1, 1])
