import csv
import json

import pytest

from experiments.linyi_rolling_v1.effects import analyze


def _score(trips, waits, *, unknown=0, fallback=0, late=0):
    return dict(trips=trips, waits=waits, unknown=unknown, fallback=fallback, late=late)


def _case(g0=5, p=4, t0=4, j0=2):
    return {
        "G0": _score(g0, [5000] * 5),
        "P": _score(p, [5000] * 5),
        "T0": _score(t0, [5000] * 5),
        "J0": _score(j0, [4000] * 5),
        "G1": _score(4, [6000] * 5),
    }


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as report:
        return list(csv.DictReader(report))


def test_interaction_uses_file_units_and_filters_entire_affected_combination(tmp_path):
    scores = {"381A": _case(), "381B": _case(), "382A": _case(p=5, t0=5)}
    scores["381B"]["G1"]["fallback"] = 1
    scores["382A"]["P"]["unknown"] = 2
    result = analyze(scores, tmp_path)
    four = result["all"]["interactions"]["four"]

    # Interaction by combination is (4-2)-(5-4)=1, 1, and (5-2)-(5-5)=3.
    trips = four["all"]["metrics"]["trips"]
    assert trips["total"] == 5
    assert trips["combination_mean"] == pytest.approx(5 / 3)
    assert trips["file_mean"] == 2
    assert trips["file_directions"] == {"win": 2, "tie": 0, "loss": 0}
    assert trips["leave_out_total_range"] == [2, 3]
    assert trips["leave_out_file_mean_range"] == [1, 3]
    assert trips["by_file"]["381"]["leave_out_total"] == 3
    assert four["A"]["metrics"]["trips"]["file_mean"] == 2
    assert four["B"]["metrics"]["trips"]["file_mean"] == 1
    assert four["both"]["combinations"] == ["381A", "381B"]
    assert four["all"]["metrics"]["mean_wait_s"]["file_mean"] == 1000
    assert four["all"]["metrics"]["longest_wait_s"]["file_mean"] == 1000
    assert result["all"]["gates"]["stable_extra_trip_savings"]["passed"] is True

    assert result["sensitivity"]["excluded_combinations"] == {
        "381B": {"unknown_methods": [], "fallback_methods": ["G1"]},
        "382A": {"unknown_methods": ["P"], "fallback_methods": []},
    }
    assert result["sensitivity"]["lost_from_complete_intersections"]["four"] == ["381B", "382A"]
    clean_four = result["clean"]["interactions"]["four"]
    assert clean_four["all"]["combinations"] == ["381A"]
    assert clean_four["both"]["metrics"]["trips"]["total"] is None
    assert clean_four["all"]["metrics"]["trips"]["leave_out_total_range"] is None
    assert result["clean"]["gates"]["stable_extra_trip_savings"]["passed"] is None
    assert json.loads((tmp_path / "effects_summary.json").read_text(encoding="utf-8")) == result


def test_service_compares_public_tickets_on_incomplete_batches_and_keeps_old_rule(tmp_path):
    scores = {"381A": _case(), "396A": _case()}
    scores["396A"]["G1"] = _score(2, [10, None, 20, None, None])
    scores["396A"]["P"] = _score(2, [None, 20, 20, None, None])
    result = analyze(scores, tmp_path)
    service = result["all"]["service"]

    assert len(service) == 20
    assert service["G1_P"]["lost_complete"] == []
    assert service["G1_P"]["lost_tickets"] == service["G1_P"]["restored_tickets"] == 1
    assert service["G1_P"]["passed"] is False
    assert service["G1_P"]["old_rule"] == {"evaluated_from_43": 1, "lost_tickets_within_43": 0, "passed": True}
    assert result["all"]["pairs"]["G1_P"]["all"]["combinations"] == ["381A"]
    row = next(row for row in _csv(tmp_path / "effects_service.csv")
               if (row["combination"], row["control"], row["candidate"]) == ("396A", "G1", "P"))
    assert (row["lost"], row["restored"]) == ("1", "2")
    assert result["all"]["gates"]["methods"]["P"]["basic_service_passed"] is False


def test_distinct_four_and_five_intersections_and_frozen_cohort_transitions(tmp_path):
    scores = {"381A": _case(), "444B": _case()}
    scores["444B"]["G1"] = _score(3, [10, 10, 10, 10, None])
    result = analyze(scores, tmp_path)
    assert result["all"]["interactions"]["four"]["all"]["combinations"] == ["381A", "444B"]
    assert "G1" not in result["all"]["interactions"]["four"]["all"]["trips_by_method"]
    assert result["all"]["interactions"]["five"]["all"]["combinations"] == ["381A"]
    assert result["all"]["service"]["G0_G1"]["lost_complete"] == ["444B"]
    assert result["all"]["service"]["G1_G0"]["restored_complete"] == ["444B"]
    cohorts = result["historical_cohorts"]
    assert cohorts["old_common_37"]["transitions"]["G0"]["entered"] == ["444B"]
    assert cohorts["old_G1_complete_40"]["transitions"]["G1"]["exited"] == ["444B"]
    assert len(cohorts["old_common_37"]["reference_not_evaluated"]) == 36


def test_wait_shifts_use_exact_seconds_and_export_only_relative_ticket_values(tmp_path):
    scores = {"381A": _case()}
    scores["381A"]["G1"]["waits"] = [20500, 899, 900, 900, 900]
    scores["381A"]["J0"]["waits"] = [6100, 15299, 900, 900, 901]
    scores["381A"]["G1"]["private_registration"] = "private marker"
    result = analyze(scores, tmp_path)
    pair = result["all"]["pairs"]["G1_J0"]["all"]
    assert pair["metrics"]["ticket_wait_s"]["total"] == -1
    assert pair["metrics"]["mean_wait_s"]["file_mean"] == -0.2
    assert pair["max_wait_saved_s"] == 5201
    assert pair["ticket_changes"] == {"earlier": 1, "same": 2, "later": 2, "later_at_least_4h": 1,
                                      "max_postponement_s": 14400}
    assert pair["extra_ticket_hours_per_trip_saved"] == pytest.approx(1 / 7200)
    assert "extra_ticket_hours_per_trip_saved" not in result["all"]["pairs"]["G1_G0"]["all"]
    rows = [row for row in _csv(tmp_path / "effects_tickets.csv")
            if (row["control"], row["candidate"]) == ("G1", "J0")]
    assert list(rows[0]) == ["control", "candidate", "combination", "clean", "public_ticket", "wait_saved_s"]
    assert [int(row["wait_saved_s"]) for row in rows] == [14400, -14400, 0, 0, -1]
    assert not any("private marker" in path.read_text(encoding="utf-8-sig") for path in tmp_path.iterdir())


def test_wait_gate_checks_each_combination_longest_and_requires_both_clocks(tmp_path):
    scores = {"381A": _case()}
    scores["381A"]["J0"]["waits"] = [6001, 1000, 1000, 1000, 1000]
    result = analyze(scores, tmp_path)
    gate = result["all"]["gates"]["methods"]["J0"]["shorter_wait_vs_G1_statistics"]
    assert gate["checks"]["file_mean_wait_improves_all"] is True
    assert gate["checks"]["no_combination_longest_wait_increases"] is False
    assert gate["checks"]["file_mean_wait_improves_B"] is None
    assert gate["passed"] is False


def test_positive_interaction_fails_joint_gate_if_j0_never_beats_p(tmp_path):
    scores = {key: _case(g0=3, p=4, t0=4, j0=4) for key in ("381A", "381B", "382A", "382B")}
    result = analyze(scores, tmp_path)
    interaction = result["all"]["interactions"]["four"]["all"]
    assert interaction["metrics"]["trips"]["file_mean"] == 1
    gate = result["all"]["gates"]["stable_extra_trip_savings"]
    assert gate["checks"]["every_leave_one_file_mean_positive"] is True
    assert gate["checks"]["J0_fewer_trips_than_P_on_four_way_intersection"] is False
    assert gate["passed"] is False


def test_single_ticket_scopes_do_not_export_absolute_waits(tmp_path):
    case = dict.fromkeys(("G0", "P", "T0", "J0"), _score(1, [123450]))
    case["G1"] = _score(1, [123456])
    result = analyze({"381A": case}, tmp_path)
    pair = result["all"]["pairs"]["G1_J0"]["all"]
    assert pair["control_max_wait_s"] is None
    assert pair["candidate_max_wait_s"] is None
    assert pair["max_wait_saved_s"] == 6
    for path in tmp_path.iterdir():
        report = path.read_text(encoding="utf-8-sig")
        assert "123456" not in report
        assert "123450" not in report


@pytest.mark.parametrize("invalid", ["late", "length"])
def test_invalid_scores_fail_before_export(tmp_path, invalid):
    scores = {"381A": _case(), "381B": _case()}
    if invalid == "late":
        scores["381B"]["G1"]["late"] = 1
    else:
        scores["381B"]["G1"]["waits"].pop()
    with pytest.raises(ValueError, match="late departures|must cover the same public tickets"):
        analyze(scores, tmp_path)
    assert list(tmp_path.iterdir()) == []
