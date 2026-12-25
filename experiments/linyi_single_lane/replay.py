"""Deterministic FIFO witnesses and one-wave deferrals. No policy search."""
from collections import Counter
from functools import lru_cache

from .source import DAY, check
from .geometry import footprint, area, attempt, individual, verify_layout


def money(seconds, rate):
    return (seconds*rate+3599)//3600


def duration(cargo, s):
    return s["dock"] + s["unit"]*sum(q["pieces"] for q in cargo)


def charges(cargo, vehicle, call, arrival, dock, delay, s):
    p = s["price"]
    t = duration(cargo, s)
    return dict(transport=vehicle["cost_fen"],
                freight_wait=sum(money(call-q["scan"]-delay,p["freight_wait_fen_per_ticket_hour"]) for q in cargo),
                vehicle_wait=money(dock-arrival,p["vehicle_wait_fen_per_truck_hour"]),
                work=money(t*p["loading_workers"]+p["vehicle_check_person_s"],p["labor_fen_per_person_hour"]))


def choice(options):
    # (whole FIFO prefix count, model, vehicle serial)
    return min(options, key=lambda x: (-x[0],x[1],x[2]))


def scalar_prefix(queue, v, field, include_floor=False):
    g = cube = floor = 0
    for n, q in enumerate(queue):
        g += q["grams"]
        cube += q[field]
        floor += footprint(q)
        if g > v["payload_g"] or cube > v["limit_mm3"] or (include_floor and floor > area(v)):
            return n
    return len(queue)


def shadow(queue, available, pick, call, dock_free, settings, delay):
    """All decisions read exactly the same queue and vehicle availability."""
    fleet = settings["fleet"][-2:]
    n,k,_ = pick
    raw, outer = [choice([(scalar_prefix(queue,fleet[m],f),m,serial) for m,serial in available])
                  for f in ("declared","outer")]
    basic = choice([(scalar_prefix(queue,fleet[m],"outer",True),m,j) for m,j in available])
    cell = any(individual(q, fleet[basic[1]], settings) for q in queue[:basic[0]])
    candidates = [fleet[m] for m,_ in available]
    v = fleet[raw[1]]
    target = queue[:raw[0]]
    exceeds = sum(footprint(q) for q in target) > area(v)
    grid = any(individual(q,v,settings) for q in target)
    demand = sum(footprint(q) for q in queue)
    largest = max(candidates,key=area)
    all_excluded = demand > area(largest) or any(individual(q,largest,settings) for q in queue)
    next_arr = call+settings["cadence"]+min(x["response_s"] for x in candidates)
    earliest = max(next_arr+settings["gate"],dock_free)+duration(queue[:1],settings)
    urgent = earliest > queue[0]["scan"]+settings["deadline"]
    ton_go = urgent or raw[0] < len(queue)
    lay_go = urgent or n < len(queue)
    floor_go = urgent or basic[0] < len(queue)
    return dict(call=call, oldest=call-queue[0]["scan"], queued=len(queue), loaded=n, model=k,
                floor_n=basic[0], floor_model=basic[1], floor_changed=pick[:2] != basic[:2],
                floor_excluded=cell, floor_time=floor_go != lay_go, floor_time_proved=floor_go != lay_go and all_excluded,
                ready_offset=delay, raw_n=raw[0], raw_model=raw[1], outer_n=outer[0], outer_model=outer[1],
                changed=pick[:2] != raw[:2], count_changed=n != raw[0], model_changed=k != raw[1],
                changed_outer=pick[:2] != outer[:2], raw_excluded=bool(exceeds or grid),
                floor_on_raw=exceeds, grid_on_raw=grid, raw_go=ton_go, layout_go=lay_go,
                time_changed=ton_go != lay_go, time_proved=ton_go != lay_go and all_excluded,
                total_area=demand, max_area=area(largest), urgent=urgent)


class Replay:
    def __init__(self, rows, settings):
        self.s = settings
        self.by_id = {q["i"]:q for q in rows}
        self.fleet = settings["fleet"][-2:]
        self.why = {}
        self.test = lru_cache(maxsize=9000)(self._test)
        for q in rows:
            key = q["i"]
            errors = individual(q,self.fleet[-1],self.s)
            if errors:
                self.why[key] = errors
            elif not any(self.test((key,),m)[0] for m in range(2)):
                self.why[key] = ["shelf_or_projection_unknown"]

    def _test(self, keys, m):
        cargo = [self.by_id[i] for i in keys]
        return attempt(cargo,self.fleet[m],self.s)

    def prefix(self, queue, m):
        keys = []
        n = 0
        for q in queue:
            keys.append(q["i"])
            plan, status = self.test(tuple(keys),m)
            if status == "shelf":
                break   # appending cannot repair the existing fixed shelf
            if plan:
                n = len(keys)
        return n

    def run(self, rows, delay, skip=None, observe=False):
        s = self.s
        fleet = self.fleet
        pending = [q for q in rows if q["i"] not in self.why]
        unresolved = [q["i"] for q in rows if q["i"] in self.why]
        if pending:
            check(pending == sorted(pending,key=lambda r:(r["scan"],r["i"])), "FIFO input")
        free = {(m,j):0 for m,v in enumerate(fleet) for j in range(v["quantity"])}
        dock_free = cursor = 0
        cadence = s["cadence"]
        now = rows[0]["scan"]//cadence*cadence
        trips, states = [], []
        while cursor < len(pending):
            check(now <= rows[-1]["scan"]+(len(rows)+2)*4*DAY, "stalled replay")
            first = pending[cursor]
            available = [k for k,t in free.items() if now >= t]
            if now == skip or now < first["scan"]+delay or not available:
                now += cadence
                continue
            end = cursor
            while end < len(pending) and pending[end]["scan"]+delay <= now:
                end += 1
            waiting = pending[cursor:end]
            counts = {m:self.prefix(waiting,m) for m in sorted({x[0] for x in available})}
            best = choice([(counts[m],m,j) for m,j in available])
            n,m,j = best
            if not n:
                now += cadence
                continue
            if observe:
                states.append(shadow(waiting,available,best,now,dock_free,s,delay))
            v = fleet[m]
            selected = waiting[:n]
            ids = [r["i"] for r in selected]
            arr = now + v["response_s"]
            start = max(arr+s["gate"], dock_free)
            leave = start+duration(selected,s)
            free[m,j] = leave+v["turn_s"]
            dock_free = leave
            trip = dict(call=now, arrival=arr, dock=start, exit=leave, free=free[m,j],
                        vehicle=[m,j], ids=ids, cost=charges(selected,v,now,arr,start,delay,s))
            if observe:
                trip["positions"] = self.test(tuple(ids),m)[0]
            trips.append(trip)
            cursor += n
            now += cadence
        return dict(delay=delay, skip=skip, unresolved=unresolved, trips=trips, states=states)

    def audit(self, rows, record, seen):
        # Does not call the decision rule. Recompute feasibility and cents from movements.
        s = self.s
        delay = record["delay"]
        p = s["price"]
        free, ids, ages = {}, [], []
        end, prev = 0,-1
        totals = Counter()
        mix = Counter()
        ceiling_hits = 0
        for trip in record["trips"]:
            m,j = trip["vehicle"]
            v = self.fleet[m]
            call,arr,start,leave = [trip[k] for k in ("call","arrival","dock","exit")]
            check(0 <= j < v["quantity"] and m in (0,1) and call >= free.get((m,j),0), "vehicle conflict")
            check(prev < call and call%s["cadence"] == 0 and call != record["skip"], "call wave")
            cargo = [self.by_id[i] for i in trip["ids"]]
            check(cargo and all(q["scan"]+delay <= call for q in cargo), "unavailable cargo")
            work = s["unit"]*sum(q["pieces"] for q in cargo)+s["dock"]
            check(arr == call+v["response_s"] and start==max(end,arr+s["gate"]) and leave==start+work,
                  "service interval")
            check(trip["free"] == leave+v["turn_s"], "return time")
            key = (tuple(trip["ids"]),m)
            pos = trip["positions"] if "positions" in trip else self.test(*key)[0]
            if key not in seen:
                verify_layout(cargo,v,pos,s)
                seen[key] = pos
            check(seen[key] == pos, "layout identity")
            prev, end, free[m,j] = call, leave, trip["free"]
            ids.extend(trip["ids"])
            ages.extend(leave-q["scan"] for q in cargo)
            mix[str(v["mm"][0])] += 1
            # Reconciliation below uses the inherited 2/60/36 yuan hourly rates.
            expected = dict(transport=v["cost_fen"], freight_wait=sum(-(-(call-q["scan"]-delay)//18) for q in cargo),
                            vehicle_wait=-(-((start-arr)*5)//3),work=work+90)
            check(expected == trip["cost"], "billing mismatch")
            totals.update(expected)
            ceiling_hits += sum(q["freight"] for q in cargo)-v["cost_fen"] >= p["gross_target_fen"]
        check(ids == [q["i"] for q in rows if q["i"] not in self.why], "out of order")
        check(Counter(ids+record["unresolved"]) == Counter(q["i"] for q in rows), "order conservation")
        late = sum(a>s["deadline"] for a in ages)
        return dict(n=len(rows), exits=len(ids), open=len(record["unresolved"]), late=late,
                    on_time=len(ids)-late, max_age=max(ages,default=None), charges=dict(totals),
                    trips=len(record["trips"]), mix=dict(mix), cost=sum(totals.values()),
                    gross_proxy_hits=ceiling_hits, covered=len(rows)==len(ids) and late==0,
                    last_exit=end if ids else None)
