"""只使用人工构造票序，核对 LY-SIGNAL 的计分口径。"""

import csv
import json

import pytest

from experiments.linyi_signal import score


def _row(*waits):
    # 人工题在零时统一登记，每票两箱。
    slots = [None if w is None else w // 14400 for w in waits]
    missing = [i for i, w in enumerate(waits, 1) if w is None]
    return dict(trips=len(set(slots) - {None}), waits=list(waits), exits=list(waits), slots=slots,
                unsent=missing, full=not missing, late=0, unknown=0, fallback=0,
                used_boxes=2 * (len(waits) - len(missing)), left_boxes=2 * len(missing))


def _groups(n=2):
    return {f"{source}{segment}": {
        "R": _row(33000, 33000, 17000), "V": _row(17000, 17000, 31400),
        "D": _row(33000, 33000, 17000), "L": _row(33000, 33000, 17000),
        "J": _row(15000, 15000, 15000)}
        for source in range(1, n + 1) for segment in "AB"}


def _read(folder, name):
    with (folder / f"effects_{name}.csv").open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_service_scopes_boundary_and_serialization(tmp_path):
    groups = _groups()
    summary = score.analyze(groups, tmp_path)
    assert summary == json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    panel = summary["all"]
    assert list(panel["pairs"]) == ["R_V", "R_D", "V_D", "R_L", "D_J", "R_J", "L_J"]
    assert panel["service_by_method"]["R"]["used_boxes"] == 24
    scope = panel["pairs"]["R_V"]["all"]
    assert scope["files"] == 2 and scope["tickets"] == 12
    assert scope["trips_by_method"] == {"R": 8, "V": 8}
    assert scope["metrics"]["mean_wait_s"]["file_mean"] == pytest.approx(17600 / 3)
    assert scope["ticket_changes"] == dict(
        earlier=8, same=0, later=4, later_one_slot=4, later_at_least_4h=4,
        later_exactly_4h=4, later_over_4h=0, max_postponement_s=14400)
    assert panel["gates"]["R_V"]["robust_passed"]
    assert not panel["gates"]["R_V"]["stable_trip_savings"]
    assert panel["gates"]["R_J"]["stable_trip_savings"]
    assert not panel["gates"]["R_D"]["passed"]
    assert summary["clean"] == panel
    rows = _read(tmp_path, "tickets")
    assert len(rows) == 4 * 7 * 3
    assert rows[2]["wait_saved_s"] == "-14400" and rows[2]["slot_saved"] == "-1"
    assert _read(tmp_path, "paired")[0]["later_exactly_4h"] == "1"
    assert _read(tmp_path, "combinations")[0]["longest_wait_s"] == "33000"
    assert len(_read(tmp_path, "leave_out")) == 2 * 7 * 4 * 2
    with pytest.raises(ValueError, match="空目录"):
        score.analyze(groups, tmp_path)


def test_actual_seconds_override_slot_count(tmp_path):
    groups = _groups()
    groups["1A"]["V"] = _row(17000, 17000, 31401)
    panel = score.analyze(groups, tmp_path)["all"]
    scope = panel["pairs"]["R_V"]["all"]
    assert scope["ticket_changes"]["later_one_slot"] == 4
    assert scope["ticket_changes"]["later_exactly_4h"] == 3
    assert scope["ticket_changes"]["later_over_4h"] == 1
    assert scope["longest_wait_increased"] == []
    assert scope["delay_over_4h"] == ["1A"]
    assert scope["leave_out_failures"] == ["2"]
    assert not panel["gates"]["R_V"]["passed"]
    assert panel["pairs"]["R_V"]["B"]["passed"]


def test_single_batch_longest_cannot_be_masked_by_better_mean(tmp_path):
    groups = _groups()
    groups["1A"]["V"] = _row(33001, 17000, 17000)
    panel = score.analyze(groups, tmp_path)["all"]
    scope = panel["pairs"]["R_V"]["all"]
    assert scope["longest_wait_increased"] == ["1A"]
    assert scope["checks"]["shorter_file_mean"] and scope["checks"]["no_delay_over_4h"]
    assert not panel["gates"]["R_V"]["passed"]


def test_service_loss_cannot_be_cancelled_by_rescue(tmp_path):
    groups = _groups(3)
    groups["1A"].update(R=_row(None, 33000, 17000), V=_row(17000, None, 31400))
    groups["1B"]["V"] = _row(None, 17000, 31400)
    groups["2A"]["R"] = _row(None, 33000, 17000)
    panel = score.analyze(groups, tmp_path)["all"]
    service = panel["service"]["R_V"]
    assert service["lost_complete"] == ["1B"] and service["restored_complete"] == ["2A"]
    assert service["lost_tickets"] == service["restored_tickets"] == 2
    assert not service["passed"] and not panel["gates"]["R_V"]["passed"]
    assert panel["pairs"]["R_V"]["all"]["combinations"] == ["2B", "3A", "3B"]
    assert panel["pairs"]["R_V"]["both"]["combinations"] == ["3A", "3B"]
    service_rows = _read(tmp_path, "service")
    assert service_rows[0]["lost"] == "2" and service_rows[0]["restored"] == "1"
    tickets = _read(tmp_path, "tickets")
    assert tickets[0]["wait_saved_s"] == "" and tickets[2]["common_complete"] == "False"


def test_one_file_drives_all_improvement(tmp_path):
    groups = _groups()
    for k in ("2A", "2B"):
        groups[k]["V"] = _row(33000, 33000, 17000)
    panel = score.analyze(groups, tmp_path)["all"]
    gate = panel["gates"]["R_V"]
    assert gate["passed"] and not gate["leave_out_passed"] and not gate["robust_passed"]
    for scope in panel["pairs"]["R_V"].values():
        assert scope["leave_out_failures"] == ["1"]
        assert scope["leave_out"]["1"]["mean_wait_saved_s"] == 0
    assert panel["pairs"]["R_V"]["all"]["leave_out"]["1"]["remaining_combinations"] == 2


def test_file_weighting_clean_intersection_and_descriptive_interaction(tmp_path):
    groups = _groups()
    groups["1A"]["V"]["unknown"] = 2
    groups["1B"]["V"] = _row(33000, 33000, 17000)
    groups["2A"]["L"]["fallback"] = 1
    groups["2B"]["D"] = _row(None, 33000, 17000)
    summary = score.analyze(groups, tmp_path)
    clean, raw = summary["clean"], summary["all"]
    assert summary["sensitivity"]["R_V"]["excluded_combinations"] == ["1A"]
    assert clean["pairs"]["R_V"]["both"]["combinations"] == ["2A", "2B"]
    waits = clean["pairs"]["R_V"]["all"]["metrics"]["mean_wait_s"]
    assert waits["file_mean"] == pytest.approx(17600 / 6)
    assert waits["combination_mean"] == pytest.approx(35200 / 9)
    assert not clean["gates"]["R_V"]["leave_out_passed"]
    joint = raw["interactions"]["four"]["all"]
    assert joint["combinations"] == ["1A", "1B", "2A"]
    assert joint["metrics"]["trips"]["total"] == 3
    assert joint["metrics"]["mean_wait_s"]["file_mean"] == pytest.approx(38000 / 3)
    assert clean["interactions"]["four"]["all"]["combinations"] == ["1A", "1B"]
    assert "four" not in raw["gates"]


def test_strict_trip_savings_allow_tied_wait(tmp_path):
    groups = {k: {arm: _row(25000, 25000) if arm == "J" else _row(17000, 33000)
                  for arm in score.METHODS} for k in _groups()}
    gate = score.analyze(groups, tmp_path)["all"]["gates"]["R_J"]
    assert gate["stable_trip_savings"] and not gate["passed"]


def test_empty_scope_and_singleton_privacy(tmp_path):
    groups = {k: {arm: _row(37127 if arm == "R" else 15673) for arm in score.METHODS}
              for k in _groups(1)}
    groups["1B"]["V"] = _row(None)
    groups["1A"]["V"]["fallback"] = 1
    groups["1A"]["V"]["private"] = "DO_NOT_EXPORT"
    summary = score.analyze(groups, tmp_path)
    assert not summary["all"]["gates"]["R_V"]["passed"]
    assert not summary["all"]["gates"]["R_J"]["robust_passed"]
    scope = summary["clean"]["pairs"]["R_V"]["all"]
    assert scope["metrics"]["trips"]["total"] is None and not scope["passed"]
    assert scope["ticket_changes"]["max_postponement_s"] is None
    for file in tmp_path.iterdir():
        text = file.read_text(encoding="utf-8-sig")
        assert "37127" not in text and "15673" not in text and "DO_NOT_EXPORT" not in text


@pytest.mark.parametrize("update", [
    dict(unknown=True), dict(late=1), dict(full=False), dict(unsent=[2]), dict(trips=1),
    dict(waits=[False, 33000, 17000]), dict(exits=[33000, 33000, 17001]),
    dict(slots=[2, 2, None]), dict(slots=[2, 2]), dict(used_boxes=7), dict(left_boxes=1),
    _row(172801, 33000, 17000), _row(33000, 17000), _row(33000, 33001, 17000),
])
def test_broken_ledger_rejected_before_export(tmp_path, update):
    groups = _groups(1)
    groups["1A"]["D"].update(update)
    with pytest.raises(ValueError):
        score.analyze(groups, tmp_path)
    assert not list(tmp_path.iterdir())


def test_official_size_requires_400_boxes(tmp_path):
    groups = {k: {arm: _row(*([17000] * 60)) for arm in score.METHODS} for k in _groups(1)}
    with pytest.raises(ValueError, match="400"):
        score.analyze(groups, tmp_path)


def test_missing_clock_duplicate_source_and_incomplete_method_rejected(tmp_path):
    groups = _groups(1)
    for bad in ({"1A": groups["1A"]}, {**groups, "01A": groups["1A"], "01B": groups["1B"]},
                {**groups, "1A": {"R": groups["1A"]["R"]}}, {}):
        with pytest.raises(ValueError):
            score.analyze(bad, tmp_path)
