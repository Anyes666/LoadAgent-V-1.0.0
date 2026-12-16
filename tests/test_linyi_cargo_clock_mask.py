"""No enterprise files required."""
import json
from datetime import timedelta

import pytest

from experiments.linyi_cargo_evidence import clock_mask as cm


def _record(key, opened, lag=None, flag=None):
    return cm.Record(key, opened, None if lag is None else opened + timedelta(seconds=lag), flag)


def test_training_visibility_denominators_and_no_ticket_output():
    before = cm.CUT - timedelta(seconds=10)
    rows = [_record("private-valid", before, 8, True),
            _record("private-crossing", before, 10),
            _record("private-negative", before, -1),
            _record("private-absent", before),
            _record("private-hidden", cm.CUT, 500, True),
            _record("private-missing", cm.CUT)]
    s = cm._mask(rows)
    assert "private-" not in json.dumps(s)
    assert s["train_group_n"] == [0, 0, 0, 1]
    assert s["training_inbound_after_cutoff_inclusive"] == 1
    assert s["fit_n"] == 1 and s["fallback_tickets"] == 2
    assert s["all"] == dict(tickets=6, known_inbound=4, missing_inbound=2, negative_lag=1,
                            loaded_before_inbound=2, load_order_unknown=4)
    assert s["opening_only"]["median_absolute_error_s"] == 500
    for score in s["per_seed"].values():
        assert score["tickets"] == 2 and score["scored"] == 1
        assert score["median_absolute_error_s"] == 492
    with pytest.raises(ValueError, match="duplicate"):
        cm._mask(rows + rows[:1])
    with pytest.raises(ValueError, match="empty visible"):
        cm._mask(rows[1:])
    with pytest.raises(ValueError, match="outside"):
        cm._mask(rows + [_record("late", cm.END, 0)])


def test_hash_vectors_group_boundary_and_sorted_fallback():
    t = cm.START + timedelta(hours=6)
    train = [_record(str(i), t, i) for i in reversed(range(30))]
    train += [_record(str(i), cm.START, i) for i in reversed(range(30, 59))]
    groups, overall = cm._fit(train)
    # Frozen SHA-256 modulo indices for synthetic, n=30 and n=59.
    for opened, indices in [(t, (19, 17, 17)), (t - timedelta(seconds=1), (26, 53, 16))]:
        for seed, index in zip(cm.SEEDS, indices):
            assert cm._draw("synthetic", opened, seed, groups, overall) == opened + timedelta(seconds=index)


def test_half_open_window_tolerance_and_zero_filled_calendar():
    a, b = (cm.CUT + timedelta(hours=h) for h in [8, 16])
    rows = [_record("start", a, -300), _record("end", b, -301),
            _record("both", a, 0), _record("neither", b, 0)]
    s = cm._score(rows, {r.key: r.opened for r in rows})
    assert s["window"] == dict(observed=2, estimated=2, tp=1, tn=1, fp=1, fn=1, bias=0)
    assert s["within_5min"] == 3
    assert s["median_absolute_error_s"] == 150 and s["p95_absolute_error_s"] == 301
    assert s["hourly"]["bins"] == 168 and s["hourly"]["mae"] == 4 / 168
    assert s["hourly"]["observed_peak"] == 1 and s["hourly"]["estimated_peak"] == 2
    assert s["daily"]["bins"] == 7 and s["daily"]["mae"] == 0


def test_p95_nearest_rank_and_cross_day_not_clamped():
    opened = cm.END - timedelta(seconds=19)
    rows = [_record(str(i), opened, i) for i in range(20)]
    s = cm._score(rows, {r.key: opened for r in rows})
    assert s["p95_absolute_error_s"] == 18
    assert s["observed_outside_calendar"] == 1 and s["estimated_outside_calendar"] == 0
    assert s["daily"]["peak_bias"] == 1
