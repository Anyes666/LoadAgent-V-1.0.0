"""Hand-built simulations only. No Java, enterprise inputs or archived outputs."""
from copy import deepcopy

import pytest

from experiments.linyi_warehouse import oracle


@pytest.fixture
def ledger():
    # The ticket exactly fills the permitted length, payload and outer volume.
    # Two units share a table. The second waits for the first one to leave.
    scenario = dict(id="FORM", precision=False, forms=True, clock=1, review=1)
    truck = dict(mm=[9600, 2400, 2300], door_mm=[1001, 1000], gapMm=50, endMm=75,
                 payload_g=240, limit_mm3=2*4700*1001*1000, maxUnits=2)
    params = dict(waveS=10, stockS=10, stock={"BAG": 2}, horizonS=86400, maxS=90000,
                  stageCount=2, offers=1, holdMm3=10, truck=truck, deadlineS=23,
                  scanS=1, reviewS=1, responseS=1, approachS=1, checkS=1,
                  backS=1, prepareS=1, secureS=1, exitS=1)
    times = dict.fromkeys("FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER POSITION FORM_PRESENT FORM_LOAD".split(), 1)
    units = [dict(id=k, mm=[4700, 1001, 1000], pieces=2, netG=100, tareG=20, grossG=120,
                  declaredMm3=100, carrier="BAG", times=times.copy(), first=1+2*i, last=2+2*i)
             for i, k in enumerate(("A.1", "A.2"))]
    shipment = dict(id="A", stop="S", route="FORM", kind="FORM", reason=None, scans=[1, 0, 2],
                    pieces=4, weightG=200, declaredMm3=200, units=units)
    held = dict(id="B", stop="S", route="HOLD", kind="HOLD", reason="UNKNOWN", scans=[1, 1, 2],
                pieces=1, weightG=3, declaredMm3=11, units=[])
    payload = dict(tickets=[shipment, held], params=params, scenarios=[scenario], production=False,
                   optimization=False, realRelease=False)
    orders = [dict(id="A", kind="FORM", reason=None, scan=0, screen=1, decision=2, reserved=2,
                   ready=10, trip="T", exit=23, hold=None, holdArea=None),
              dict(id="B", kind="HOLD", reason="UNKNOWN", scan=1, screen=2, decision=3, reserved=None,
                   ready=None, trip=None, exit=None, hold=3, holdArea="OVERFLOW")]
    trip = dict(id="T", stop="S", carrier="BAG", orders=["A"], units=["A.1", "A.2"], close=10, call=10,
                arrive=12, check=13, ready=10, back=13, exit=23, bay="DOCK.1",
                placements=[["A.1", 4825, 699.5, 0], ["A.2", 75, 699.5, 0]],
                grossG=240, outerMm3=truck["limit_mm3"])
    ops, locks = [], []

    def sequence(owner, at, sequence, ready=None):
        for line in sequence:
            step, *roles = line.split()
            ops.append([owner, step, at if ready is None else ready, at, at+1, [r+".1" for r in roles]])
            for role in roles:
                if role not in ("TABLE", "DOCK", "FORK"):
                    locks.append([owner, role+".1", at, at+1])
            ready = None
            at += 1

    sequence("A", 0, ["SCAN RFID", "REVIEW REVIEW"])
    sequence("B", 1, ["SCAN RFID", "REVIEW REVIEW"])
    for i, key in enumerate(trip["units"]):
        sequence(key, 2+4*i, ["FORM_SETUP TABLE TECH", "FORM_PICK TABLE RIG", "FORM_FIX TABLE TECH",
                              "FORM_TRANSFER TABLE SHUTTLE"], ready=2)
        locks.extend([[key, "TABLE.1", 2+4*i, 6+4*i], [key, f"STAGE.{i+1}", 2, 17+3*i],
                      ["T", "FORK.1", 15+3*i, 18+3*i]])
    sequence("T", 10, ["BOOK", "INBOUND", "CHECKIN GATE", "BACK DOCK YARD", "PREPARE DOCK"] +
             ["POSITION DOCK FORK", "FORM_PRESENT DOCK FORK SHUTTLE", "FORM_LOAD DOCK FORK"]*2 +
             ["SECURE DOCK INSPECTOR", "EXIT DOCK YARD GATE"])
    locks.append(["T", "DOCK.1", 13, 23])
    params["pools"] = {dev.split(".")[0]: 1 for _, dev, *_ in locks}
    params["pools"].update(STAGE=2, REVIEW=4)
    stock = [[0, "BAG", 2, 2, "SUPPLY"], [2, "BAG", -2, 0, "A"], [10, "BAG", 2, 2, "SUPPLY"]]
    result = dict(id="FORM", orders=orders, trips=[trip], ops=ops, locks=locks, stock=stock,
                  last=86400, cuts=[[86400, 1, 1, 1, 1, 1]], release=False)
    return payload, scenario, result, [*range(24), 86400]


def test_valid_exact_fit_wait_and_half_open_reuse(ledger):
    _, _, result, _ = ledger
    result["ops"].reverse()
    result["locks"].reverse()
    original = deepcopy(ledger)
    summary = oracle.verify(*ledger)
    assert summary["capacity_peak"]["STAGE"] == 2
    assert summary["closing_stock"] == {"BAG": 2}
    assert summary["held"] == summary["shipped"] == summary["trips"] == 1
    assert summary["units"] == 2 and ledger == original


@pytest.mark.parametrize("change", [
    lambda p, s, r, c: r["orders"].pop(),
    lambda p, s, r, c: r["orders"][0].update(ready=9),
    lambda p, s, r, c: r["orders"][1].update(holdArea="HOLD"),
    lambda p, s, r, c: r["orders"][1].update(trip="T"),
    lambda p, s, r, c: s.update(forms=False),
    lambda p, s, r, c: p["tickets"][0]["units"][0].update(netG=99, grossG=119),
    lambda p, s, r, c: p["tickets"][0]["units"][0].update(declaredMm3=99),
    lambda p, s, r, c: p["tickets"][0]["units"][0].update(pieces=1),
    lambda p, s, r, c: p["tickets"][0]["units"][1].update(first=2, last=3),
    lambda p, s, r, c: p["tickets"][0]["units"][0]["times"].update(FORM_PRESENT=2),
    lambda p, s, r, c: r["ops"][0].__setitem__(2, False),
    lambda p, s, r, c: r["ops"][8].__setitem__(2, 6),
    lambda p, s, r, c: r["ops"][8][5].pop(),
    lambda p, s, r, c: r["ops"].append(r["ops"][0]),
    lambda p, s, r, c: r["locks"].pop(),
    lambda p, s, r, c: r["locks"].append(r["locks"][0]),
    lambda p, s, r, c: r["locks"][0].__setitem__(1, "RFID.01"),
    lambda p, s, r, c: next(x for x in r["locks"] if x[1]=="STAGE.1").__setitem__(3, 16),
    lambda p, s, r, c: next(x for x in r["locks"] if x[1]=="STAGE.2").__setitem__(1, "STAGE.1"),
    lambda p, s, r, c: p["params"]["pools"].update(TABLE=2),
    lambda p, s, r, c: r["stock"].pop(1),
    lambda p, s, r, c: r["stock"].pop(),
    lambda p, s, r, c: r["stock"][1].__setitem__(2, -1),
    lambda p, s, r, c: r["stock"][1].__setitem__(3, 1),
    lambda p, s, r, c: r["stock"][1].__setitem__(4, "B"),
    lambda p, s, r, c: r["stock"][2].__setitem__(0, 9),
    lambda p, s, r, c: r["trips"][0]["orders"].append("A"),
    lambda p, s, r, c: r["trips"][0]["units"].reverse(),
    lambda p, s, r, c: r["trips"][0]["placements"][1].__setitem__(1, 76),
    lambda p, s, r, c: r["trips"][0]["placements"][1].__setitem__(2, 699),
    lambda p, s, r, c: r["trips"][0]["placements"][1].__setitem__(3, False),
    lambda p, s, r, c: r["trips"][0].update(close=9),
    lambda p, s, r, c: r["trips"][0].update(stop="OTHER"),
    lambda p, s, r, c: r["trips"][0].pop("bay"),
    lambda p, s, r, c: r["trips"][0].update(carrier="OTHER"),
    lambda p, s, r, c: p["params"]["truck"].update(door_mm=[1000, 1000]),
    lambda p, s, r, c: p["params"]["truck"].update(payload_g=239),
    lambda p, s, r, c: p["params"]["truck"].update(limit_mm3=2*4700*1001*1000-1),
    lambda p, s, r, c: p["params"]["truck"].update(maxUnits=1),
    lambda p, s, r, c: r["cuts"][0].__setitem__(3, 2),
    lambda p, s, r, c: r.update(release=True),
    lambda p, s, r, c: c.remove(3),
    lambda p, s, r, c: c.insert(-1, 24),
    lambda p, s, r, c: c.insert(-1, 23),
])
def test_rejects_tampering(ledger, change):
    change(*ledger)
    with pytest.raises(ValueError):
        oracle.verify(*ledger)


def test_cannot_split_a_waiting_lock_into_partial_uses(ledger):
    result = ledger[2]
    result["locks"].remove(["A.1", "TABLE.1", 2, 6])
    result["locks"].extend([["A.1", "TABLE.1", 2, 3], ["A.1", "TABLE.1", 3, 6]])
    with pytest.raises(ValueError, match="持锁"):
        oracle.verify(*ledger)


def test_same_second_stage_allocations_use_smallest_free_instance(ledger):
    a, b = [row for row in ledger[2]["locks"] if row[1].startswith("STAGE.")]
    a[1], b[1] = b[1], a[1]
    with pytest.raises(ValueError, match="存位分配"):
        oracle.verify(*ledger)


@pytest.mark.parametrize("mode,reason", [("FORM", "FORM_OFF"), ("AUTO", "PRECISION_BLOCK")])
def test_scenario_switches_block_whole_ticket(ledger, mode, reason):
    payload, scenario, result, clock = ledger
    scenario["forms"] = False
    payload["tickets"][0].update(kind=mode, route="PRECISION" if mode == "AUTO" else "FORM")
    if mode == "AUTO":
        for unit in payload["tickets"][0]["units"]:
            unit["carrier"] = "PALLET"
    result["orders"][0].update(kind="HOLD", reason=reason, hold=2, holdArea="OVERFLOW",
                               reserved=None, ready=None, exit=None, trip=None)
    result.update(ops=result["ops"][:4], locks=result["locks"][:4], trips=[], stock=result["stock"][:1],
                  cuts=[[86400, 0, 2, 2, 2, 2]])
    clock[:] = [0, 1, 2, 3, 10, 86400]
    assert oracle.verify(*ledger)["held"] == 2
    result["orders"][0]["reason"] = "UNKNOWN"
    with pytest.raises(ValueError, match="分流"):
        oracle.verify(*ledger)


def test_ninth_pallet_needs_supply_and_ready_precedes_empty_return():
    # Focus on the local chain. Trips and slots are exercised by the ledger fixture.
    params = dict(scanS=1, magazineN=8, magazineS=14)
    names = "ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN".split()
    active, orders, groups = {}, {}, {}
    for i in range(9):
        owner, unit, at = f"O{i}", f"U{i}", 50*i
        groups[owner] = [[owner, "SCAN", at, at, at+1, []]]
        active[owner] = dict(units=[dict(id=unit, times=dict.fromkeys(names, 1))])
        orders[owner] = dict(kind="AUTO", scan=at, screen=at+1, decision=at+1, reserved=at+1)
        at += 1
        groups[unit] = []
        for step in names[:4] + (["SUPPLY"] if i == 8 else []) + names[4:]:
            end = at + (14 if step == "SUPPLY" else 1)
            groups[unit].append([unit, step, at, at, end, []])
            at = end
        orders[owner]["ready"] = at - 1
    oracle._inhouse(orders, active, groups, params)
    with pytest.raises(ValueError, match="补给"):
        oracle._inhouse(orders, active, groups, {**params, "magazineN": 9})
    orders["O8"]["ready"] += 1
    with pytest.raises(ValueError, match="入位"):
        oracle._inhouse(orders, active, groups, params)


def test_waits_must_be_supported_by_capacity_over_the_entire_interval():
    full = {"TABLE": [(2, 5), (7, 9)], "TECH": [(5, 7)]}
    oracle._blocked(full, full.keys(), 2, 9)
    full["TECH"] = [(5, 6)]
    with pytest.raises(ValueError, match="可用资源"):
        oracle._blocked(full, full.keys(), 2, 9)
    orders = {"A": dict(decision=2, reserved=9)}
    tickets = {"A": dict(units=[dict(carrier="BAG")]*2)}
    stock = [[0, "BAG", 2, 2, "SUPPLY"], [9, "BAG", -2, 0, "A"]]
    stage = {"OTHER": (1, 9)}
    oracle._admission({"stageCount": 2}, orders, tickets, stage, stock)
    with pytest.raises(ValueError, match="未准入"):
        oracle._admission({"stageCount": 3}, orders, tickets, stage, stock)


def test_parking_is_held_from_checkin_until_back_finishes_including_wait(ledger):
    payload, _, result, clock = ledger
    params = payload["params"]
    params["pools"]["PARK"] = 2
    params["palletLoadS"] = list(range(8, 1, -1))  # No effect on FORM_LOAD.
    payload["tickets"][0]["units"][1]["times"]["FORM_TRANSFER"] = 5
    result["orders"][0].update(ready=14, exit=24)
    result["trips"][0].update(ready=14, back=14, exit=24)
    result["cuts"][0][3] = 2
    clock.insert(-1, 24)
    for op in result["ops"]:
        if op[1] in ("CHECKIN", "BACK"):
            op[5].append("PARK.1")
        if op[0] == "A.2" and op[1] == "FORM_TRANSFER":
            op[4] = 14
        if op[0] == "T" and op[3] >= 13:
            op[2:5] = [v+1 for v in op[2:5]]
    for lock in result["locks"]:
        if lock[0] == "A.2" and lock[3] == 10:
            lock[3] = 14
        if lock[1].startswith("STAGE"):
            lock[3] += 1
        if lock[0] == "T" and lock[2] >= 13:
            lock[2:4] = [v+1 for v in lock[2:4]]
    result["locks"].append(["T", "PARK.1", 12, 15])
    assert oracle.verify(*ledger)["capacity_peak"]["PARK"] == 1
    result["locks"][-1][-1] = 13
    result["locks"].append(["T", "PARK.1", 14, 15])
    with pytest.raises(ValueError, match="持锁"):
        oracle.verify(*ledger)


def test_gate_wait_does_not_occupy_parking_before_checkin():
    # Isolate check-in and backing, with a third truck arriving while both
    # parking places are occupied and the gate is free.
    params = dict(pools=dict(PARK=2, GATE=1, YARD=1, DOCK=1), stageCount=1)
    groups, locks = {}, []
    # Truck 0 exits through the gate at 4. Truck 2 therefore enters at 5.
    for i, (arrival, entry, back, place) in enumerate([(0, 0, 3, 1), (1, 1, 5, 2), (2, 5, 7, 1)]):
        k, park = str(i), f"PARK.{place}"
        groups[k] = [[k, "CHECKIN", arrival, entry, entry+1, ["GATE.1", park]],
                     [k, "BACK", back, back, back+1, ["DOCK.1", "YARD.1", park]],
                     [k, "EXIT", back+1, back+1, back+2, ["DOCK.1", "YARD.1", "GATE.1"]]]
        locks.extend([[k, "GATE.1", entry, entry+1], [k, park, entry, back+1],
                      [k, "DOCK.1", back, back+2], [k, "YARD.1", back, back+1],
                      [k, "YARD.1", back+1, back+2], [k, "GATE.1", back+1, back+2]])
    assert oracle._locks(params, 1, locks, groups, {}, set(range(10)), [])["PARK"] == 2
    locks[-5][2] = 2
    with pytest.raises(ValueError, match="重复占用"):
        oracle._locks(params, 1, locks, groups, {}, set(range(10)), [])


def test_load_position_counts_across_tickets_and_legacy_uses_unit_time(ledger):
    payload, _, result, _ = ledger
    params = payload["params"]
    first, second = payload["tickets"][0]["units"]
    for u in (first, second):
        u.update(carrier="PALLET", times={"POSITION": 1, "PRESENT": 1, "LOAD": 9})
    active = {k: dict(stop="S", units=[unit]) for k, unit in zip("AB", [first, second])}
    orders = {k: dict(kind="AUTO", trip="T", reserved=2, ready=10, exit=24) for k in active}
    trip = result["trips"][0]
    trip.update(carrier="PALLET", orders=["A", "B"], exit=24)
    ops = [op for op in result["ops"] if op[0] == "T"]
    for op in ops:
        op[1] = op[1].removeprefix("FORM_")
        if op[3] == 20:
            op[4] += 1
        elif op[3] > 20:
            op[2:5] = [v+1 for v in op[2:5]]
    args = (params, {"T": trip}, orders, active, {"T": ops}, set(range(25)))
    with pytest.raises(ValueError, match="LOAD"):
        oracle._trips(*args)
    params["palletLoadS"] = [1, 2, 3, 4, 5, 6, 7]
    assert oracle._trips(*args) == {"A.1": (2, 17), "A.2": (2, 20)}
    params["palletLoadS"][1] = 1
    with pytest.raises(ValueError, match="LOAD"):
        oracle._trips(*args)
    params["palletLoadS"] = [1, 2, 3, 4, 5, 6, False]
    with pytest.raises(ValueError, match="时长表"):
        oracle._trips(*args)
    params.pop("palletLoadS")
    first["times"]["LOAD"], second["times"]["LOAD"] = 1, 2
    assert oracle._trips(*args)["A.2"] == (2, 20)


def test_dispatch_preserves_last_matching_group_and_offer_fifo(ledger):
    params = ledger[0]["params"]
    params["truck"].update(maxUnits=7, payload_g=9999, limit_mm3=10**12)
    params["offers"] = 2
    # Interleaved stops. D cannot join A+C. E would fit A+C as well but must
    # join the newest matching vehicle. A different carrier opens another trip.
    active, orders = {}, {}
    for key, stop, carrier, length, reserved in [
            ("A", "S", "BAG", 4400, 0), ("B", "Q", "BAG", 3500, 0),
            ("C", "S", "BAG", 3500, 3), ("D", "S", "BAG", 1501, 4),
            ("E", "S", "BAG", 1000, 4), ("F", "S", "COIL", 1000, 4),
            ("G", "S", "BAG", 1000, 10), ("H", "S", "BAG", 1000, 40)]:
        active[key] = dict(stop=stop, units=[dict(carrier=carrier, mm=[length, 1000, 1000], grossG=1)])
        orders[key] = dict(reserved=reserved)
    trips = {i: dict(orders=list(keys), close=close, call=call)
             for i, (keys, close, call) in enumerate([("AC", 10, 10), ("B", 10, 10), ("DE", 10, 20),
                                                     ("F", 10, 20), ("G", 20, 30), ("H", 50, 50)])}
    args = (params, trips, active, orders, list(active))
    oracle._dispatch(*args)
    trips[2]["call"], trips[1]["call"] = 10, 20
    with pytest.raises(ValueError, match="先进先出"):
        oracle._dispatch(*args)
    trips[2]["call"], trips[1]["call"] = 20, 10
    trips[0]["orders"].append(trips[2]["orders"].pop())
    with pytest.raises(ValueError, match="组车"):
        oracle._dispatch(*args)


@pytest.mark.parametrize("change", [
    lambda p: p["tickets"][1].update(pieces=0),
    lambda p: p["tickets"][1].update(weightG=False),
    lambda p: p["tickets"][1].update(declaredMm3=-1),
    lambda p: p["tickets"][0].update(flags=["UNRESOLVED"]),
    lambda p: p["tickets"][0].pop("flags"),
    lambda p: p["tickets"][0].update(route="CONDITIONAL"),
    lambda p: p["params"].update(endClearanceMm=150),
    lambda p: p["tickets"][0].update(kind="AUTO", flags=["UNRESOLVED"]),
    lambda p: p["tickets"][0].update(lane="L02"),
    lambda p: p["params"]["stopLanes"].update({"L01-P01": "L02"}),
    lambda p: p["tickets"][1].update(stop="L01-P02"),
])
def test_optional_source_evidence_and_safety(ledger, change):
    payload, _, result, _ = ledger
    payload["params"]["stopLanes"] = {"L01-P01": "L01"}
    for ticket in payload["tickets"]:
        ticket.update(stop="L01-P01", lane="L01", flags=[] if ticket["kind"]=="FORM" else ["HOLD"])
    result["trips"][0]["stop"] = "L01-P01"
    oracle.verify(*ledger)
    change(payload)
    with pytest.raises(ValueError, match="正整数|安全标记|候选站点|准入路径|两端净距"):
        oracle.verify(*ledger)
