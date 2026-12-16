"""Reconcile complete synthetic accounting cohorts without enterprise files or simulation."""

import pytest

from experiments.linyi_calibration import accounts, validation


@pytest.fixture
def cohort():
    horizon = 172820
    orders = [
        # arrival, path, stop, net fen, gross fen, taxable grams, declared mm³
        (0, "DIRECT", "self-a", 401000, 421000, 1000000, 1000000000),
        (0, "DIRECT", "self-b", 310000, 330000, 2000000, 1000000000),
        (0, "RISK", "isolated", 550000, 570000, 1000000, 1000000000),
        (0, "SPECIAL", "special", 650000, 670000, 500000, 3200000000),
        (0, "NORMAL", "ordinary", 3450000, 3470000, 500000, 1000000000),
        (20, "DIRECT", "self-c", 300101, 320201, 1000000, 1000000000),
        (86400, "FALLBACK", "fallback", 500000, 510000, 1000000, 1000000000),
    ]
    trips = [
        dict(ids=[0, 1], call=100, arrival=110, dock=113, exit=200,
             net_margin_fen=710899, gross_margin_fen=750899, legs=[{}, {}]),
        dict(ids=[5], call=172650, arrival=172665, dock=172670, exit=172790,
             net_margin_fen=300000, gross_margin_fen=320100, legs=[{}]),
    ]
    by_order = {i: j for j, trip in enumerate(trips) for i in trip["ids"]}
    handoffs = {2: (160, 230), 3: (180, horizon), 4: (200, horizon + 1), 6: (86460, 86490)}
    bills, plans, events, stream = [], [], [], []
    for i, (arrival, path, stop, net, gross, grams, mm3) in enumerate(orders):
        bulk = path in ("DIRECT", "FALLBACK")
        declaration_required = path in ("DIRECT", "RISK", "FALLBACK")
        bills.append(dict(
            id=f"synthetic-{i}", kind="FRAME", stop=stop, netFreightFen=net, freightFen=gross,
            weightG=grams, declaredMm3=mm3, pieces=1, hard=path == "RISK",
            channel="EXPERT" if path == "SPECIAL" else "STANDARD",
            requiresDeclaration=declaration_required,
            reviewStatus="HOLD" if path == "RISK" else "UNCONFIRMED",
            gateAssumption="FACTORY_AND_RESTRAINT_PASS" if bulk else "NONE",
        ))
        plans.append(dict(bulk=bulk, book=[mm3, grams, 1], stock={"SKID": 2 if path == "FALLBACK" else 1}, jobs=[
            dict(op="UNLOAD", seconds=12, roles=["PORTER", "RECV"]),
            dict(op="SCAN", seconds=8, roles=["REVIEW"]),
            dict(op="PREP", seconds=20, roles=["TECH", "PORTER"] if bulk else ["HAND"]),
            dict(op="HANDOFF", seconds=9, roles=["HAND", "CARRIER"]),
        ]))
        trip_id = by_order.get(i, -1)
        if trip_id >= 0:
            trip = trips[trip_id]
            call, end, handoff, slot = trip["call"], trip["exit"], -1, -1
        else:
            call, end = handoffs[i]
            handoff, slot = call, end - 5
        events.append([arrival + 40, call, end, trip_id, slot, arrival, arrival + 12, arrival + 20, handoff])
        stream.append(dict(base=bills[-1]["id"], arrival_s=arrival, day=arrival // 86400))

    pools = dict(PORTER=7, REVIEW=7, TECH=4, HAND=4, CARRIER=1, INSPECTOR=1, EXPERT=3, ISOTECH=2)
    data = dict(horizon=horizon, stream=[(order[0], i) for i, order in enumerate(orders)],
                truck=dict(cost_fen=101), rules=dict(dockRoles=["INSPECTOR", "CARRIER", "FORK"], gate=2))
    arm = dict(full=True, plans=plans, pools=pools)
    result = dict(events=events, trips=trips, onTime=6)
    # Independently summed role-seconds, including both loading crews and excluding equipment.
    seconds = dict(PORTER=164, REVIEW=56, TECH=80, HAND=96, CARRIER=243, INSPECTOR=207, EXPERT=0, ISOTECH=0)
    swept = dict(laborSeconds=846, pools={role: dict(seconds=n) for role, n in seconds.items()})
    rates = {"single": {"purchase": {"billable": {"q50": [1011, 1], "q75": [1211, 1]}}}}
    policy = dict(labor_fen_per_person_hour=3600, vehicle_wait_fen_per_truck_hour=6000,
                  freight_wait_fen_per_ticket_hour=200, gross_target_fen=300000,
                  packing_fen_per_unit=dict(SKID=101, TOTE=71), handover_fen_per_ticket=13)
    roads = {stop: dict(seconds=seconds) for stop, seconds in
             [("isolated", horizon + 30 - 230), ("special", 20), ("ordinary", 20), ("fallback", 30)]}
    design = dict(cutoff_s=48 * 3600, prices=dict(mechanisms=["billable"]))
    destinations = {0: dict(complete=360, unloadFen=31, stopFen=41),
                    1: dict(complete=500, unloadFen=32, stopFen=42),
                    5: dict(complete=horizon, unloadFen=41, stopFen=43)}
    return dict(data=data, arm=arm, res=result, bills=bills, stream=stream, rates=rates, econ=policy,
                swept=swept, roads=roads, design=design, destinations=destinations)


@pytest.mark.parametrize(("fen", "ids", "grams", "expected"), [
    (0, [2, 1], {1: 1, 2: 3}, {1: 0, 2: 0}),
    (2, [9, 3, 6], {9: 1, 3: 1, 6: 1}, {3: 1, 6: 1, 9: 0}),
    (5, [9, 3, 6], {9: 1, 3: 2, 6: 4}, {3: 1, 6: 3, 9: 1}),
    (101, [8], {8: 3}, {8: 101}),
])
def test_share_distributes_indivisible_fen_by_remainder_then_row(fen, ids, grams, expected):
    assert accounts.share(fen, ids, grams) == expected
    assert accounts.share(fen, list(reversed(ids)), grams) == expected
    assert sum(expected.values()) == fen


def test_cost_conservation_and_roster_replacement(cohort):
    report, ledger = accounts.cost_model(**cohort)
    assert [(x["transport"], x["vehicleWait"], x["vehicleLabor"]) for x in ledger] == [
        (34, 2, 58), (67, 3, 116), (1011, 0, 0), (1011, 0, 0),
        (506, 0, 0), (101, 9, 240), (1011, 0, 0),
    ]
    assert [x["directCost"] for x in ledger] == [331, 425, 1089, 1090, 586, 10184, 1306]
    expected_totals = dict(count=7, paidS=432, vehicleLabor=414, transport=3741, vehicleWait=14,
                          freightWait=9623, pack=505, transfer=52, destination=104, stopTime=126,
                          net=6161101, gross=6291201, directCost=15011)
    for key, total in expected_totals.items():
        assert report["totals"][key] == total
        assert sum(group[key] for group in report["groups"].values()) == total
        assert sum(day[key] for day in report["byDay"].values()) == total
    assert report["byDay"]["2"]["directCost"] == 1306

    finance = report["finances"]
    assert finance["purchaseFen"] == 3539
    assert finance["directVehicleFen"] == 202
    assert finance["laborFen"] == 846
    assert finance["hiredPositions"] == 24
    assert finance["roles"] == ["CARRIER", "HAND", "INSPECTOR", "PORTER", "REVIEW", "TECH"]
    assert finance["shifts"] == 7
    assert finance["rosterFen"] == 24 * 7 * 28800
    assert finance["allRolesFen"] == 29 * 7 * 28800
    assert finance["netDirectFen"] == 6146090
    assert finance["grossUpperDirectFen"] == 6276190
    assert finance["netRosterFen"] == 1308536
    assert finance["grossUpperRosterFen"] == 1438636
    assert finance["netFullRosterFen"] == 300536

    primary, higher = report["prices"]
    assert primary["level"] == "q50" and primary["totalFen"] == 3539
    assert primary["directBalanceFen"] == finance["netDirectFen"]
    assert primary["rosterBalanceFen"] == finance["netRosterFen"]
    assert higher["level"] == "q75" and higher["totalFen"] == 4239
    assert higher["rosterBalanceFen"] == finance["netRosterFen"] - 700
    for side, budget in (("direct", finance["netDirectFen"]), ("roster", finance["netRosterFen"])):
        boundary = report["boundaries"][side]["billable"]
        assert boundary["budgetFen"] == budget + finance["purchaseFen"] - 1
        assert boundary["totalFen"] <= boundary["budgetFen"] < boundary["nextTotalFen"]


def test_vehicle_target_is_checked_per_truck_on_all_four_bases(cohort):
    report, ledger = accounts.cost_model(**cohort)
    trips = cohort["res"]["trips"]
    result = validation.assess(report["groups"], ledger, cohort["bills"], cohort["data"], trips, cohort["econ"])
    expected = {
        "net_margin_fen": (710899, 300000, 2),
        "gross_margin_fen": (750899, 320100, 2),
        "net_after_direct_fen": (710244, 289917, 1),
        "gross_after_direct_fen": (750244, 310017, 2),
    }
    for measure, (first, second, meet) in expected.items():
        assert [t[measure] for t in trips] == [first, second]
        counts = result["measures"][measure]
        assert (counts["total"], counts["min"], counts["meet"]) == (first + second, second, meet)
    assert [t["directExtrasFen"] for t in trips] == [655, 10083]
    assert result["minExtraFeeFen"] == 0
    assert result["sourceTemplates"] == result["requiresDeclaration"] == result["totalStops"] == 3
    assert result["recordedMargin"] is None
    assert result["fullyConfirmedDispatches"] == 0
    assert trips[1]["netIfNoOriginEvidenceFen"] == -10184
    assert trips[1]["netRegisteredGrossMarginFen"] is None
    assert trips[1]["physicalApproval"] is False

    trips[0]["net_margin_fen"] += 1
    with pytest.raises(ValueError, match="vehicle accounts"):
        validation.assess(report["groups"], ledger, cohort["bills"], cohort["data"], trips, cohort["econ"])


def test_isolated_income_sensitivity_retains_costs_and_evidence_unknowns(cohort):
    report, ledger = accounts.cost_model(**cohort)
    risk = validation.risk_view(report, ledger, cohort["bills"], cohort["data"])
    assert [x["route"] for x in ledger] == ["DIRECT", "DIRECT", "RISK", "SPECIAL", "NORMAL", "DIRECT", "FALLBACK"]
    assert risk["withoutSpecialIncomeFen"] == 108536
    assert risk["withoutThirdPartyIncomeFen"] == -3841464
    assert risk["withoutThirdPartyIncomeFen"] == report["finances"]["noOutsourcePaidExposureFen"]
    assert risk["unconfirmedSpecialNetFen"] == 1200000
    assert risk["withheldSpecialCount"] == 2
    assert risk["specialBaseCostFen"] == 2022
    assert risk["noEvidenceAllCostsRetainedFen"] == -4852565
    assert risk["extraBudgetPerSpecialIfPositiveFen"] == 654267
    assert risk["surcharge"] == {"0": 1308536, "10": 1308334, "25": 1308030, "50": 1307524}
    assert risk["confirmedRevenueUsedFen"] == 0 and risk["actualAmountReceivedFen"] is None
    assert risk["sellerQualification"] is None and risk["physicalAuthority"] is False
    assert ledger[0]["engineering"] == "FACTORY_AND_RESTRAINT_PASS"
    assert ledger[2]["declaration"] == "HOLD" and ledger[2]["externalAccepted"] is None
    assert all(row["releaseVerified"] is False and row["receiptVerified"] is None for row in ledger)
    assert all(row["creditedOnVerifiedEvidenceFen"] == 0 for row in ledger)
    for name in ("allSourceCashFen", "registeredTripMarginFen", "actualPenaltyFen", "actualProfitFen"):
        assert report["finances"][name] is None

    ledger[2]["route"] = "DIRECT"
    with pytest.raises(ValueError, match="self-isolation"):
        validation.risk_view(report, ledger, cohort["bills"], cohort["data"])


def test_handover_departure_and_receipt_have_distinct_cutoffs(cohort):
    report, ledger = accounts.cost_model(**cohort)
    horizon = cohort["data"]["horizon"]
    assert ledger[2]["originRelease"] < ledger[2]["exit"] < horizon < ledger[2]["proxy"]
    assert ledger[3]["originRelease"] < ledger[3]["exit"] == horizon < ledger[3]["proxy"]
    assert ledger[5]["exit"] < ledger[5]["proxy"] == horizon
    totals = report["totals"]
    assert totals["releasedInHorizon"] == 7
    assert totals["departedInHorizon"] == report["conditional"]["simulatedExitByCut"] == 5
    assert totals["proxyInHorizon"] == report["conditional"]["simulatedReceiptByCut"] == 3
    assert totals["netAtProxyInHorizon"] == 1211000
    assert report["pending"] == {"withCarrier": 2, "overdue": 0}
    assert report["finances"]["serviceS"] == horizon
    assert report["conditional"]["realTripsConfirmed"] == 0
    assert report["conditional"]["realClockConfirmed"] is False

    del cohort["roads"]["isolated"]
    report, ledger = accounts.cost_model(**cohort)
    assert ledger[2]["proxy"] is None
    assert report["conditional"]["missingRoad"] == 1
    assert report["totals"]["receiptKnown"] == 6
    assert report["totals"]["netAtProxyInHorizon"] == 1211000


def test_roster_extends_through_the_last_warehouse_release(cohort):
    event = cohort["res"]["events"][4]
    event[1], event[2], event[4], event[-1] = 201600, 201620, 201615, 201600
    report, ledger = accounts.cost_model(**cohort)
    finance = report["finances"]
    assert finance["serviceS"] == ledger[4]["originRelease"] == 201609
    assert finance["shifts"] == 8
    assert finance["rosterFen"] == finance["hiredPositions"] * 8 * 28800
    assert finance["laborFen"] == 846
    assert finance["netRosterFen"] == finance["netDirectFen"] + 846 - finance["rosterFen"]


def test_scan_48_hours_includes_equality_and_rejects_an_inconsistent_summary(cohort):
    report, ledger = accounts.cost_model(**cohort)
    boundary = 48 * 3600
    assert ledger[3]["exit"] - ledger[3]["scan"] == boundary
    assert ledger[3]["late"] == 0 and ledger[3]["arrivalLate"] == 1
    assert ledger[4]["exit"] - ledger[4]["scan"] == boundary + 1
    assert ledger[4]["late"] == 1
    assert report["late"] == {"total": 1, "external": 1, "seconds": 1}
    assert report["totals"]["arrivalLate"] == 2

    cohort["res"]["onTime"] = 7
    with pytest.raises(ValueError, match="cohort accounting"):
        accounts.cost_model(**cohort)


@pytest.mark.parametrize(("defect", "message"), [
    ("overlap", "monotone jobs"),
    ("labor", "labor conservation"),
    ("terminal", "terminal assignment"),
])
def test_accounting_rejects_inconsistent_ledger_inputs(cohort, defect, message):
    if defect == "overlap":
        cohort["res"]["events"][0][6] -= 1
    elif defect == "labor":
        cohort["swept"]["laborSeconds"] += 1
    else:
        del cohort["destinations"][0]
    with pytest.raises(ValueError, match=message):
        accounts.cost_model(**cohort)
