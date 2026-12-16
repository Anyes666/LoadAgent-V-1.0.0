"""Hand-priced, synthetic LY-OWN-1.0 ledgers only."""
from copy import deepcopy

import pytest

from experiments.linyi_own.verify_cash import verify_case


def _example(mode="mixed"):
    # One tonne at half a fen rounds to 1. Handover consumes 18 s, so the
    # third wait is 17,982 s, separate from the 19 s ready wait.
    rows = [dict(i=0, order="X", day=0, point="P", channel="STANDARD", arrival=0,
                 unload=1, scan=100, limit=172900, late=False, ready=3581, call=3600,
                 handover=3618, cutoff=14400, exit=21600, work=18, loadStart=14815,
                 loadEnd=14833, trip=-1, bus=0, pool=0, book=[1_000_000_000, 1_000_000, 1],
                 qty=1, cube=1_000_000_000, grams=1_000_000, prepared=False, net=4000,
                 gross=4500, paidS=100, packing=0, transfer=2000, preWait=1,
                 readyWait=2, postWait=999, price=1, penalty=None)]
    buses = [dict(bus=0, pool=0, poolKey="P/STANDARD/N", ids=[0], cut=14400, departure=21600,
                  load=[1_000_000, 1_000_000_000, 1, 18, 0], net=4000, gross=4500, qty=1,
                  purchase=1, extra=12126, labor=126, vehicleWait=12000, inc=-12125,
                  topup=12125, fullFee=700000, minBase=312125, minOther=1012125,
                  requiredPrior=300000)]
    supply = dict(tickets=1, used=1, purchase=1, topup=12125, extra=12126,
                  requiredPrior=300000, net=4000, needsPrior=1)
    trips = []
    local = dict(qty=1, grams=1_000_000, cube=1_000_000_000, net=4000, gross=4500, paidS=100,
                 transfer=2000, packing=0, preWait=1, readyWait=2, postWait=999, price=1)
    base = dict(baseNet=0, baseGross=0, baseTickets=0, dockLabor=0, fee=0, residual=0,
                baseWait=0, vehicleWait=0, unloadLabor=0, stopWait=0)
    batch_hash = "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
    shifts, salary, last, labor, profit = 3, 2505600, 86400, 100, -2516728
    if mode != "external":
        batch_hash = "ff1aa67dd414d8f5c036dbe914392be01d4150ebbae65719f88617bbd130e759"
        base.update(baseNet=1200000, baseGross=1300000, baseTickets=2, dockLabor=830,
                    fee=823048, residual=50000, baseWait=252, vehicleWait=75,
                    unloadLabor=830, stopWait=692)
        shifts, salary, last, labor, profit = 4, 3340800, 103060, 930, -3026825
        trips.append(dict(ref="lot", ids=[], day=0, stop="P", call=100800, arrival=102600,
                          gate=102600, dock=102645, exit=103060, load=0, originalFee=810000,
                          originalMargin=340000, localDirect=0, A=376952, B=326952, extra=2679,
                          ownB=324273, grossUpper=476952, passes=True, onTime=True, **base))
    if mode == "mixed":
        rows.append(dict(i=1, order="Y", day=0, point="P", arrival=0, unload=0, scan=100,
                         limit=172900, late=False, ready=100800, call=100800, handover=None,
                         cutoff=None, exit=103110, work=0, loadStart=103060, loadEnd=103110,
                         trip=0, bus=None, pool=None, qty=2, cube=5000, grams=500,
                         prepared=True, net=5000, gross=6500, paidS=120, packing=80, transfer=0,
                         preWait=0, readyWait=0, postWait=129, price=0, penalty=None))
        local.update(qty=3, grams=1_000_500, cube=1_000_005_000, net=9000, gross=11000,
                     paidS=220, packing=80, postWait=1128)
        base.update(dockLabor=930, baseWait=258, unloadLabor=930, stopWait=775)
        trips[0].update(ids=[1], load=50, exit=103110, localDirect=329, A=381952, B=331952,
                        extra=3297, ownB=328655, grossUpper=483452, **base)
        last, labor, profit = 103110, 1150, -3022223
    costs = {k: local[k] for k in ("transfer", "packing", "preWait", "readyWait", "postWait", "price")}
    costs.update({k: base[k] for k in ("fee", "residual", "baseWait", "vehicleWait", "unloadLabor", "stopWait")})
    costs.update(topup=12125, salary=salary)
    revenue = local["net"] + base["baseNet"]
    finance = dict(local=local, base=base, shifts=shifts, lastLocal=last, directLabor=labor,
                   costs=costs, revenue=revenue, cost=revenue-profit, profit=profit,
                   grossUpper=local["gross"]+base["baseGross"]-revenue+profit,
                   directOnly=profit+salary-labor, priorRequired=300000, ifZeroPrior=profit-300000,
                   actualProfit=None, penalty=None)
    own = len(rows) - 1
    summary = dict(n=len(rows), own=own, external=1, prepared=own, back=0, trips=len(trips),
                   mixed=own, baseTickets=base["baseTickets"], allService=len(rows)+base["baseTickets"],
                   baseBatchHash=batch_hash, passes=len(trips), minB=trips[0]["ownB"] if trips else None,
                   dispatchRate=1.0 if trips else None, finance=finance, supply=supply,
                   evidence="SIMULATION_ONLY")
    return summary, rows, buses, trips, [1, 2], 1


@pytest.mark.parametrize("mode", ["external", "base", "mixed"])
def test_hand_priced_ledgers(mode):
    args = _example(mode)
    before = deepcopy(args)
    result = verify_case(*args)
    assert result["ok"] and result["cashResidual"] == 0
    assert result["profit"] == before[0]["finance"]["profit"]
    assert result["minB"] == before[0]["minB"]
    assert args == before


def test_two_carriers_cannot_offset_shortfall_against_surplus():
    summary, rows, buses, trips, _, days = _example("external")
    rows[0]["price"] = 10000
    buses[0].update(purchase=10000, inc=-2126, topup=2126, minBase=302126, minOther=1002126)
    # Next window. Volume sets the second price at two billable tonnes.
    second = rows[0].copy()
    for key in ("arrival", "unload", "scan", "limit", "ready", "call", "handover",
                "cutoff", "exit", "loadStart", "loadEnd"):
        second[key] += 14400
    second.update(i=1, order="Z", bus=1, cube=6_400_000_000, book=[6_400_000_000, 1_000_000, 1],
                  price=20000)
    rows.append(second)
    buses.append(dict(buses[0], bus=1, ids=[1], cut=28800, departure=36000, purchase=20000,
                      load=[1_000_000, 6_400_000_000, 1, 18, 0], inc=7874, topup=0,
                      minBase=292126, minOther=992126, requiredPrior=292126))
    summary.update(n=2, external=2, allService=2)
    summary["supply"].update(tickets=2, used=2, purchase=30000, topup=2126, extra=24252,
                             requiredPrior=592126, net=8000, needsPrior=2)
    f = summary["finance"]
    f["local"].update(qty=2, grams=2_000_000, cube=7_400_000_000, net=8000, gross=9000, paidS=200)
    for part in (f["local"], f["costs"]):
        part.update(price=30000, transfer=4000, preWait=2, readyWait=4, postWait=1998)
    f["costs"].update(topup=2126)
    f.update(directLabor=200, revenue=8000, cost=2543730, profit=-2535730, grossUpper=-2534730,
             directOnly=-30330, priorRequired=592126, ifZeroPrior=-3127856)
    result = verify_case(summary, rows, buses, trips, [10000, 1], days)
    assert result["topup"] == 2126 and result["cashResidual"] == 0


@pytest.mark.parametrize("section,field", [
    (1, "preWait"), (1, "readyWait"), (1, "postWait"), (1, "price"), (1, "transfer"),
    (2, "purchase"), (2, "topup"), (2, "requiredPrior"), (2, "net"), (2, "labor"),
    (3, "A"), (3, "B"), (3, "ownB"), (3, "originalMargin"), (3, "localDirect"),
    (3, "dockLabor"), (3, "unloadLabor"), (3, "baseWait"), (3, "stopWait"),
])
def test_reject_single_fen_drift(section, field):
    args = _example()
    args[section][0][field] += 1
    with pytest.raises(ValueError):
        verify_case(*args)


@pytest.mark.parametrize("mutation", [
    lambda a: a[1][1].update(order="X"),
    lambda a: a[1][1].update(trip=1),
    lambda a: a[1][0].update(bus=False),
    lambda a: a[2][0]["ids"].append(0),
    lambda a: a[3][0]["ids"].append(0),
    lambda a: a[3].append(deepcopy(a[3][0])),
    lambda a: a[0]["finance"]["costs"].update(dockLabor=930),
    lambda a: a[0]["finance"].update(revenue=1214000, profit=-3017223),
    lambda a: a[0]["finance"].update(actualProfit=0),
    lambda a: a[0]["finance"].update(cost=4232153, profit=-3023153),
    lambda a: a[0]["finance"].update(profit=-3022223.0),
    lambda a: a[4].__setitem__(1, 0),
])
def test_reject_wrong_ownership_double_charging_and_invalid_units(mutation):
    args = _example()
    mutation(args)
    with pytest.raises(ValueError):
        verify_case(*args)
