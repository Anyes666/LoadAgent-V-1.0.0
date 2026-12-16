"""Synthetic records only. The expected dimensions and masses are calculated independently."""
from copy import deepcopy

import pytest

from experiments.linyi_operations import frames


def _odd(count=1):
    # At 1.8 m per old fixture, six units exceed the available row. One unit always fits.
    active = count <= 5
    ticket = dict(id="C0001", kind="FORM" if active else "HOLD", route="FORM", hint="ODD",
                  reason=None if active else "FORM_LIMIT", flags=[], pieces=count,
                  weightG=100000 * count, declaredMm3=110000000 * count, units=[])
    parts = []
    for i in range(1, count + 1):
        parts.append(dict(unit=i, pieces=1, first=i, last=i, net_g=100000, tare_g=160000,
                          gross_g=260000, declared_mm3=110000000, mm=[1800, 1500, 820],
                          article_mm=[550, 400, 500], grid_origin_mm=[625, 550],
                          grid_pitch_mm=[600, 450], grid_cols=1))
        if active:
            ticket["units"].append(dict(
                id=f"C0001.{i}", carrier="ODD", fixture="ODD_FRAME", pieces=1, first=i, last=i,
                netG=100000, tareG=160000, grossG=260000, declaredMm3=110000000,
                mm=[1800, 1500, 820], articleMm=[550, 400, 500], gridOriginMm=[625, 550],
                gridPitchMm=[600, 450], gridCols=1, proof="HYPOTHETICAL_FIXTURE",
                staticMarginMm=None, stagedMarginMm=None, gauge=None,
                times=dict(FORM_SETUP=160, FORM_PICK=70, FORM_FIX=80, FORM_TRANSFER=135,
                           POSITION=8, FORM_PRESENT=60, FORM_LOAD=120)))
    base = dict(screen=dict(profile="base", built=True, unit_count=count),
                eligible96=active, parts=parts)
    return [ticket], {"C0001": {"base": base}}


def test_isolated_branches_and_tare_rounding():
    tickets, profiles = _odd()
    original = deepcopy((tickets, profiles))
    rows, public = frames.build(tickets, profiles)
    row = rows["C0001"]
    assert row["old"] == tickets[0]["units"] and not row["recheck"]
    assert row["trim"][0]["mm"] == [1200, 1000, 820]
    assert row["trim"][0]["gridOriginMm"] == [325, 300]
    assert row["trim"][0]["tareG"] == 160000
    assert row["scaled"][0]["grossG"] == 215600
    # 1.2 / 2.7 = 4/9. At half fixed this gives 115555.56 g before rounding.
    assert public["tareGByFixedPct"]["scaled"] == {"0": 71200, "50": 115600, "100": 160000}
    assert "C0001" not in str(public)
    row["scaled"][0]["times"]["POSITION"] = 1
    assert row["old"][0]["times"] == row["trim"][0]["times"] == tickets[0]["units"][0]["times"]
    assert (tickets, profiles) == original


def test_recheck_is_exclusive_and_requires_complete_group():
    tickets, profiles = _odd(6)
    rows, summary = frames.build(tickets, profiles)
    row = rows["C0001"]
    assert not any(row[k] for k in ("old", "trim", "scaled"))
    assert len(row["recheck"]) == 6 and summary["totals"]["recheck"]["pieces"] == 6
    assert row["recheck"][-1]["id"] == "C0001.6" and not summary["release"]
    tickets[0]["flags"] = ["FLUID"]
    row = frames.build(tickets, profiles)[0]["C0001"]
    assert not row["recheck"] and row["why"] == ["REVIEW_FLAG"]
    blocked = frames.build(*_odd(8))[0]["C0001"]
    assert not blocked["recheck"] and set(blocked["why"]) == {"SLOTS", "ROW_LENGTH"}


def test_no_fallback_to_better_profile_or_partial_load():
    tickets, profiles = _odd(6)
    p = profiles["C0001"]
    p["squat"] = p["base"]
    p["base"] = dict(screen=dict(profile="base", built=False, unit_count=0,
                                 issues=["DECK_LENGTH"]), parts=[], eligible96=False)
    row = frames.build(tickets, profiles)[0]["C0001"]
    assert row["why"] == ["BASE_UNBUILT", "DECK_LENGTH"] and not row["recheck"]
    tickets, profiles = _odd(6)
    profiles["C0001"]["base"]["parts"][-1]["first"] -= 1
    with pytest.raises(ValueError, match="piece sequence"):
        frames.build(tickets, profiles)


def test_grid_extent_includes_partial_row_and_preserves_nonmodular_limit():
    # Five long bundles use two rows, with three slots in the wider row.
    u = dict(id="C0002.1", carrier="LONG", pieces=5, netG=100000, grossG=420000, tareG=320000,
             mm=[6200, 1250, 540], articleMm=[2400, 310, 200], gridCols=3,
             gridPitchMm=[2450, 360], gridOriginMm=[675, 110])
    trim, _, trace = frames._resize(u)
    # 2*2400+50+200 = 5050. 3*310+100+200 = 1230, capped at the original 1250.
    assert trim["mm"] == [5100, 1250, 540]
    assert trim["gridOriginMm"] == [125, 110] and trace["usedMm"] == [4850, 1030]
    u["gridOriginMm"][1] = 99
    with pytest.raises(ValueError, match="original edge"):
        frames._resize(u)


def test_vehicle_edges_and_negative_clearance():
    unit = dict(mm=[9300, 2400, 2815], grossG=18000000)
    assert frames._vehicle([unit]) == []
    # A static box fits through a 2900 mm door, but raising it 85 mm violates the clearance.
    unit["mm"][2] += 1
    assert frames._vehicle([unit]) == ["LIFT_HEIGHT"]
    unit["mm"] = [9301, 2401, 2815]
    unit["grossG"] += 1
    assert set(frames._vehicle([unit])) == {"ROW_LENGTH", "WIDTH", "PAYLOAD"}


def test_pallets_are_frozen_and_counted_in_all_tare_scenarios():
    tickets, _ = _odd()
    t = tickets[0]
    t.update(kind="AUTO", route="PRECISION", hint="PLAIN")
    t["units"][0].update(carrier="PALLET", mm=[1200, 1000, 740], tareG=27000, grossG=127000)
    ledger, summary = frames.build(tickets, {})
    assert all(ledger["C0001"][branch] == t["units"] for branch in ("old", "trim", "scaled"))
    assert set(summary["tareGByFixedPct"]["scaled"].values()) == {27000}
    with pytest.raises(ValueError, match="duplicate"):
        frames.build(tickets * 2, {})
