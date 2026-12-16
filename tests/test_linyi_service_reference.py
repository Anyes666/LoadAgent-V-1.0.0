"""Counterexamples for the static price and volume-scale reference."""
from datetime import timedelta
from decimal import Decimal

import pytest
from experiments.linyi_service.margin_reference import confusion, inspect, history

TRUCK = dict(mm=[17500, 2450, 3000], limit_mm3=128625000000, payload_g=40000000)


def row(i=1, **fields):
    data = dict(batch=i, stop="P", task="Q"+str(i), length="13", kg=40000, tickets=4, pieces=22,
                m3=Decimal("128.625"), departed=history.PRIOR_CUTOFF-timedelta(seconds=1),
                总运费=1000000, 运费=900000, 车费合计=600000, 单车毛利=300000)
    data.update(fields)
    return data


def test_flip_cancellation():
    counts = confusion([(True, False), (False, True), (True, True), (False, False)])
    assert counts["original"] == counts["replaced"] == 2
    assert counts["lost"] == counts["gained"] == counts["both"] == counts["neither"] == 1
    assert counts["flipped"] == 2


def test_no_labels_for_missing_price_or_undated_group():
    pool, detail = inspect([row(1, 车费合计=None), row(2, departed=None), row(3, departed=history.PRIOR_CUTOFF)],
                           {"P"}, 600000, TRUCK)
    assert pool["prior"]["n"] == pool["prior"]["unpriced"] == 1
    assert pool["later"]["n"] == pool["undated"]["n"] == 1
    assert detail[1]["atFlat"] is None and detail[2]["triple"]
    assert pool["all"]["priced"]["n"] == 2
    assert pool["all"]["priced"]["priceMedianFen"] is None


def test_task_counts_are_over_complete_window():
    records = [row(1), row(2, task="Q1", departed=None), row(3, task=None), row(4, stop="other"), row(5)]
    prior = inspect(records, {"P"}, 600000, TRUCK)[0]["prior"]
    assert (prior["priced"]["n"], prior["unique"]["n"], prior["uniqueMatched"]["n"]) == (4, 2, 1)


def test_scale_not_a_vehicle_identity():
    rows = [row(), row(2, kg=40001), row(3, length="17.5", m3=Decimal("128.626")),
            row(4, 单车毛利=299999, length="17.5"), row(5, length=None)]
    ref = inspect(rows, {"P"}, 600000, TRUCK)[0]["prior"]["uniqueMatched"]
    assert ref["n"] == 5 and ref["triple"] == 4
    assert ref["scalePass"]["n"] == 2 and ref["tripleWithinSameLength"] == 0
    assert ref["documentedSameLength"] == 2 and ref["reportedVsActualFee"]["gained"] == 1
    assert ref["scalePass"]["typical"]["kg"] is None


def test_changing_only_fee_does_not_rewrite_reported_margin():
    data, flags = inspect([row(1, 车费合计=600001), row(2, 车费合计=599999), row(3, 车费合计=600000)],
                          {"P"}, 600000, TRUCK)
    p = data["prior"]["priced"]
    assert p["actualFeeVsFixed"]["gained"] == 1
    assert p["reportedVsFixed"]["flipped"] == 0
    assert p["priceMedianFen"] == 600000 and p["medianAbsoluteErrorFen"] == 1
    assert p["residual"] == dict(n=3, negative=1, positive=1, equal=1, medianFen=0)
    assert not flags[1]["triple"] and flags[1]["publishedTripMargin"]


@pytest.mark.parametrize("records,price", [([row(), row()], 10), ([row(运费=None)], 10), ([row()], False),
                                           ([row(kg=0)], 10), ([row(车费合计=-1)], 10)])
def test_contradictions_fail_closed(records, price):
    with pytest.raises(ValueError):
        inspect(records, {"P"}, price, TRUCK)
