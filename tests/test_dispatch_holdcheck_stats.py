"""Check cohort denominators and paired regression counts without held-out data."""

import json

import pytest

from experiments.dispatch_holdcheck.stats import summarize


def plan(*, saved=0, trips=4, missing=(), late=0, delayed=None):
    delayed = delayed or {}
    return {
        "trips": trips,
        "unsent": len(missing),
        "late": late,
        "exit": {
            ticket: 1000 + ticket - saved + delayed.get(ticket, 0)
            for ticket in range(1, 61) if ticket not in missing
        },
    }


def batch(*, level=3, clean=True, **changed):
    methods = {"R": plan()}
    methods.update({f"{name}{h}": plan() for name in "FWG" for h in range(6)})
    methods.update(changed)
    return {"level": level, "clean": clean, "methods": methods}


def row(rows, *, level=3, clean=0, panel="all", h=0, pair="R_F"):
    return next(
        stat for stat in rows
        if (stat["level"], stat["clean"], stat["panel"], stat["h"], stat["pair"])
        == (level, clean, panel, h, pair)
    )


def test_equal_source_weights_and_common_complete_cohorts():
    rows = summarize({
        "301A": batch(F0=plan(saved=10)),
        "301B": batch(F0=plan(saved=30)),
        "302A": batch(F0=plan(saved=50)),
        "302B": batch(F0=plan(saved=70, missing=(1,))),
    })
    summary = row(rows)
    assert summary["n_batches"] == 4
    assert summary["n_sources"] == 2
    assert summary["n_tickets"] == 240
    assert summary["common_batches"] == 3
    assert summary["common_sources"] == 2
    assert summary["common_tickets"] == 180
    assert summary["base_complete_rate"] == 1
    assert summary["test_complete_rate"] == 0.75
    assert summary["base_trips"] == summary["test_trips"] == 12
    assert summary["test_total_trips"] == 16
    assert summary["mean_saved_seconds"] == 35  # ((10 + 30) / 2 + 50) / 2
    assert summary["median_source_saved_seconds"] == 35
    assert summary["largest_source_positive_share"] == pytest.approx(50 / 70)
    assert summary["improved_sources"] == 2
    assert summary["loo_all_positive"]
    assert summary["loo_min_saved_seconds"] == 20
    assert row(rows, panel="A")["mean_saved_seconds"] == 30
    assert row(rows, panel="B")["mean_saved_seconds"] == 30
    both = row(rows, panel="both")
    assert both["n_batches"] == both["common_batches"] == 2
    assert both["common_sources"] == both["both_complete_sources"] == 1
    assert both["mean_saved_seconds"] == 20
    assert not both["loo_all_positive"]
    assert both["loo_min_saved_seconds"] is None


def test_risks_include_incomplete_batches_and_cannot_cancel_each_other():
    summary = row(summarize({
        "301A": batch(R=plan(missing=(1,)), F0=plan(missing=(2,), trips=5, late=2, delayed={3: 8})),
        "301B": batch(R=plan(late=2), F0=plan(saved=5, trips=3)),
    }))
    assert summary["base_unsent"] == summary["test_unsent"] == 1
    assert summary["extra_unsent"] == 1
    assert summary["base_late"] == summary["test_late"] == 2
    assert summary["extra_late"] == 2
    assert summary["base_total_trips"] == summary["test_total_trips"] == 8
    assert summary["added_trip_batches"] == summary["added_trips"] == 1
    assert summary["earlier_tickets"] == 60
    assert summary["later_tickets"] == 1
    assert summary["max_delay_seconds"] == 8
    assert summary["mean_saved_seconds"] == 5


def test_clean_filter_and_threshold_are_level_horizon_and_pair_specific():
    records = {
        f"{source}{clock}": batch(clean=source != 300 or clock == "A")
        for source in range(300, 310) for clock in "AB"
    }
    records["301B"]["methods"]["W5"] = plan(missing=(1,))
    records["401A"] = batch(level=100)
    records["401B"] = batch(level=100)
    rows = summarize(records)
    assert row(rows)["enough_both_sources"]
    assert row(rows)["both_complete_sources"] == 10
    assert row(rows, clean=1)["n_batches"] == 19
    assert row(rows, clean=1, panel="both")["n_batches"] == 18
    assert not row(rows, clean=1)["enough_both_sources"]
    assert row(rows, h=5)["both_complete_sources"] == 10
    assert row(rows, h=5, pair="F_W")["both_complete_sources"] == 9
    assert row(rows, level=100)["both_complete_sources"] == 1


def test_empty_or_zero_leave_one_out_does_not_support_positive_claim():
    rows = summarize({"301A": batch(F1=plan(saved=8)), "302A": batch()})
    assert len(rows) == 480
    assert json.loads(json.dumps(rows, allow_nan=False)) == rows
    empty = row(rows, level=100)
    assert empty["n_batches"] == empty["common_sources"] == 0
    assert empty["base_complete_rate"] is None
    assert empty["mean_saved_seconds"] is None
    assert empty["max_delay_seconds"] is None
    assert empty["loo_min_saved_seconds"] is None
    assert not empty["loo_all_positive"]
    tied = row(rows, h=1)
    assert tied["mean_saved_seconds"] == 4
    assert tied["loo_min_saved_seconds"] == 0
    assert not tied["loo_all_positive"]
    assert tied["max_delay_seconds"] == 0


def test_invalid_counts_missing_methods_and_mismatched_complete_tickets_fail():
    bad_counts = batch()
    bad_counts["methods"]["F0"]["unsent"] = 1
    with pytest.raises(ValueError, match="inconsistent ticket counts"):
        summarize({"301A": bad_counts})

    missing_method = batch()
    del missing_method["methods"]["G5"]
    with pytest.raises(ValueError, match="missing methods G5"):
        summarize({"301A": missing_method})

    different_tickets = batch()
    exits = different_tickets["methods"]["F0"]["exit"]
    exits[61] = exits.pop(60)
    with pytest.raises(ValueError, match="complete plans must contain the same 60 tickets"):
        summarize({"301A": different_tickets})
