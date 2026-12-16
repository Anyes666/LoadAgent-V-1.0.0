"""In-memory accounting checks with invented orders, prices and clocks."""

from copy import deepcopy

import pytest

from experiments.linyi_warehouse import accounting


DEADLINE = 48 * 3600


@pytest.mark.parametrize(
    "offset, expected",
    [
        (-1, (4, 0, 0, 0, 4, 0, 0, 0, 0, 4 * DEADLINE - 5)),
        (0, (5, 1, 0, 1, 3, 0, 0, 1, 0, 3 * DEADLINE - 1)),
        (1, (5, 1, 1, 1, 2, 1, 1, 2, 2, 2 * DEADLINE + 2)),
        (2, (6, 1, 1, 1, 3, 1, 2, 2, 4, 2 * DEADLINE + 5)),
    ],
    ids=["before-48h", "at-48h", "one-second-late", "new-scan-and-late-queue"],
)
def test_cut_uses_inclusive_event_times_and_strict_48_hour_deadline(offset, expected):
    orders = [
        dict(scan=0, exit=DEADLINE, hold=None),
        dict(scan=0, exit=DEADLINE + 1, hold=None),
        dict(scan=0, exit=None, hold=DEADLINE),
        dict(scan=1, exit=None, hold=None),
        dict(scan=DEADLINE, exit=None, hold=None),
        dict(scan=DEADLINE + 2, exit=None, hold=None),
    ]
    cut = accounting.at_cut(orders, DEADLINE + offset, DEADLINE)
    keys = ("registered", "timely", "late", "held", "queued", "lateHeld", "lateOpen",
            "exited", "exposureS", "openAgeS")
    assert cut == dict(at=DEADLINE + offset, lateExposure=expected[2] + expected[6],
                       **dict(zip(keys, expected, strict=True)))


def _unit(key, length, gross, net, declared, carrier):
    return dict(id=key, mm=[length, 10, 10], grossG=gross, netG=net, declaredMm3=declared, carrier=carrier)


@pytest.fixture
def ledger():
    d = DEADLINE
    truck = dict(mm=[105, 20, 20], endMm=5, gapMm=5, payload_g=100, limit_mm3=10_000, maxUnits=3)
    params = dict(deadlineS=d, horizonS=d, checkS=2, truck=truck,
                  pools=dict(RFID=1, REVIEW=3, TECH=1, INSPECTOR=1))
    scenario = dict(review=1)
    cfg = dict(costs=dict(targetFen=1000, operatorPools=["REVIEW", "TECH", "INSPECTOR"],
                          assumedShiftS=d // 2, operatorFenPerHourIllustration=7200),
               downstream=dict(setupS=4, unloadPerUnitS=2, receiptS=3))
    road = dict(n=4, median_s=200, min_s=100, max_s=350, paired_before_cutoff_n=0)
    roads = {"S1": road.copy(), "S2": road.copy()}
    units = [_unit("UA", 40, 25, 20, 61, "PALLET"), _unit("UB", 40, 35, 30, 71, "PALLET"),
             _unit("UC", 25, 35, 30, 81, "BAG")]
    tickets = [
        dict(id="A", kind="AUTO", stop="S1", units=[units[0]], pieces=2, weightG=20, declaredMm3=61),
        dict(id="B", kind="AUTO", stop="S1", units=[units[1]], pieces=3, weightG=30, declaredMm3=71),
        dict(id="C", kind="FORM", stop="S2", units=[units[2]], pieces=4, weightG=30, declaredMm3=81),
        dict(id="H", kind="HOLD", stop="S2", units=[], pieces=1, weightG=4, declaredMm3=18),
    ]
    orders = [
        dict(id="A", kind="AUTO", scan=0, decision=3, reserved=5, ready=d - 20, trip="T1", exit=d,
             hold=None, reason=None, holdArea=None),
        dict(id="B", kind="AUTO", scan=5, decision=8, reserved=15, ready=d - 16, trip="T1", exit=d,
             hold=None, reason=None, holdArea=None),
        dict(id="C", kind="FORM", scan=0, decision=5, reserved=6, ready=d - 8, trip="T2", exit=d + 1,
             hold=None, reason=None, holdArea=None),
        dict(id="H", kind="HOLD", scan=0, decision=7, reserved=None, ready=None, trip=None, exit=None,
             hold=7, reason="UNSUPPORTED", holdArea="OVERFLOW"),
    ]
    trips = [
        dict(id="T1", stop="S1", orders=["A", "B"], units=["UA", "UB"], close=d - 40, call=d - 39,
             arrive=d - 13, check=d - 10, ready=d - 16, back=d - 8, exit=d, grossG=60, outerMm3=8000,
             placements=[["UA", 5, 0, 0], ["UB", 50, 0, 0]]),
        dict(id="T2", stop="S2", orders=["C"], units=["UC"], close=d - 30, call=d - 29,
             arrive=d - 16, check=d - 14, ready=d - 8, back=d - 8, exit=d + 1, grossG=35, outerMm3=2500,
             placements=[["UC", 5, 0, 0]]),
    ]
    half = d // 2
    ops = [
        ("A", "SCAN", 0, 1, 3, ["RFID.1"]),
        ("B", "SCAN", 5, 6, 8, ["RFID.1"]),
        ("C", "SCAN", 0, 0, 1, ["RFID.1"]),
        ("C", "REVIEW", 1, 3, 5, ["REVIEW.1"]),
        ("H", "SCAN", 0, 3, 4, ["RFID.1"]),
        ("H", "REVIEW", 4, 5, 7, ["REVIEW.1"]),
        ("UA", "PREPARE_UNIT", 5, 8, 12, ["TECH.1"]),
        ("UC", "PREPARE_UNIT", 6, half - 2, half + 2, ["TECH.1"]),
        ("T1", "SECURE", d - 3, d - 3, d - 1, ["INSPECTOR.1"]),
        ("T2", "SECURE", d - 1, d - 1, d + 1, ["INSPECTOR.1"]),
    ]
    locks = [(owner, asset, left, right) for owner, _, _, left, right, assets in ops
             for asset in assets if asset != "TECH.1"]
    locks.extend([("UA", "TECH.1", 7, 14), ("UC", "TECH.1", half - 3, half + 4)])
    result = dict(orders=orders, trips=trips, ops=ops, locks=locks, last=d + 1,
                  cuts=[[half, 0, 4, 0, 1, 1], [d, 2, 2, 0, 1, 1]])
    fees = {
        "A": dict(freightFen=750, reportedTicketFen=0, settledLineFen=0),
        "B": dict(freightFen=250, reportedTicketFen=0, settledLineFen=25),
        "C": dict(freightFen=900, reportedTicketFen=None, settledLineFen=0),
        "H": dict(freightFen=120, reportedTicketFen=None, settledLineFen=0),
    }
    return dict(tickets=tickets, params=params), scenario, result, cfg, fees, roads


def test_ticket_ages_keep_post_cut_departures_and_holds_distinct(ledger):
    payload = ledger[0]
    records = accounting.account(*ledger)["orders"]
    exact, later, held = (records[key] for key in ("A", "C", "H"))
    assert exact == dict(inboundQueueS=1, reviewQueueS=None, serviceS=2, processingS=DEADLINE - 25,
                         stockAndSlotWaitS=2, consolidationS=4, cargoWaitS=6, dockQueueS=2, dockServiceS=8,
                         ageAtCutS=DEADLINE, dwellS=DEADLINE, overdueS=0, exposureAtCutS=0,
                         statusAtCut="TIMELY", actualPenaltyFen=None, directOperatorS=4)
    assert later["dwellS"] == DEADLINE + 1 and later["overdueS"] == 1
    assert (later["statusAtCut"], later["ageAtCutS"], later["exposureAtCutS"]) == ("OPEN", DEADLINE, 0)
    assert (later["reviewQueueS"], later["serviceS"], later["cargoWaitS"]) == (2, 3, 0)
    assert (held["statusAtCut"], held["ageAtCutS"], held["exposureAtCutS"]) == ("HELD", DEADLINE, 0)
    assert all(held[key] is None for key in ("dwellS", "overdueS", "stockAndSlotWaitS", "processingS",
               "consolidationS", "cargoWaitS", "dockQueueS", "dockServiceS", "actualPenaltyFen"))

    payload["params"]["horizonS"] += 1
    records = accounting.account(*ledger)["orders"]
    assert (records["C"]["statusAtCut"], records["C"]["exposureAtCutS"]) == ("LATE", 1)
    assert (records["H"]["statusAtCut"], records["H"]["exposureAtCutS"]) == ("HELD", 1)
    assert records["H"]["dwellS"] is records["H"]["overdueS"] is None


def test_vehicle_waits_envelope_and_retrospective_receipt(ledger):
    trucks = accounting.account(*ledger)["trips"]
    cargo_waits, truck_waits = trucks["T1"], trucks["T2"]
    waits = ("cargoWaitS", "truckWaitS", "cargoWaitBeforeArrivalS", "dockQueueS", "outsideWaitS",
             "truckCheckS", "loadingDockS", "totalGateS", "waitingForOfferS")
    assert tuple(cargo_waits[key] for key in waits) == (6, 0, 3, 2, 1, 2, 8, 13, 1)
    assert tuple(truck_waits[key] for key in waits) == (0, 6, 0, 0, 0, 2, 9, 17, 1)
    assert cargo_waits["netG"] == 50 and cargo_waits["tareG"] == 10 and cargo_waits["declaredMm3"] == 132
    assert cargo_waits["volumeRate"] == .8 and cargo_waits["payloadRate"] == .6
    assert cargo_waits["lengthRate"] == pytest.approx(80 / 105)
    assert cargo_waits["envelopeCentreFromDoorMm"] == 51.25
    assert (cargo_waits["historicalN"], cargo_waits["unloadServiceS"]) == (4, 8)
    assert (cargo_waits["proxyMin"], cargo_waits["proxyArrival"], cargo_waits["proxyMax"],
            cargo_waits["proxyReceiptNoQueue"]) == tuple(DEADLINE + dt for dt in (100, 200, 350, 211))
    assert all(cargo_waits[key] is None for key in ("actualArrival", "actualReceipt", "promisedArrival",
               "onTimeDelivery", "unloadingFixedPoints", "realCentreOfMassMm", "axleLoads", "dynamicStability"))


def test_money_distinguishes_known_zero_partial_join_and_unknown_actuals(ledger):
    fees = ledger[4]
    data = accounting.account(*ledger)
    exact, short = (data["trips"][key] for key in ("T1", "T2"))
    assert (exact["sourceSettledLineFen"], exact["sourceTicketGrossFen"], exact["missingTicketGross"]) == (25, 0, 0)
    assert (short["sourceSettledLineFen"], short["sourceTicketGrossFen"], short["missingTicketGross"]) == (0, None, 1)
    assert exact["maxQuoteFen"] == 0 and exact["nonnegativeQuoteCouldMeet"] is True
    assert short["maxQuoteFen"] == -100 and short["nonnegativeQuoteCouldMeet"] is False
    for trip in data["trips"].values():
        assert all(trip[key] is None for key in ("vehicleQuoteFen", "grossProxyFen", "reportedVehicleGrossFen",
                                                  "actualProfitFen", "actualThresholdMet"))
    assert tuple(data["summary"][key] for key in ("actualMargin", "actualPenalty", "actualDeliveryOnTimeRate")) == (None,) * 3

    fees["B"]["reportedTicketFen"] = None
    fees["B"]["settledLineFen"] = None
    partial = accounting.account(*ledger)["trips"]["T1"]
    assert partial["sourceTicketGrossFen"] is partial["sourceSettledLineFen"] is None
    assert partial["missingTicketGross"] == 1
    assert partial["freightFen"] == 1000 and partial["maxQuoteFen"] == 0


def test_person_seconds_split_by_order_unit_trip_shift_and_horizon(ledger):
    data = accounting.account(*ledger)
    resources = data["resources"]
    assert {key: row["directOperatorS"] for key, row in data["orders"].items()} == dict(A=4, B=0, C=6, H=2)
    assert {key: row["sharedOperatorS"] for key, row in data["trips"].items()} == dict(T1=2, T2=2)
    assert resources["byShift"] == {0: {"REVIEW": 4, "TECH": 6}, 1: {"TECH": 2, "INSPECTOR": 3},
                                    2: {"INSPECTOR": 1}}
    assert resources["laborS"] == 16 and resources["laborCutS"] == 15 and resources["illustrationFen"] == 32
    assert resources["actualPayrollFen"] is resources["staffingSavingsFen"] is None
    assert resources["byOperation"]["REVIEW"] == dict(count=2, seconds=4, readyWaitS=3, personS=4)
    roles = resources["byRole"]
    assert roles["REVIEW"]["capacity"] == roles["TECH"]["capacity"] == 1
    assert (roles["TECH"]["activeS"], roles["TECH"]["occupiedS"]) == (8, 14)
    assert (roles["INSPECTOR"]["activeCutS"], roles["INSPECTOR"]["occupiedCutS"]) == (3, 3)
    assert data["summary"]["reviewCount"] == 2 and data["summary"]["humanInterventions"] == 6


def test_rollup_reconciles_population_money_and_metric_denominators(ledger):
    original = deepcopy(ledger)
    summary = accounting.account(*ledger)["summary"]
    assert ledger == original
    assert summary["total"] == dict(n=4, freightFen=2020, pieces=10, weightG=84, declaredMm3=231)
    assert summary["shipping"] == dict(n=3, freightFen=1900, pieces=9, weightG=80, declaredMm3=213)
    assert summary["held"] == dict(n=1, freightFen=120, pieces=1, weightG=4, declaredMm3=18)
    assert summary["holdReasons"] == {"UNSUPPORTED": 1}
    assert (summary["overflow"], summary["overflowMm3"], summary["lastExit"]) == (1, 18, DEADLINE + 1)
    assert (summary["trips"], summary["singleBillTrips"], summary["positiveGateBound"],
            summary["withoutActualQuote"], summary["upperBoundMaxFen"]) == (2, 1, 1, 2, 1000)
    assert (summary["late"], summary["timely"], summary["lateEligibleShare"], summary["timelyAllShare"]) == (1, 2, 1 / 3, .5)
    assert (summary["cuts"][-1]["exited"], summary["cuts"][-1]["queued"], summary["cuts"][-1]["held"]) == (2, 1, 1)
    assert summary["ticketMetrics"]["overdueS"] == dict(n=3, sum=1, p50=0, p90=1, p95=1, max=1, mean=1 / 3)
    assert summary["ticketMetrics"]["reviewQueueS"]["n"] == 2
    assert summary["truckMetrics"]["truckWaitS"] == dict(n=2, sum=6, p50=3, p90=6, p95=6, max=6, mean=3)
    assert [summary[key] for key in ("cargoWaitCount", "truckWaitCount", "dockQueueCount", "outsideWaitCount")] == [1] * 4
    assert summary["fleetBound"]["maxAffordableVehicles"] == 1
    assert summary["fleetBound"]["capacityLowerBound"] == 2
    assert summary["fleetBound"]["allCouldMeetNecessaryCondition"] is False
    assert summary["byCarrier"] == {"PALLET": 2, "BAG": 1}
    assert summary["consumables"] == dict(wrapAndLabels=2, unitsLoaded=3, securements=2, proxyUnloads=2)
    assert summary["queuePeaks"] == {
        "outsideTrucks": dict(peak=1, first=DEADLINE - 13), "awaitingReview": dict(peak=1, first=1),
        "admissionTickets": dict(peak=1, first=3), "admissionMm3": dict(peak=81, first=5),
    }


def test_only_held_orders_have_no_shipped_denominator(ledger):
    payload, _, result, _, fees, _ = ledger
    payload["tickets"] = [ticket for ticket in payload["tickets"] if ticket["id"] == "H"]
    result["orders"] = [order for order in result["orders"] if order["id"] == "H"]
    result["trips"] = []
    result["ops"] = [op for op in result["ops"] if op[0] == "H"]
    result["locks"] = [lock for lock in result["locks"] if lock[0] == "H"]
    result["cuts"] = [[DEADLINE, 0, 1, 0, 1, 1]]
    fees["H"]["freightFen"] = 0
    summary = accounting.account(*ledger)["summary"]
    assert summary["trips"] == 0 and summary["held"]["n"] == 1 and summary["held"]["freightFen"] == 0
    assert summary["lastExit"] is summary["upperBoundMaxFen"] is summary["lateEligibleShare"] is None
    assert summary["timelyAllShare"] == 0 and summary["ticketMetrics"]["dwellS"]["mean"] is None
    assert summary["truckMetrics"]["truckWaitS"]["n"] == 0


@pytest.mark.parametrize(
    "mm, gross, expected",
    [
        ([(10, 1, 1)] * 3, [10, 10, 10], 2),
        ([(10, 1, 1)] * 2, [50, 51], 2),
        ([(10, 9, 10), (10, 10, 10)], [10, 10], 2),
        ([(40, 1, 1), (41, 1, 1)], [10, 10], 2),
        ([(10, 1, 1)] * 2, [50, 50], 1),
        ([(10, 9, 10)] * 2, [10, 10], 1),
        ([(40, 1, 1)] * 2, [10, 10], 1),
    ],
    ids=["count", "payload", "volume", "length", "exact-payload-and-count", "exact-volume", "exact-length"],
)
def test_each_independent_capacity_dimension_and_exact_limits(mm, gross, expected):
    truck = dict(mm=[110, 20, 20], endMm=10, gapMm=10, payload_g=100, limit_mm3=1800, maxUnits=2)
    goods = [dict(id="A", stop="S", units=[dict(mm=shape, grossG=weight, carrier="P")
                                          for shape, weight in zip(mm, gross, strict=True)])]
    bounds = accounting.lower_bounds(goods, dict(targetFen=100), truck, {"A": dict(freightFen=100)})
    assert bounds["capacityLowerBound"] == bounds["sameFamilyLowerBound"] == expected
    assert bounds["minTargetFen"] == expected * 100


def test_grouping_capacity_and_money_bounds_include_exact_target_and_empty_population():
    truck = dict(mm=[110, 20, 20], endMm=10, gapMm=10, payload_g=100, limit_mm3=1800, maxUnits=4)
    costs = dict(targetFen=100)
    goods = [dict(id=key, stop=stop, units=[dict(mm=(10, 1, 1), grossG=10, carrier=family)])
             for key, stop, family in [("A", "N", "P"), ("B", "N", "Q"), ("C", "S", "P")]]
    prices = {key: dict(freightFen=fee) for key, fee in [("A", 60), ("B", 40), ("C", 99)]}
    assert accounting.lower_bounds(goods, costs, truck, prices) == dict(
        orders=3, units=3, freightFen=199, slotLowerBound=1, capacityLowerBound=1, singleStopLowerBound=2,
        sameFamilyLowerBound=3, minTargetFen=100, maxAffordableVehicles=1, groupsByStop=2,
        shortEvenByStop=1, allCouldMeetNecessaryCondition=True)
    assert accounting.lower_bounds([], costs, truck, {}) == dict(
        orders=0, units=0, freightFen=0, slotLowerBound=0, capacityLowerBound=0, singleStopLowerBound=0,
        sameFamilyLowerBound=0, minTargetFen=0, maxAffordableVehicles=0, groupsByStop=0,
        shortEvenByStop=0, allCouldMeetNecessaryCondition=True)


def test_percentiles_and_half_open_queue_boundaries():
    assert accounting.sample([]) == dict(n=0, sum=0, p50=None, p90=None, p95=None, max=None, mean=None)
    assert accounting.sample(range(19, -1, -1)) == dict(n=20, sum=190, p50=9.5, p90=17, p95=18, max=19, mean=9.5)
    assert accounting.peak([]) == accounting.peak([(0, 0, 100)]) == dict(peak=0, first=None)
    assert accounting.peak([(4, 5, 2), (3, 5, 3), (2, 3, 5), (3, 3, 100)]) == dict(peak=5, first=2)
    for interval in [(-1, 2, 1), (2, 1, 1), (1, 2, -1)]:
        with pytest.raises(ValueError, match="queue interval"):
            accounting.peak([interval])


def test_rejects_wrong_gross_cut_and_unreconciled_labor(ledger):
    _, _, result, *_ = ledger
    result["trips"][0]["grossG"] += 1
    with pytest.raises(ValueError, match="vehicle account"):
        accounting.account(*ledger)
    result["trips"][0]["grossG"] -= 1

    result["cuts"][0][2] += 1
    with pytest.raises(ValueError, match="cut check"):
        accounting.account(*ledger)
    result["cuts"][0][2] -= 1

    _, operation, ready, start, end, assets = result["ops"][-1]
    result["ops"][-1] = ("orphan", operation, ready, start, end, assets)
    with pytest.raises(ValueError, match="cost centre reconciliation"):
        accounting.account(*ledger)


@pytest.mark.parametrize("value", [None, True, 1.5], ids=["missing", "boolean", "fractional-fen"])
def test_rejects_missing_or_invalid_revenue(ledger, value):
    fees = ledger[4]
    fees["A"]["freightFen"] = value
    with pytest.raises(ValueError, match="missing or invalid freightFen"):
        accounting.account(*ledger)


def test_trip_rejects_negative_dock_queue_and_nonretrospective_road_evidence(ledger):
    payload, _, result, cfg, fees, roads = ledger
    units = {unit["id"]: unit for ticket in payload["tickets"] for unit in ticket["units"]}
    truck = payload["params"]["truck"]
    trip = result["trips"][0]
    road = roads[trip["stop"]]
    simultaneous = accounting.trip_times(dict(trip, ready=trip["check"], back=trip["check"]),
                                         cfg, truck, fees, road, units, 2)
    assert simultaneous["cargoWaitS"] == simultaneous["truckWaitS"] == simultaneous["dockQueueS"] == 0
    with pytest.raises(ValueError, match="invalid truck or dock service interval"):
        accounting.trip_times(dict(trip, back=trip["check"] - 1), cfg, truck, fees, road, units, 2)
    with pytest.raises(ValueError, match="invalid truck or dock service interval"):
        accounting.trip_times(dict(trip, exit=trip["back"]), cfg, truck, fees, road, units, 2)
    with pytest.raises(ValueError, match="retrospective scope"):
        accounting.trip_times(trip, cfg, truck, fees, dict(road, paired_before_cutoff_n=1), units, 2)
