import csv
import json

import pytest

from experiments.linyi_early_dispatch.effects import analyze


def _stats(waits, trips=2):
    return dict(waits=waits, trips=trips, late=0, unknown=0, fallback=0)


def _case(gain=10, tickets=2):
    return {"G1": _stats([100] * tickets), "T0": _stats([99] * tickets),
            "E1": _stats([100 - gain] * tickets)}


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_file_first_weighting_coverage_and_deleting_whole_files(tmp_path):
    panel = {"1A": _case(8), "1B": _case(4), "2A": _case(0, 3)}
    result = analyze(panel, tmp_path)
    assert json.loads((tmp_path / "effects_summary.json").read_text(encoding="utf8")) == result
    assert set(result["all"]["pairs"]) == {"G1_E1", "T0_E1", "G1_T0"}
    assert result["all"]["gates"]["G1_E1"]["passed"]
    scopes = result["all"]["pairs"]["G1_E1"]
    overall = scopes["all"]
    assert overall["tickets"] == 7 and overall["files"] == 2
    assert overall["metrics"]["ticket_wait_s"]["total"] == 24
    assert overall["metrics"]["mean_wait_s"]["combination_mean"] == 4
    assert overall["metrics"]["mean_wait_s"]["file_mean"] == 3
    assert overall["ticket_weighted_mean_wait_saved_s"] == pytest.approx(24 / 7)
    assert overall["leave_out_failures"] == overall["leave_out_wait_failures"] == ["1"]
    assert overall["leave_out"]["1"]["mean_wait_saved_s"] == 0
    assert overall["leave_out"]["2"]["mean_wait_saved_s"] == 6
    assert scopes["both"]["combinations"] == ["1A", "1B"]
    assert scopes["B"]["leave_out"]["1"]["nonempty"] is False
    assert scopes["A"]["metrics"]["mean_wait_s"]["file_mean"] == 4
    assert result["all"]["pairs"]["T0_E1"]["all"]["metrics"]["mean_wait_s"]["file_mean"] == 2
    deleted = next(row for row in _rows(tmp_path / "effects_leave_out.csv")
                   if (row["mode"], row["scope"], row["comparison"], row["public_file"])
                   == ("all", "all", "G1_E1", "1"))
    assert deleted["remaining_tickets"] == "3" and deleted["passed"] == "False"


def test_incomplete_rows_remain_in_service_and_ticket_swaps_cannot_offset_losses(tmp_path):
    panel = {k: _case() for k in ("1A", "1B", "2A", "2B", "3A")}
    panel["2A"]["G1"]["waits"] = [0, None]
    panel["2A"]["E1"]["waits"] = [None, 0]
    panel["2B"]["E1"]["waits"] = [None, None]
    panel["3A"]["G1"]["waits"] = [None, None]
    result = analyze(panel, tmp_path)["all"]
    service = result["service"]["G1_E1"]
    assert service["lost_complete"] == ["2B"] and service["restored_complete"] == ["3A"]
    assert service["lost_tickets"] == service["restored_tickets"] == 3
    assert service["common_complete"] == 2 and service["combinations"] == 5
    assert result["pairs"]["G1_E1"]["all"]["passed"]
    assert not result["gates"]["G1_E1"]["passed"]
    assert result["pairs"]["G1_T0"]["all"]["combinations"] == ["1A", "1B", "2B"]
    row = next(row for row in _rows(tmp_path / "effects_service.csv")
               if (row["control"], row["candidate"], row["combination"]) == ("G1", "E1", "2A"))
    assert (row["lost"], row["restored"]) == ("1", "2")


def test_clean_filters_only_the_two_arms_and_recomputes_both(tmp_path):
    panel = {"1A": _case(), "1B": _case(), "2A": _case()}
    panel["1A"]["T0"]["unknown"] = 5
    panel["2A"]["G1"]["fallback"] = 1
    panel["1B"]["E1"]["unknown"] = 1
    result = analyze(panel, tmp_path)
    for name, keep in (("G1_E1", "1A"), ("G1_T0", "1B"), ("T0_E1", "2A")):
        assert result["sensitivity"][name]["clean_combinations"] == [keep]
        assert result["clean"]["service"][name]["combinations"] == 1
        assert result["clean"]["pairs"][name]["all"]["combinations"] == [keep]
        assert result["clean"]["pairs"][name]["both"]["combinations"] == []
        assert not result["clean"]["gates"][name]["passed"]
    assert result["all"]["gates"]["G1_E1"]["passed"]


@pytest.mark.parametrize("panel", [{}, {"1A": _case(), "2B": _case()},
                                   {"1A": _case(), "1B": _case(0)}])
def test_empty_or_equal_scopes_fail(panel, tmp_path):
    result = analyze(panel, tmp_path)
    assert not result["all"]["gates"]["G1_E1"]["passed"]


def test_longest_wait_and_clock_trip_failures_do_not_cancel(tmp_path):
    panel = {"1A": _case(), "1B": _case()}
    panel["1A"]["E1"] = _stats([101, 1], trips=1)
    panel["1B"]["G1"]["trips"] = 1
    result = analyze(panel, tmp_path)["all"]
    overall = result["pairs"]["G1_E1"]["all"]
    assert overall["metrics"]["trips"]["total"] == 0
    assert "extra_ticket_hours_per_trip_saved" not in overall
    assert overall["longest_wait_increased"] == ["1A"]
    assert result["pairs"]["G1_E1"]["A"]["extra_ticket_hours_per_trip_saved"] == pytest.approx(-98 / 3600)
    assert not result["pairs"]["G1_E1"]["B"]["checks"]["no_extra_trips"]
    assert not result["gates"]["G1_E1"]["passed"]


def test_shift_sign_four_hour_boundary_and_no_absolute_exports(tmp_path):
    panel = {"1A": _case(1, 4), "1B": _case(1, 1)}
    panel["1A"]["G1"]["waits"] = [20001, 10001, 30001, 40001]
    panel["1A"]["E1"]["waits"] = [5601, 24401, 30001, 40002]
    panel["1B"]["G1"].update(waits=[123456], private_registration="sensitive")
    panel["1B"]["E1"]["waits"] = [123450]
    panel["1B"]["T0"]["waits"] = [123451]
    result = analyze(panel, tmp_path)
    scope = result["all"]["pairs"]["G1_E1"]["A"]
    assert scope["ticket_changes"] == {"earlier": 1, "same": 1, "later": 2, "later_at_least_4h": 1,
                                        "max_postponement_s": 14400}
    assert scope["metrics"]["mean_wait_s"]["file_mean"] == -0.25
    rows = _rows(tmp_path / "effects_tickets.csv")
    assert [int(row["wait_saved_s"]) for row in rows if row["control"] == "G1"
            and row["candidate"] == "E1"] == [14400, -14400, 0, -1, 6]
    for path in tmp_path.iterdir():
        report = path.read_text(encoding="utf-8-sig")
        assert all(marker not in report for marker in ("sensitive", "123456", "123450", "123451"))


@pytest.mark.parametrize("change", [dict(late=1), dict(waits=[0]), dict(waits=[True, 0]),
                                    dict(waits=[-1, 1]), dict(waits=[1.5, 1]), dict(unknown=-1),
                                    dict(fallback=False), dict(unsent=[1]), dict(full=False)])
def test_invalid_scores_fail_before_writing(change, tmp_path):
    panel = {"1A": _case(), "1B": _case()}
    panel["1B"]["T0"].update(change)
    with pytest.raises(ValueError):
        analyze(panel, tmp_path)
    assert list(tmp_path.iterdir()) == []
