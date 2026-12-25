"""Bound avoidable simulated cash at explicit service levels from frozen ledgers."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from functools import reduce
import hashlib
from io import StringIO
from itertools import accumulate
import json
from math import gcd, lcm
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "artifacts"
FACTORIAL = ARCHIVE / "cost-loading-experiment/RUN_20261121_001452_four-dock"
BOUNDARY = ARCHIVE / "research-initiative/RUN_20261201_224127_first-round-audit/raw/boundary"
DAY = 86400


class Evidence:
    def __init__(self):
        self.sources = {}

    def bytes(self, path):
        data = path.read_bytes()
        self.sources[path.relative_to(ROOT).as_posix()] = hashlib.sha256(data).hexdigest()
        return data

    def json(self, path):
        return json.loads(self.bytes(path).decode("utf-8-sig"), parse_float=Decimal)

    def csv(self, path):
        return list(csv.DictReader(StringIO(self.bytes(path).decode("utf-8-sig"))))


def integer(x):
    value = int(x)
    if value != x:
        raise ValueError(f"Cannot quantize exactly: {x}")
    return value


def ledger(src, run):
    world = run / "world"
    config = src.json(world / "config.json")
    check = src.json(run / "check.json")
    assert check["status"] in {"PASS", "OPTIMAL"}
    orders, trips, costs = [src.csv(world / (key + ".csv")) for key in ("orders", "trips", "costs")]
    for name, digest in check.get("world_files_sha256", {}).items():
        p = (world / name).relative_to(ROOT).as_posix()
        if p in src.sources:
            assert src.sources[p] == digest
    by_id = {o["id"]: o for o in orders}
    trip_lane = {t["trip_id"]: t["route"] for t in trips}
    expected_route = {o["id"]:o["route"] for o in src.json(run/"orders.json")}
    assert len(by_id) == len(orders) and len(trip_lane) == len(trips)
    assert set(expected_route) == set(by_id)
    assert all(o["depart"] and int(o["depart"]) >= int(o["ready"]) and
               trip_lane[o["trip_id"]] == expected_route[o["id"]] == o.get("route", expected_route[o["id"]])
               for o in orders)
    assert all(row["trip_id"] in trip_lane for row in costs)
    components = defaultdict(Counter)
    for row in costs:
        assert row["component"] in {"TRANSPORT", "VEHICLE_WAIT"} and int(row["amount_cents"]) >= 0
        components[trip_lane[row["trip_id"]]][row["component"]] += int(row["amount_cents"])
    for lane, total in components.items():
        predicted = sum(config["tariff"]["quotes_cents"][lane][t["vehicle_type"]] for t in trips
                        if t["route"] == lane)
        assert predicted == total["TRANSPORT"]
    if "transport_cents" in check:
        assert sum(c["TRANSPORT"] for c in components.values()) == check["transport_cents"]
        assert sum(c["VEHICLE_WAIT"] for c in components.values()) == check["wait_cents"]
    return config, check, by_id, Counter(trip_lane.values()), components


def service(rows, base, other):
    ids = [o["id"] for o in rows]
    ready = [int(base[i]["ready"]) for i in ids]
    assert all(int(other[i]["ready"]) == r for i, r in zip(ids, ready))
    a, b = [[int(arm[i]["depart"]) - r for i, r in zip(ids, ready)] for arm in (base, other)]
    return {
        "tickets": len(ids), "base_within_24h": sum(s <= DAY for s in a),
        "other_within_24h": sum(s <= DAY for s in b),
        "base_within_48h": sum(s <= 2*DAY for s in a), "other_within_48h": sum(s <= 2*DAY for s in b),
        "base_max_s": max(a), "other_max_s": max(b), "later": sum(y > x for x, y in zip(a, b)),
        "equal": sum(y == x for x, y in zip(a, b)), "earlier": sum(y < x for x, y in zip(a, b)),
        "maximum_individual_delay_s": max(max(y-x for x, y in zip(a, b)), 0),
    }


def metrics(rows, base, other, lane):
    _, _, a, trips_a, costs_a = base
    _, _, b, trips_b, costs_b = other
    summary = service(rows, a, b)
    for prefix, trips, costs in (("base", trips_a, costs_a), ("other", trips_b, costs_b)):
        summary.update({prefix+"_trips": trips[lane], prefix+"_fare_cents": costs[lane]["TRANSPORT"],
                        prefix+"_wait_cents": costs[lane]["VEHICLE_WAIT"],
                        prefix+"_cash_cents": sum(costs[lane].values())})
    summary["saving_cents"] = summary["base_cash_cents"] - summary["other_cash_cents"]
    return summary


def cargo(row):
    # Use the actual archived rectangular envelopes in m, never the source ticket's billing volume.
    hu = row["hus"]
    return (len(hu), integer(sum(h["kg"] for h in hu)*1000),
            integer(sum(h["l"]*h["w"]*h["h"] for h in hu)*10**9))


def vehicle_resources(conf):
    return {k: (conf["trip_hu_search_limit"], integer(v["max_kg"]*1000),
                v["length_cm"]*v["width_cm"]*v["height_cm"]*1000)
            for k, v in conf["truck_specs"].items()}


class FleetFloor:
    """Each projection supplies a necessary procurement budget, exact in that single projection."""
    def __init__(self, capacity, tariff, incumbent):
        self.step = reduce(gcd, tariff.values())
        largest = [max(v[j] for v in capacity.values()) for j in range(3)]
        scale = lcm(*largest)
        self.axes = []
        for mask in range(1, 8):
            weights = tuple(scale//size if mask & (1<<j) else 0 for j, size in enumerate(largest))
            factor = reduce(gcd, weights)
            weights = tuple(w//factor for w in weights)
            choices = [(fee//self.step, sum(a*b for a, b in zip(weights, capacity[k])))
                       for k, fee in tariff.items()]
            reach = [0]
            for money in range(1, incumbent//self.step + 1):
                reach.append(max([reach[-1]] + [reach[money-price] + value for price, value in choices
                                                if price <= money]))
            self.axes.append((weights, reach))

    def bound(self, demand):
        required = []
        for weights, reach in self.axes:
            value = sum(a*b for a,b in zip(demand, weights))
            i = bisect_left(reach, value)
            if i == len(reach):
                raise ValueError("Archived feasible fare does not cover projected demand")
            required.append(i*self.step)
        return max(required)


def mandatory_window_bound(orders, fleet, horizon, deadline):
    # Half-open windows. A ticket contributes only if its entire feasible departure interval lies inside.
    endpoints = [*range(0, horizon+1, DAY), horizon+1]
    entries = [(int(o["ready"]), min(horizon, deadline(o)), cargo(o)) for o in orders]
    assert all(0 <= release <= due <= horizon for release, due, _ in entries)
    best, paths = [0], [[]]
    for j, end in enumerate(endpoints[1:], 1):
        eligible = [(ready, demand) for ready, due, demand in entries if due < end]
        cells = [[0, 0, 0, 0] for _ in range(j)]
        for ready, demand in eligible:
            cell = cells[ready//DAY]
            cell[0] += 1
            for dim, val in enumerate(demand, 1):
                cell[dim] += val
        suffix = list(accumulate(reversed(cells), lambda a,b: [x+y for x,y in zip(a,b)]))[::-1]
        options = []
        for i, (count, *demand) in enumerate(suffix):
            cost = fleet.bound(demand)
            options.append((best[i]+cost, i, count, cost, demand))
        total, i, count, cost, demand = max(options, key=lambda x:x[0])
        best.append(total)
        paths.append(paths[i]+[dict(start_s=endpoints[i], end_exclusive_s=end, forced_tickets=count,
                                    hu=demand[0], grams=demand[1], cubic_mm=demand[2], bound_cents=cost)])
    return dict(fare_floor_cents=best[-1], certified_disjoint_windows=paths[-1])


def historic(src):
    initial = src.json(FACTORIAL / "inputs/21d.json")
    base, other = [ledger(src, FACTORIAL / "factorial/1" / k) for k in ("control", "C")]
    assert base[1]["input_sha256"] == other[1]["input_sha256"] == src.sources[
        (FACTORIAL/"inputs/21d.json").relative_to(ROOT).as_posix()]
    assert set(base[2]) == set(other[2]) == {o["id"] for o in initial} and len(base[2]) == len(initial)
    # Compare source, resources, tariff, information and ordinary rules before evaluating C.
    for k in ("tariff","truck_specs","docks","dock_by_route","staging_hu","forklifts_day_night",
              "crew_day_night","public_forecast","public_window","horizon_seconds","free_seconds",
              "wait_cents_per_hour","economic_gate","trip_hu_search_limit","response_seconds","resource_profile"):
        assert base[0][k] == other[0][k]
    result, by_lane = {}, defaultdict(list)
    for o in initial:
        assert all(o["route"] == a[2][o["id"]]["route"] and o["ready"] == int(a[2][o["id"]]["ready"])
                   for a in (base, other))
        by_lane[o["route"]].append(o)
    for name, rows in sorted(by_lane.items()):
        m = metrics(rows, base, other, name)
        fleet = FleetFloor(vehicle_resources(base[0]), base[0]["tariff"]["quotes_cents"][name],
                           m["base_fare_cents"])
        horizon = base[0]["horizon_seconds"]
        obligations = dict(depart_48h=lambda o:o["ready"]+2*DAY, depart_24h=lambda o:o["ready"]+DAY,
                           no_later_than_base=lambda o:int(base[2][o["id"]]["depart"]))
        m["relaxations"] = {}
        for contract, due in obligations.items():
            answer = mandatory_window_bound(rows, fleet, horizon, due)
            ceiling = m["base_cash_cents"] - answer["fare_floor_cents"]
            assert ceiling >= 0
            answer["avoidable_cash_ceiling_cents"] = ceiling
            passes = all(int(other[2][o["id"]]["depart"]) <= min(horizon,due(o)) for o in rows)
            answer["C_meets_lane_obligations"] = passes
            assert not passes or answer["fare_floor_cents"] <= m["other_fare_cents"]
            m["relaxations"][contract] = answer
        result[name] = m
    return result


def course(src):
    parent = ARCHIVE/"course-linyi"
    a, b = [next((parent/k/"evidence").glob("RUN-EXP-*")) for k in (
        "RUN_20261201_104151_release","RUN_20261201_110247_offline_optimum")]
    rows = src.json(a/"orders.json")
    assert sorted(rows,key=lambda o:o["id"]) == sorted(src.json(b/"orders.json"),key=lambda o:o["id"])
    left, right = ledger(src,a), ledger(src,b)
    assert set(left[2]) == set(right[2]) == {o["id"] for o in rows}
    assert left[0]["tariff"]["quotes_cents"] == right[0]["tariff"]["quotes_cents"]
    result = {}
    for lane, proof in sorted(right[1]["lane_proofs"].items()):
        m = metrics([o for o in rows if o["route"] == lane], left, right, lane)
        assert proof["lower_bound_cents"] == m["other_fare_cents"] == m["other_cash_cents"]
        m["certified_floor_cents"] = proof["lower_bound_cents"]
        result[lane] = m
    return result


def boundary(src):
    result = {}
    for key in ("single52","single53","split53"):
        state = src.json(BOUNDARY/key/"state.json")
        replay = src.json(BOUNDARY/key/"replay.json")
        count = state["summary"]
        tariff = state["market_tariff"]["quotes_cents"]
        floor = sum(min(tariff[k].values()) for k in ("兰州","哈尔滨"))
        lanes = sorted(v["lane"] for v in replay["vehicles"] if v.get("departure"))
        all_served = count["orders"] == count["shipped"] and count["pending"] == 0
        if all_served:
            assert lanes == ["兰州","哈尔滨"] and count["cost_cents"] == floor
        result[key] = dict(tickets=count["orders"],shipped=count["shipped"],departed_lanes=lanes,
                           baseline_cash_cents=count["cost_cents"],same_obligations_floor_cents=floor,
                           saving_ceiling_cents=count["cost_cents"]-floor if all_served else None,
                           minimum_extra_spend_if_fully_served_cents=None if all_served else floor-count["cost_cents"])
    return result


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("--out",type=Path,required=True)
    out = arg.parse_args().out
    src = Evidence()
    result = dict(boundary=boundary(src),course=course(src),four_lane=historic(src))
    out.mkdir(parents=True,exist_ok=False)
    for name, data in (("results.json",result),("sources.json",src.sources)):
        (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:[(n,v["saving_cents"]) for n,v in result[k].items()]
                      for k in ("course","four_lane")},ensure_ascii=False))


if __name__ == "__main__":
    main()
