"""Finite one-way offers and a single-stop, non-stacking warehouse rehearsal."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import product

from .inputs import check

EPOCH = datetime(1970, 1, 1)


def seconds(local):
    t = datetime.fromisoformat(local)
    check(t.tzinfo is None and not t.microsecond, "local whole seconds required")
    return int((t - EPOCH).total_seconds())


def specs(reference, door):
    result = {}
    for label, record in reference.items():
        box = tuple(record[x+"_cm"] * 10 for x in ("length", "width", "height"))
        check(0 < door[0] <= box[1] and 0 < door[1] <= box[2], "door")
        result[label] = {"mm": box, "door_mm": tuple(door), "payload_g": record["max_kg"] * 1000,
                         "limit_mm3": int(Decimal(str(record["max_m3"])) * 10**9)}
    return result


def screen(cargo, vehicle):
    # Capacity filters only. A pass does not imply a feasible layout.
    box = vehicle["mm"]
    door = vehicle["door_mm"]
    reasons = []
    if sum(c["weight_g"] for c in cargo) > vehicle["payload_g"]:
        reasons.append("PAYLOAD")
    if sum(c["outer_mm3"] for c in cargo) > vehicle["limit_mm3"]:
        reasons.append("VOLUME")
    if any(any(a > b for a, b in zip(c["mm"], box)) for c in cargo):
        reasons.append("ENVELOPE")
    if any(c["mm"][1] > door[0] or c["mm"][2] > door[1] for c in cargo):
        reasons.append("DOOR")
    if sum(c["pieces"]*c["mm"][0]*c["mm"][1] for c in cargo) > box[0]*box[1]:
        reasons.append("FLOOR_NO_STACK")
    return reasons


def floor_plan(cargo, vehicle):
    """One deterministic shelf attempt. Door at x=0. Record pieces in loading order."""
    if screen(cargo, vehicle):
        return None
    length, _, _ = vehicle["mm"]
    x, y, depth = length, 0, 0
    plan = []
    for c in sorted(cargo, key=lambda item: (-item["mm"][0], item["id"])):
        l, w, _ = c["mm"]
        for index in range(c["pieces"]):
            if y+w > vehicle["door_mm"][0]:
                x, y, depth = x-depth, 0, 0
            if x < l:
                return None
            plan.append([c["id"], index, x-l, y, 0])
            y += w
            depth = max(l, depth)
    return plan


@dataclass(frozen=True)
class Offer:
    key: str
    model: str
    lanes: tuple
    available: int
    expires: int
    source: str = "contract"
    response: int = 0
    lead: int = 0
    rejected: bool = False
    quote_fen: int | None = None

    def request(self, now, lane):
        check(self.source in ("contract", "spot") and min(self.response, self.lead) >= 0, "offer")
        if lane not in self.lanes:
            return "LANE_INELIGIBLE", None
        if now < self.available or now >= self.expires:
            return "OUTSIDE_WINDOW", None
        confirm = now + self.response
        if confirm >= self.expires:
            return "EXPIRED", None
        if self.rejected:
            return "REJECTED", None
        return "OK", (confirm, confirm+self.lead)


def daily_offers(start, lanes, cfg):
    check(cfg["release"] == "one_way", "unsupported reuse policy")
    result = []
    for kind in ("contract", "spot"):
        for i, label in enumerate(cfg[kind+"_types"]):
            spot = kind == "spot"
            result.append(Offer(f"{start}-{kind}-{i}", label, tuple(lanes), start,
                                start+cfg["valid_s"], kind, cfg["response_s"] if spot else 0,
                                cfg["lead_s"] if spot else 0, quote_fen=cfg["quote_fen"]))
    return result


def in_shift(earliest, duration, shift):
    lo, hi = shift
    check(0 <= lo < hi <= 86400 and duration > 0, "shift")
    if lo == 0 and hi == 86400:
        return earliest
    if duration > hi-lo:
        return None
    day = earliest // 86400 * 86400
    start = max(day+lo, earliest)
    return start if start+duration <= day+hi else day+86400+lo


class Warehouse:
    """FCFS reservations. Staging and yard may queue outside. All intervals are half-open."""
    def __init__(self, cfg, vehicles, eligibility=None):
        self.cfg, self.vehicles, self.eligibility = cfg, vehicles, eligibility
        self.used, self.done = set(), set()
        self.last = -1
        self.free = {}
        for key in ("docks", "crews", "forklifts", "yard", "staging_units"):
            check(isinstance(cfg[key], int) and cfg[key] > 0, key)
            self.free[key] = [0] * cfg[key]
        check(min(cfg[k] for k in ("prepare_s","per_unit_s","seal_s","lift_g")) > 0, "service times")

    def reserve(self, now, cargo, offer):
        check(cargo and len({c["id"] for c in cargo}) == len(cargo), "empty or duplicate")
        check(now >= self.last, "time reversal")
        self.last = now
        lane = cargo[0]["lane"]
        if any((c["lane"], c["stop"]) != (lane, cargo[0]["stop"]) for c in cargo):
            return {"status": "MIXED_DESTINATION"}
        if any(c["id"] in self.done for c in cargo):
            return {"status": "ORDER_RESERVED"}
        if any(seconds(c["scan_proxy"]) > now for c in cargo):
            return {"status": "NOT_READY"}
        if offer.key in self.used:
            return {"status": "OFFER_USED"}
        status, times = offer.request(now, lane)
        if not times:
            return {"status": status}
        confirm, eta = times
        cfg, free = self.cfg, self.free
        truck = self.vehicles[offer.model]
        if any(c["review_rounding"] for c in cargo):
            return {"status": "ROUNDING_REVIEW"}
        if any(g["grams"] > cfg["lift_g"] for c in cargo for g in c["mass_groups"]):
            return {"status": "LIFT_LIMIT"}
        reasons = screen(cargo, truck)
        if reasons:
            return {"status": "SCREEN_LIMIT", "reasons": reasons}
        layout = floor_plan(cargo, truck)
        if layout is None:
            return {"status": "LAYOUT_NOT_FOUND"}
        n = len(layout)
        if n > cfg["staging_units"]:
            return {"status": "STAGING_LIMIT"}
        slots = sorted(range(cfg["staging_units"]), key=free["staging_units"].__getitem__)[:n]
        staged = max(now, free["staging_units"][slots[-1]])
        yard = min(range(cfg["yard"]), key=free["yard"].__getitem__)
        entered = max(eta, free["yard"][yard])
        load_s = n * cfg["per_unit_s"]
        duration = cfg["prepare_s"] + load_s + cfg["seal_s"]
        docks = range(cfg["docks"]) if self.eligibility is None else self.eligibility.get(lane, ())
        if not docks:
            return {"status": "NO_ELIGIBLE_DOCK"}
        choices = []
        for dock, crew, lift in product(docks, range(cfg["crews"]), range(cfg["forklifts"])):
            check(0 <= dock < cfg["docks"], "invalid dock id")
            earliest = max(staged, entered, free["docks"][dock], free["crews"][crew],
                           free["forklifts"][lift]-cfg["prepare_s"])
            start = in_shift(earliest, duration, cfg["shift_s"])
            if start is None:
                return {"status": "SHIFT_TOO_SHORT"}
            choices.append((start, dock, crew, lift))
        start, dock, crew, lift = min(choices)
        load = start + cfg["prepare_s"]
        finish = load + load_s
        depart = finish + cfg["seal_s"]
        free["yard"][yard] = start
        for s in slots:
            free["staging_units"][s] = finish
        free["docks"][dock] = free["crews"][crew] = depart
        free["forklifts"][lift] = finish
        self.used.add(offer.key)
        self.done.update(c["id"] for c in cargo)
        return dict(status="SHADOW_RESERVED", dispatch_authorized=False, physical_execution_allowed=False,
                    margin="UNKNOWN" if offer.quote_fen is None else "ACCOUNTING_UNVERIFIED",
                    quote_fen=offer.quote_fen, request=now, confirmed=confirm, eta=eta, entered=entered,
                    staged=staged, start=start, load=load, finish=finish, depart=depart,
                    overdue_s={c["id"]: max(0, depart-seconds(c["deadline_proxy"])) for c in cargo},
                    dock=dock, crew=crew, lift=lift, slots=slots, yard=yard, offer=offer.key,
                    model=offer.model, layout=layout)
