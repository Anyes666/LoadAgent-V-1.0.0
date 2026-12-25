"""只用人工构造的票序检查单个启动条件下的计分与导出。"""

import csv
import json

import pytest

from experiments.linyi_shadow_fill import score


def _row(*waits):
    slots = [None if w is None else w // 14400 for w in waits]
    missing = [i for i, w in enumerate(waits, 1) if w is None]
    return dict(trips=len(set(slots) - {None}), waits=list(waits), exits=list(waits), slots=slots,
                unsent=missing, full=not missing, late=0, unknown=0, fallback=0,
                used_boxes=2 * (len(waits) - len(missing)), left_boxes=2 * len(missing))


def _groups(n=3):
    return {f"{source}{segment}": {
        "R": _row(40000, 40000, 20000), "T": _row(19000, 19000, 19000),
        "P": _row(18000, 18000, 18000), "F": _row(16000, 16000, 16000)}
        for source in range(1, n + 1) for segment in "AB"}


def _read(folder, name):
    with (folder / f"effects_{name}.csv").open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_six_pairs_and_four_scopes_in_each_window(tmp_path):
    summary = score.analyze(_groups(), tmp_path)
    assert summary["primary"] == ["R_T", "R_P", "R_F", "T_F", "P_F", "T_P"]
    for mode in ("all", "clean"):
        panel = summary[mode]
        assert tuple(panel["service_by_method"]) == ("R", "T", "P", "F")
        assert list(panel["gates"]) == list(panel["pairs"]) == list(panel["service"]) == summary["primary"]
        assert "interactions" not in panel
        for name, gate in panel["gates"].items():
            assert gate["strict_service_passed"] and gate["both_sent_later"] == 0
            assert tuple(panel["pairs"][name]) == ("all", "A", "B", "both")
        assert panel["gates"]["R_F"]["stable_trip_savings"]
        assert not panel["gates"]["P_F"]["stable_trip_savings"]
    assert len(_read(tmp_path, "tickets")) == 6 * 6 * 3
    assert len(_read(tmp_path, "leave_out")) == 2 * 6 * 4 * 3


def test_incomplete_batches_and_pair_specific_clean_window(tmp_path):
    groups = _groups()
    # 1A 两方都未完，1B 候选补回首票。两批均有一张已发票多等一秒。
    groups["1A"].update(R=_row(None, 40000, 20000), F=_row(None, 14000, 20001))
    groups["1B"].update(R=_row(None, 40000, 20000), F=_row(14000, 14000, 20001))
    groups["1A"]["F"]["fallback"] = 1
    groups["1B"]["R"]["unknown"] = 1
    summary = score.analyze(groups, tmp_path)
    raw, clean = summary["all"], summary["clean"]
    gate = raw["gates"]["R_F"]
    assert raw["service"]["R_F"]["restored_tickets"] == 1
    assert raw["pairs"]["R_F"]["all"]["ticket_changes"]["later"] == 0
    assert gate["stricter_passed"] and gate["both_sent_later"] == 2
    assert not gate["strict_service_passed"]
    assert clean["gates"]["R_F"]["strict_service_passed"]
    assert clean["gates"]["R_F"]["both_sent_later"] == 0
    assert clean["gates"]["T_F"]["both_sent_later"] == 1
    assert summary["sensitivity"]["R_F"]["excluded_combinations"] == ["1A", "1B"]
    assert summary["sensitivity"]["T_P"]["excluded_combinations"] == []
    rows = [r for r in _read(tmp_path, "tickets") if r["control"] == "R" and r["candidate"] == "F"]
    assert [r["wait_saved_s"] for r in rows[:6]] == ["", "26000", "-1", "", "26000", "-1"]


def test_four_hours_and_equal_wait_in_complete_batches(tmp_path):
    groups = _groups(2)
    groups["1A"]["F"] = _row(18000, 18000, 34400)
    groups["1A"]["P"] = _row(20000, 20000, 20000)
    panel = score.analyze(groups, tmp_path)["all"]
    assert panel["pairs"]["R_F"]["all"]["ticket_changes"]["later_exactly_4h"] == 1
    gate = panel["gates"]["R_F"]
    assert gate["stricter_passed"] and gate["both_sent_later"] == 1 and not gate["strict_service_passed"]
    assert panel["gates"]["R_P"]["strict_service_passed"]


def test_no_delays_cannot_excuse_lost_tickets_or_extra_trips(tmp_path):
    groups = _groups()
    groups["1A"].update(F=_row(29000, 14500, 11000), P=_row(None, 16000, 16000))
    panel = score.analyze(groups, tmp_path)["all"]
    assert panel["gates"]["R_F"]["robust_passed"]
    assert panel["pairs"]["R_F"]["all"]["trips_increased"] == ["1A"]
    assert panel["service"]["R_P"]["lost_tickets"] == 1
    for name in ("R_F", "R_P"):
        gate = panel["gates"][name]
        assert gate["both_sent_later"] == 0
        assert not gate["stricter_passed"] and not gate["strict_service_passed"]


def test_leave_out_removes_both_segments_and_requires_improvement(tmp_path):
    groups = _groups(2)
    for key in ("2A", "2B"):
        groups[key]["F"] = _row(40000, 40000, 20000)
    panel = score.analyze(groups, tmp_path)["all"]
    gate = panel["gates"]["R_F"]
    assert gate["passed"] and not gate["robust_passed"] and not gate["strict_service_passed"]
    for scope, result in panel["pairs"]["R_F"].items():
        assert result["leave_out_failures"] == ["1"]
        row = result["leave_out"]["1"]
        assert row["remaining_combinations"] == (2 if scope in ("all", "both") else 1)
        assert row["mean_wait_saved_s"] == 0


def test_public_output_no_raw_ticket_times_or_private_fields(tmp_path):
    groups = {k: {arm: _row(37127 if arm == "R" else 15673) for arm in score.METHODS}
              for k in _groups(1)}
    groups["1A"]["F"].update(address="PRIVATE_ADDRESS", registration="PRIVATE_TIME", unknown=1)
    groups["1B"]["F"] = _row(None)
    summary = score.analyze(groups, tmp_path)
    assert summary == json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert not summary["clean"]["gates"]["R_F"]["strict_service_passed"]
    assert {p.name for p in tmp_path.iterdir()} == {
        "summary.json", "effects_leave_out.csv", "effects_combinations.csv", "effects_service.csv",
        "effects_paired.csv", "effects_tickets.csv"}
    for path in tmp_path.iterdir():
        text = path.read_text(encoding="utf-8-sig")
        assert "37127" not in text and "15673" not in text and "PRIVATE_" not in text
    with pytest.raises(ValueError, match="空目录"):
        score.analyze(groups, tmp_path)


@pytest.mark.parametrize("update", [
    dict(unknown=True), dict(late=1), dict(exits=[16001] * 3), dict(used_boxes=7),
    dict(unsent=[3]), _row(172801, 16000, 16000),
])
def test_reject_bad_ledger_before_export(tmp_path, update):
    groups = _groups(1)
    groups["1A"]["F"].update(update)
    with pytest.raises(ValueError):
        score.analyze(groups, tmp_path)
    assert not list(tmp_path.iterdir())


def test_require_exact_methods_and_paired_segments(tmp_path):
    groups = _groups(1)
    for bad in ({"1A": groups["1A"]}, {**groups, "01A": groups["1A"], "01B": groups["1B"]},
                {**groups, "1A": {"R": groups["1A"]["R"]}}, {}):
        with pytest.raises(ValueError):
            score.analyze(bad, tmp_path)
