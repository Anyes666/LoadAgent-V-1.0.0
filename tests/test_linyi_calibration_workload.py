import json

import pytest

from experiments.linyi_calibration.workload import DAY_S, WINDOW_S, diagnose


def _step(op, seconds, *roles):
    return dict(op=op, seconds=seconds, resources=list(roles), owner="private-step")


def _template(zone, send=False):
    section = ([_step("PUT", 30, "ISOTECH", "ISOMOVER"), _step("EXAM", 90, "ISOTECH")]
               if zone == "ISO" else [])
    prepare = [_step("BUILD", 120, "BENCH", "PACKBOT")] if send else []
    steps = [[_step("UNLOAD", 90, "MOVER", "PORTER"), _step("SCAN", 10, "RFID"),
              _step("REVIEW", 20, "REVIEW")], section,
             [_step("FEEDIN", 20, "PORTER", "MOVER")], prepare]
    blocks = [[sum(x["seconds"] for x in group), sorted({r for x in group for r in x["resources"]})]
              for group in steps]
    return dict(id=f"private-template-{zone}", pieces=3, intakeN=2, zone=zone,
                kind="NEW" if send else "HOLD", send=send, units=[{"id":"private-unit"}] if send else [],
                steps=steps, blocks=blocks, stock={}, stop="private-stop")


def _stream(*arrivals):
    return [dict(id=f"private-arrival-{i}", base=f"private-template-{zone}",
                 day=second//DAY_S, arrival_s=second) for i, (zone, second) in enumerate(arrivals)]


POOLS = dict(REVIEW=2, RFID=1, ISOTECH=1, ISOMOVER=1, MOVER=2, PORTER=2, BENCH=1,
             PACKBOT=1, STAGE=2, DOCK=2)


def test_direct_work_and_held_resource_seconds_are_conserved_and_redacted():
    result = diagnose([_template("IN", send=True), _template("ISO")],
                      _stream(("IN", WINDOW_S-1), ("ISO", WINDOW_S)), POOLS)
    first, second, *_ = result["days"][0]["windows"]
    assert first["bases"]["prep_new_units"] == 1
    assert second["bases"]["zone_iso"] == 1
    assert result["days"][0]["bases"]["pieces"] == 6
    assert result["days"][0]["bases"]["unload_batches"] == 4
    report = result["horizons"]["1"]
    assert report["operations"]["assessment/ISO/EXAM"]["direct_resource_s"] == {"ISOTECH":90}
    assert report["operations"]["inbound/IN/SCAN"]["occurrences"] == 1
    assert report["resources"]["RFID"]["direct_s"] == 20
    assert report["resources"]["RFID"]["held_s"] == 240
    assert report["resources"]["RFID"]["non_direct_hold_s"] == 220
    assert report["resources"]["STAGE"]["held_s"] == 140
    assert report["resources"]["STAGE"]["direct_s"] == 0
    assert report["resource_by_stage"]["assessment"]["ISOMOVER"]["non_direct_hold_s"] == 90
    assert report["operation_modes"]["manual_with_equipment"]["serial_recipe_s"] == 250
    assert report["operation_modes"]["equipment_without_staff_role"]["serial_recipe_s"] == 140
    assert result["pools"]["DOCK"]["configured_parallel"] == 2 and "DOCK" not in report["resources"]
    assert "private-" not in json.dumps(result)


def test_arrival_cohorts_keep_day_boundaries_and_report_only_horizons():
    template = _template("IN")
    count = WINDOW_S // 120 + 1
    arrivals = [("IN", DAY_S-1)] * count + [("IN", 6*DAY_S), ("IN", 13*DAY_S), ("IN", 29*DAY_S)]
    result = diagnose([template], _stream(*arrivals), POOLS)
    assert result["horizons"]["1"]["bases"]["tickets"] == count
    assert result["days"][0]["windows"][-1]["resources"]["RFID"]["held_min_parallel"] == 2
    assert result["days"][0]["windows"][-1]["resources"]["RFID"]["direct_min_parallel"] == 1
    assert result["days"][1]["bases"] == {}
    assert [result["horizons"][key]["use"] for key in ("1", "7", "14", "30")] == [
        "development", "development", "report_only", "report_only"]
    assert result["horizons"]["7"]["peak_four_hour_window"]["RFID"]["held_s"] == count*120
    assert result["horizons"]["30"]["bases"]["tickets"] == count+3


def test_inconsistent_resource_hold_is_rejected():
    template = _template("ISO")
    template["blocks"][1][1].remove("ISOMOVER")
    with pytest.raises(ValueError, match="联锁资源"):
        diagnose([template], _stream(("ISO", 0)), POOLS)
