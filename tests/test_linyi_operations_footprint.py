import json

import pytest

from experiments.linyi_operations.footprint import review


def _bag(**changes):
    return dict(dict(id="synthetic-unit", carrier="BAG", first=1, last=3, pieces=3,
                     netG=150_002, tareG=60_000, grossG=210_002, declaredMm3=900_002,
                     mm=[900, 700, 340], articleMm=[300, 200, 100],
                     gridOriginMm=[135, 135], gridPitchMm=[330, 230], gridCols=2), **changes)


def _ticket(*units, **changes):
    return dict(dict(id="synthetic-ticket", route="FORM", kind="FORM", hint="BAG", units=list(units),
                     pieces=sum(u["pieces"] for u in units), weightG=sum(u["netG"] for u in units),
                     declaredMm3=sum(u["declaredMm3"] for u in units)), **changes)


def test_narrow_fixture_reconstructs_integer_shares_and_partial_row_projection():
    ticket = _ticket(_bag())
    original = json.dumps(ticket)
    summary, units = review([ticket])
    checked = units["synthetic-unit"]
    pieces = checked["placements"]
    assert [p["weightG"] for p in pieces] == [50_001, 50_001, 50_000]
    assert [p["declaredMm3"] for p in pieces] == [300_001, 300_001, 300_000]
    assert [p["originMm"] for p in pieces] == [[135, 135, 180], [135, 365, 180], [465, 135, 180]]
    assert [s["partialRow"] for s in checked["projectionSteps"]] == [True, False, True]
    assert checked["netHeightMm"] == 100
    assert checked["minEdgeMm"] == 135
    final = checked["finalProjection"]
    assert final["grossG"] == 210_002
    assert final["centroidMm"][2] == pytest.approx(230 * 150_002 / 210_002)
    assert final["transverseOffsetMm"] == pytest.approx(-115 * 50_000 / 210_002)
    assert final["insideDeckProjection"] is True
    assert summary["maxTransverseOffsetMm"] == pytest.approx(115 * 50_001 / 110_001)
    assert summary["maxPartialRowTransverseOffsetMm"] == summary["maxTransverseOffsetMm"]
    assert summary["maxFinalTransverseOffsetMm"] == abs(final["transverseOffsetMm"])
    assert summary["partialRowUnits"] == summary["passedUnits"] == 1
    assert summary["release"] is summary["supportVerified"] is False
    assert "synthetic" not in json.dumps(summary)
    assert original == json.dumps(ticket)


def test_hold_alternative_uses_actual_carrier_and_changed_grid():
    alternative = _bag(carrier="DRUM", pieces=2, last=2, netG=200_000, tareG=90_000,
                       grossG=290_000, mm=[1400, 1400, 660], articleMm=[400, 400, 400],
                       gridOriginMm=[77, 200], gridPitchMm=[470, 490], gridCols=2)
    ticket = _ticket(alternative, kind="HOLD", reason="HARD_REVIEW")
    pallet = _ticket(_bag(id="synthetic-pallet", carrier="PALLET"))
    ignored = _ticket(_bag(id="synthetic-auto"), route="CONDITIONAL", kind="AUTO")
    summary, units = review([ticket, pallet, ignored, _ticket(kind="HOLD")])
    assert summary["tickets"] == summary["passedUnits"] == 1
    assert summary["skippedPalletUnits"] == 1
    assert list(summary["byCarrier"]) == ["DRUM"]
    assert set(units) == {"synthetic-unit"}
    assert units["synthetic-unit"]["placements"][1]["originMm"] == [77, 690, 180]


def test_bad_grid_fails_clearance_pitch_capacity_overlap_and_height():
    bad = _bag(mm=[900, 700, 339], gridOriginMm=[350, 520], gridPitchMm=[299, 150])
    summary, units = review([_ticket(bad)])
    issues = units["synthetic-unit"]["issues"]
    assert set(issues) == {"NET_HEIGHT", "GRID_PITCH", "GRID_CAPACITY", "EDGE_CLEARANCE", "PIECE_OVERLAP"}
    assert summary["failedTickets"] == summary["failedUnits"] == 1
    assert summary["passedUnits"] == 0


def test_ticket_partition_and_residual_allocation_are_independent_of_total_sums():
    first = _bag(id="synthetic-first", pieces=2, last=2, netG=100_001, grossG=160_001,
                 declaredMm3=600_002)
    second = _bag(id="synthetic-second", first=2, last=2, pieces=1, netG=50_001, grossG=110_001,
                  declaredMm3=300_000, gridCols=1)
    summary, units = review([_ticket(first, second)])
    assert summary["ticketIssueCounts"] == {"TICKET_PIECE_SEQUENCE": 1}
    assert summary["failedUnits"] == 2
    assert "PIECE_ALLOCATION" in units["synthetic-first"]["issues"]
    assert "PIECE_ALLOCATION" in units["synthetic-second"]["issues"]


@pytest.mark.parametrize(("carrier", "article", "height"), [
    ("DRUM", [100, 100, 100], 360), ("COIL", [100, 100, 100], 440),
])
def test_cylinders_use_declared_solid_volume_capacity(carrier, article, height):
    cylinder = _bag(carrier=carrier, pieces=1, last=1, netG=10_000, grossG=70_000,
                    declaredMm3=800_000, articleMm=article, mm=[900, 700, height],
                    gridCols=1, gridPitchMm=[150, 150])
    _, units = review([_ticket(cylinder)])
    unit = units["synthetic-unit"]
    assert unit["pieceCapacityMm3"] == 785_398
    assert unit["issues"] == ["PIECE_VOLUME_CAPACITY"]


def test_fixture_and_per_piece_mass_limits_checked_separately():
    drum = _bag(carrier="DRUM", pieces=4, last=4, netG=2_000_001, tareG=90_000,
                grossG=2_090_000, mm=[1400, 1400, 660], articleMm=[400, 400, 400],
                gridOriginMm=[100, 200], gridPitchMm=[450, 450], gridCols=2)
    _, units = review([_ticket(drum)])
    assert set(units["synthetic-unit"]["issues"]) == {
        "GROSS_CONSERVATION", "UNIT_GROSS_LIMIT", "PIECE_MASS_LIMIT",
    }
