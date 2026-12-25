"""人工票序，单位为秒。只比较模拟发车结果，不读取面板。"""

import csv
import json

import pytest

from experiments.linyi_guarded import score


def _row(*waits):
    slots = [None if w is None else w // 14400 for w in waits]
    missing = [i for i, w in enumerate(waits, 1) if w is None]
    return dict(trips=len(set(slots) - {None}), waits=list(waits), exits=list(waits), slots=slots,
                unsent=missing, full=not missing, late=0, unknown=0, fallback=0,
                used_boxes=2 * (len(waits) - len(missing)), left_boxes=2 * len(missing))


def _groups(n=3):
    return {f"{source}{segment}": {
        arm: _row(40000, 40000, 20000) if arm in ("R", "V", "D") else _row(16000, 16000, 16000)
        for arm in score.METHODS} for source in range(1, n + 1) for segment in "AB"}


def _read(folder, name):
    with (folder / f"effects_{name}.csv").open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_batch_trip_increase_cannot_be_offset_even_when_all_original_checks_pass(tmp_path):
    groups = _groups()
    # 1A 多一车，其余五批各省一车。剔除其他任一货单后，A 段仍能持平。
    groups["1A"]["V1"] = _row(29000, 14500, 11000)
    groups["1A"]["V1"]["unknown"] = 1
    summary = score.analyze(groups, tmp_path)
    raw, clean = summary["all"], summary["clean"]
    gate = raw["gates"]["R_V1"]
    assert gate["passed"] and gate["robust_passed"]
    assert not gate["no_batch_extra_trips"] and not gate["stricter_passed"]
    scopes = raw["pairs"]["R_V1"]
    assert scopes["all"]["metrics"]["trips"]["total"] == 4
    assert scopes["all"]["trips_increased"] == scopes["A"]["trips_increased"] == ["1A"]
    assert scopes["both"]["trips_increased"] == ["1A"] and not scopes["B"]["trips_increased"]
    assert scopes["A"]["leave_out"]["1"]["no_batch_extra_trips"]
    assert scopes["A"]["leave_out"]["2"]["no_extra_trips"]
    assert not scopes["A"]["leave_out"]["2"]["no_batch_extra_trips"]
    assert summary["sensitivity"]["R_V1"]["excluded_combinations"] == ["1A"]
    assert clean["pairs"]["R_V1"]["both"]["combinations"] == ["2A", "2B", "3A", "3B"]
    assert clean["gates"]["R_V1"]["stricter_passed"]
    assert raw["pairs"]["R_C1"] == clean["pairs"]["R_C1"]
    assert raw["gates"]["R_C1"]["stable_trip_savings"]
    assert _read(tmp_path, "paired")[0]["saved_trips"] == "-1"
    assert _read(tmp_path, "leave_out")[1]["no_batch_extra_trips"] == "False"


def test_ticket_delays_and_four_hour_boundary(tmp_path):
    groups = _groups(2)
    groups["1A"]["C1"] = _row(18000, 18000, 34400)
    groups["1B"]["C1"] = _row(18000, 18000, 34401)
    groups["1A"]["D1"] = _row(18000, 18000, 34400)
    panel = score.analyze(groups, tmp_path)["all"]
    scope = panel["pairs"]["R_C1"]["all"]
    assert scope["any_ticket_delayed"] == ["1A", "1B"]
    assert scope["delayed_ticket_counts"] == {"1A": 1, "1B": 1, "2A": 0, "2B": 0}
    assert scope["ticket_changes"] == dict(
        earlier=10, same=0, later=2, later_one_slot=2, later_at_least_4h=2,
        later_exactly_4h=1, later_over_4h=1, max_postponement_s=14401)
    assert scope["delay_over_4h"] == ["1B"]
    assert not panel["gates"]["R_C1"]["stricter_passed"]
    assert panel["gates"]["R_D1"]["stricter_passed"]
    rows = [r for r in _read(tmp_path, "tickets") if r["control"] == "R" and r["candidate"] == "C1"]
    assert [(r["combination"], r["public_ticket"], r["wait_saved_s"]) for r in rows
            if int(r["wait_saved_s"]) < 0] == [("1A", "3", "-14400"), ("1B", "3", "-14401")]


def test_service_loss_and_restoration_cannot_cancel_or_enter_wait_comparison(tmp_path):
    groups = _groups()
    groups["1A"].update(R=_row(None, 40000, 20000), U1=_row(16000, None, 16000))
    groups["1B"]["U1"] = _row(16000, None, 16000)
    groups["2A"]["R"] = _row(None, 40000, 20000)
    panel = score.analyze(groups, tmp_path)["all"]
    service = panel["service"]["R_U1"]
    assert service["lost_tickets"] == service["restored_tickets"] == 2
    assert service["lost_complete"] == ["1B"] and service["restored_complete"] == ["2A"]
    assert not service["passed"] and not panel["gates"]["R_U1"]["stricter_passed"]
    assert panel["pairs"]["R_U1"]["all"]["delayed_ticket_counts"] == {"2B": 0, "3A": 0, "3B": 0}
    assert panel["pairs"]["R_U1"]["both"]["combinations"] == ["3A", "3B"]


def test_removing_only_improving_source_invalidates_stricter_gate(tmp_path):
    groups = _groups(2)
    for key in ("2A", "2B"):
        groups[key]["A1"] = _row(40000, 40000, 20000)
    panel = score.analyze(groups, tmp_path)["all"]
    gate = panel["gates"]["R_A1"]
    assert gate["passed"] and gate["no_batch_extra_trips"]
    assert not gate["robust_passed"] and not gate["stricter_passed"]
    for scope in panel["pairs"]["R_A1"].values():
        assert scope["leave_out_failures"] == ["1"]
        assert scope["leave_out"]["1"]["mean_wait_saved_s"] == 0


def test_public_exports_reproducible_no_absolute_ticket_times(tmp_path):
    groups = {k: {arm: _row(37127 if arm == "R" else 15673) for arm in score.METHODS}
              for k in _groups(1)}
    groups["1B"]["U1"] = _row(None)
    groups["1A"]["U1"].update(fallback=1, private="DO_NOT_EXPORT")
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    summary = score.analyze(groups, first)
    assert score.analyze(dict(reversed(groups.items())), second) == summary
    assert summary == json.loads((first / "summary.json").read_text(encoding="utf-8"))
    assert tuple(summary["all"]["service_by_method"]) == ("R", "V", "D", "V1", "C1", "D1", "A1", "U1")
    assert list(summary["all"]["pairs"]) == summary["primary"] == [
        "R_V1", "R_C1", "R_D1", "R_A1", "R_U1", "V_V1", "D_D1", "V1_C1", "C1_A1", "A1_D1", "A1_U1"]
    assert "interactions" not in summary["all"]
    assert summary["clean"]["pairs"]["R_U1"]["all"]["combinations"] == []
    assert not summary["clean"]["gates"]["R_U1"]["stricter_passed"]
    assert len(_read(first, "combinations")) == 16
    assert len(_read(first, "tickets")) == 22
    assert {p.name for p in first.iterdir()} == {
        "summary.json", "effects_leave_out.csv", "effects_combinations.csv", "effects_service.csv",
        "effects_paired.csv", "effects_tickets.csv"}
    for path in first.iterdir():
        assert path.read_bytes() == (second / path.name).read_bytes()
        text = path.read_text(encoding="utf-8-sig")
        assert "37127" not in text and "15673" not in text and "DO_NOT_EXPORT" not in text
    with pytest.raises(ValueError, match="空目录"):
        score.analyze(groups, first)


@pytest.mark.parametrize("update", [
    dict(unknown=True), dict(late=1), dict(full=False), dict(unsent=[2]), dict(trips=2),
    dict(exits=[16000, 16000, 16001]), dict(slots=[1, 1, None]), dict(used_boxes=7),
    _row(172801, 16000, 16000), _row(16000, 16000),
])
def test_invalid_ledger_in_new_method_rejected_before_export(tmp_path, update):
    groups = _groups(1)
    groups["1A"]["U1"].update(update)
    with pytest.raises(ValueError):
        score.analyze(groups, tmp_path)
    assert not list(tmp_path.iterdir())


def test_reject_missing_segment_duplicate_source_or_wrong_methods(tmp_path):
    groups = _groups(1)
    for bad in ({"1A": groups["1A"]}, {**groups, "01A": groups["1A"], "01B": groups["1B"]},
                {**groups, "1A": {"R": groups["1A"]["R"]}}, {}):
        with pytest.raises(ValueError):
            score.analyze(bad, tmp_path)
