"""仅使用合成的单元作业和单车交接记录。"""

import pytest

from experiments.linyi_service.motion_check import inspect_motion


def _sample(family="TOTE", mixed=True):
    params = dict(responseS=5, approachS=6, checkS=7, backS=8, prepareS=9,
                  secureS=10, exitS=11, magazineN=1, magazineS=4)
    ops = []

    def action(owner, step, queued, duration, roles="", wait=0):
        start = queued + wait
        assets = [r if "." in r else r + ".1" for r in roles.split()]
        ops.append([owner, step, queued, start, start + duration, assets])
        return start + duration

    auto = dict.fromkeys("ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN".split(), 1)
    auto.update(POSITION=2, PRESENT=3, LOAD=4)
    form = dict(FORM_SETUP=3, FORM_PICK=4, FORM_FIX=5, FORM_TRANSFER=6,
                POSITION=3, FORM_PRESENT=4, FORM_LOAD=5)
    new = dict(GAUGE=10, BUILD=1, BIND=1, DOLLY=1, POSITION=4, PRESENT=5, LOAD=6)
    pallets = [dict(id=f"P.{j}", times=auto.copy(), carrier="PALLET", mm=[1000, 800, 200]) for j in (1, 2)]
    drum = dict(id="Q.1", times=form, carrier="DRUM", mm=[1000, 800, 200])
    packs = [dict(id=f"R.{j}", times=dict(new, GAUGE=t), carrier=family, mm=[501, 500, 400])
             for j, t in [(1, 10), (2, 1)]]
    bills = [dict(id="P", kind="AUTO", side="A", reentry=False, units=pallets),
             dict(id="Q", kind="FORM", side="A", reentry=False, units=[drum]),
             dict(id="R", kind="NEW", side="B" if mixed else "A", reentry=True, units=packs),
             dict(id="S", kind="HOLD", side="B", reentry=False, units=[])]
    action("P", "FEEDIN", 0, 1, "PORTER MOVER")
    for i, unit in enumerate(pallets):
        k = unit["id"]
        at = action(k, "ADMIT", 1, 1, "BELT", wait=12 * i)
        at = action(k, "DWS", at, 1, "BELT DWS")
        at = action(k, "FEED", at, 1, "BELT")
        at = action(k, "CELL", at, 1, "BELT CELL")
        if i == 1:
            at = action(k, "SUPPLY", at, 4, "CELL MAG")
        at = action(k, "ISSUE", at, 1, "CELL MAG")
        at = action(k, "ASSEMBLE", at, 1, "CELL ARM")
        at = action(k, "RECYCLE", at, 1, "CELL LIFT")
        at = action(k, "FILM", at, 1, "CELL WRAP")
        at = action(k, "RELEASE", at, 1, "WRAP PAD")
        at = action(k, "CART", at, 1, "PAD AGV")
        at = action(k, "TRANSFER", at, 1, "AGV GANTRY")
        action(k, "RETURN", at, 1, "AGV")
    action("Q", "FEEDIN", 30, 1, "PORTER MOVER")
    action("Q.1", "FORM_SETUP", 31, 3, "TABLE TECH")
    action("Q.1", "FORM_PICK", 34, 4, "TABLE RIG")
    action("Q.1", "FORM_FIX", 38, 5, "TABLE TECH")
    action("Q.1", "FORM_TRANSFER", 43, 6, "TABLE SHUTTLE")
    action("R", "REJOIN", 50, 2, "PORTER MOVER")
    for i, duration in [(1, 10), (2, 1)]:
        k, bench = f"R.{i}", f"BENCH.{i} "
        at = action(k, "GAUGE", 52, duration, bench + f"GAUGE.{i} HAND.{i}")
        at = action(k, "BUILD", at, 1, bench + "PACKBOT")
        at = action(k, "BIND", at, 1, bench + {"TOTE": "LID", "LOOSE": "CARTON", "SKID": "HOIST"}[family])
        action(k, "DOLLY", at, 1, bench + "DOLLY")

    action("V", "BOOK", 100, 5)
    action("V", "INBOUND", 105, 6)
    action("V", "CHECKIN", 111, 7, "GATE PARK", wait=1)
    action("V", "BACK", 119, 8, "DOCK YARD PARK", wait=2)
    at = action("V", "PREPARE", 129, 9, "DOCK")
    if mixed:
        at = action("V", "ACCEPT", at, 120, "DOCK CARRIER INSPECTOR")
    # 纵向中心分别在 8000、6000、4000、2001 和 1000 毫米处。
    pickup = {}
    for key, tool, position, present, load in [
        ("P", "GANTRY", 2, 3, 28), ("P", "GANTRY", 2, 3, 22), ("Q", "SHUTTLE", 3, 4, 17),
        ("R", "DOLLY", 4, 5, 15), ("R", "DOLLY", 4, 5, 9),
    ]:
        at = action("V", "POSITION", at, position, "DOCK FORK")
        at = pickup[key] = action("V", "PRESENT", at, present, "DOCK FORK " + tool)
        at = action("V", "LOAD", at, load, "DOCK FORK")
    at = action("V", "SECURE", at, 10, "DOCK INSPECTOR")
    end = action("V", "EXIT", at, 11, "DOCK YARD GATE")
    units = ["P.1", "P.2", "Q.1", "R.1", "R.2"]
    trip = dict(id="V", orders=["P", "Q", "R"], units=units, mixed=mixed,
                ready=65, close=100, call=100, arrive=111, check=119, back=121, bay="DOCK.1", exit=end,
                placements=[[k, x, 50, 0] for k, x in zip(units, [7500, 5500, 3500, 1750, 749])])
    orders = [dict(id=k, reserved=t, ready=r, inOut=t+1, zoneOut=t+2 if k == "R" else None,
                   floorOut=pickup[k], trip="V", exit=end) for k, t, r in [("P", 0, 28), ("Q", 30, 49), ("R", 50, 65)]]
    orders.append(dict(id="S", ready=None, floorOut=None, trip=None, exit=None))
    return bills, dict(ops=sorted(ops, key=lambda op: op[3]), orders=orders, trips=[trip]), params


@pytest.mark.parametrize("family", ["TOTE", "LOOSE", "SKID"])
@pytest.mark.parametrize("mixed", [True, False])
def test_unit_and_trip_clocks(family, mixed):
    result = inspect_motion(*_sample(family, mixed))
    assert result == dict(ordersN=4, shippedN=3, unitsN=5, tripsN=1, mixedN=int(mixed),
                          supplyN=1, unitOpsN=37, tripOpsN=22+int(mixed), loadTravelS=66)


def test_hold_only_has_no_motion():
    bills, raw, params = _sample()
    held = dict(orders=raw["orders"][-1:], trips=[], ops=[
        ["S", "HANDOFF", 30, 30, 40, ["RETURNBAY.1", "PORTER.1", "MOVER.1"]]])
    assert inspect_motion(bills[-1:], held, params) == dict(
        ordersN=1, shippedN=0, unitsN=0, tripsN=0, mixedN=0, supplyN=0, unitOpsN=0, tripOpsN=0, loadTravelS=0)


def test_unnecessary_wait_on_return():
    bills, raw, params = _sample()
    step = next(op for op in raw["ops"] if op[1] == "RETURN")
    step[3] += 1
    step[4] += 1
    with pytest.raises(ValueError, match="无新增资源"):
        inspect_motion(bills, raw, params)


@pytest.mark.parametrize("label,column,value", [
    ("FEEDIN", 5, ["MOVER.1"]), ("REJOIN", 5, ["PORTER.1", "ISOMOVER.1"]),
    ("REJOIN", 1, "FEEDIN"), ("ADMIT", 2, 0), ("GAUGE", 2, 51), ("BUILD", 5, ["BENCH.3", "PACKBOT.1"]),
    ("BIND", 5, ["BENCH.2", "CARTON.1"]), ("DOLLY", 4, 55), ("FORM_PICK", 1, "FORM_FIX"),
    ("SUPPLY", 1, "ISSUE"), ("RETURN", 5, ["AGV.2"]), ("CHECKIN", 2, 110),
    ("BACK", 5, ["DOCK.1", "YARD.1", "PARK.2"]), ("ACCEPT", 5, ["DOCK.1", "CARRIER.1"]),
    ("ACCEPT", 4, 259), ("PRESENT", 5, ["DOCK.1", "FORK.2", "GANTRY.1"]),
    ("LOAD", 1, "FORM_LOAD"), ("EXIT", 5, ["DOCK.2", "YARD.1", "GATE.1"]),
])
def test_invalid_action(label, column, value):
    bills, raw, params = _sample()
    next(op for op in raw["ops"] if op[1] == label)[column] = value
    with pytest.raises(ValueError):
        inspect_motion(bills, raw, params)


@pytest.mark.parametrize("field", ["arrive", "check", "back", "exit", "ready", "close", "call", "bay", "mixed"])
def test_wrong_trip_summary(field):
    bills, raw, params = _sample()
    raw["trips"][0][field] = 0
    with pytest.raises(ValueError):
        inspect_motion(bills, raw, params)


@pytest.mark.parametrize("i,field,value", [
    (0, "ready", 29), (0, "inOut", True), (2, "ready", 56), (2, "zoneOut", 51), (1, "trip", None),
    (2, "floorOut", 300), (0, "exit", None), (3, "floorOut", 1),
])
def test_wrong_order_clock(i, field, value):
    bills, raw, params = _sample()
    raw["orders"][i][field] = value
    with pytest.raises(ValueError):
        inspect_motion(bills, raw, params)


@pytest.mark.parametrize("fault", ["supply", "metre", "accept", "extra", "orphan", "duplicate", "missing", "order"])
def test_missing_or_unexpected_motion(fault):
    bills, raw, params = _sample()
    trip = raw["trips"][0]
    if fault == "supply":
        params["magazineN"] = 2
    elif fault == "metre":
        trip["placements"][3][1] -= 1
    elif fault == "accept":
        bills[2]["side"] = "A"
        trip["mixed"] = False
    elif fault == "extra":
        raw["ops"].append(raw["ops"][-1])
    elif fault == "orphan":
        raw["ops"].append(["X", "DOLLY", 0, 0, 1, []])
    elif fault == "duplicate":
        trip["orders"].append("P")
    elif fault == "missing":
        raw["ops"] = [op for op in raw["ops"] if op[1] != "ACCEPT"]
    else:
        trip["units"].reverse()
    with pytest.raises(ValueError):
        inspect_motion(bills, raw, params)
