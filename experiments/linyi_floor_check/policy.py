"""Add only a minimum-footprint filter to the archived shortlisting and forecast rule."""
from collections import Counter
from time import perf_counter_ns

from experiments.linyi_joint_check.policy import Rule, Ticket, choices, ids
from experiments.linyi_public_fifo.inputs import DAY, require


def minimum_area(group, kinds, truck):
    """No packing, layout hints, orientations or inspection of future orders."""
    counts = Counter()
    for job in group:
        counts.update(job.demand)
    result = 0
    for k, quantity in counts.items():
        kind = kinds[k]
        base = kind.length * kind.width
        pairable = (2 * kind.height <= truck.height and
                    kind.mass100 * 100000 <= base * kind.bearing7)
        result += base * ((quantity + 1) // 2 if pairable else quantity)
    return result


class FloorRule(Rule):
    """Inherit the exact previous decide(), including waiting, final packer and tail rollback."""
    def __init__(self, mode, truck, kinds, clock):
        require(mode in ("F0", "F1"), "area arm")
        super().__init__("V" + mode[1], truck, kinds, clock)

    def shortlist(self, rows, start, keep=(), new=()):
        refused = Counter()
        for group in choices(rows):
            if keep:
                keys = set(ids(group))
                if len(group) <= len(keep) or not keys.issuperset(keep) or keys.isdisjoint(new):
                    continue
            finish = start+self.c["work"]+self.c["each"]*sum(q.boxes for q in group)
            if finish > group[0].scan+self.c["due"]:
                refused["DEADLINE"] += 1
            elif sum(q.mass100 for q in group) > self.truck.payload100:
                refused["MASS"] += 1
            elif sum(q.volume for q in group) > self.truck.length*self.truck.width*self.truck.height:
                refused["VOLUME"] += 1
            elif minimum_area(group, self.kinds, self.truck) > self.truck.length*self.truck.width:
                refused["FLOOR"] += 1
            else:
                return group, dict(refused)
        return [], dict(refused)


def simulate(mode, case, scans, days, clock):
    require(len(scans) == len(case.customers) and scans == sorted(scans), "clock")
    rule = FloorRule(mode, case.vehicle, case.kinds, clock)
    queue, history = [], []
    seen = dock_free = 0
    remaining = case.count
    for now in range(0, days*DAY+clock["due"], clock["step"]):
        while seen < len(scans) and scans[seen] <= now:
            i = seen+1
            queue.append(Ticket(i, scans[seen], case.customers[i], *case.ledger[i]))
            seen += 1
        start = perf_counter_ns()
        event = rule.decide(queue, now, remaining, dock_free)
        event["ns"] = perf_counter_ns()-start
        if event["sent"]:
            remaining -= 1
            dock_free = event["exit"]
            used = set(event["sent"])
            queue = [t for t in queue if t.number not in used]
        history.append(event)
    require(seen == len(scans), "short observation")
    return history
