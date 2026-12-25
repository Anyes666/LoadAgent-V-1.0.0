"""LY-ROLL-1.0. The caller reveals the current queue only. No instance or horizon input."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from itertools import product
from math import prod
from time import perf_counter_ns

from experiments.linyi_joint_check.policy import Ticket, choices, ids
from experiments.linyi_loading_check.checker import Budget, check
from experiments.linyi_public_fifo.inputs import Case, require
from experiments.linyi_public_fifo.verify import check_layout

ARMS = ("G0", "G1", "P", "T0", "J0", "T1", "J1")
TIME_KEYS = ("ready", "due", "step", "response", "gate", "work", "each")


@dataclass(frozen=True)
class State:
    queue: tuple
    time: int
    budget: int
    dock: int = 0
    waited: frozenset = frozenset()
    longest: int = 0


@dataclass(frozen=True)
class Move:
    label: str
    jobs: tuple = ()

    @property
    def rank(self):
        return {"S0": 0, "S1": 1, "WAIT": 2}.get(self.label, 3)


@dataclass(frozen=True)
class Outcome:
    first: Move
    second: Move
    world: int
    trips: int
    wait: int
    peak: int
    count: int
    route: tuple
    left: tuple

    @property
    def mean(self):
        return Fraction(self.wait, self.count)

    def public(self):
        # Do not persist per-ticket registration times or absolute wait levels.
        return dict(first=self.first.label, second=self.second.label, world=self.world,
                    route=list(self.route), trips=self.trips, left=list(self.left))


class Cutoff(Exception):
    """The next optional candidate would exceed the predeclared per-decision cap."""


def active_clock(clock):
    out = {k: clock[k] for k in TIME_KEYS}
    require(all(type(v) is int and v >= 0 for v in out.values())
            and 0 < out["ready"] <= out["step"] and out["due"] > 0, "invalid lane clock")
    return out


class Policy:
    """One instance per trajectory. Real certificates never come from a dry run."""

    def __init__(self, arm, truck, kinds, clock, *, limit=Budget(), cap=None, journal=None):
        require(arm in ARMS and (cap is None or type(cap) is int and cap >= 0), "strategy parameters")
        self.arm = arm
        self.c = active_clock(clock)
        self.truck, self.kinds = truck, kinds
        self.swap = arm in ("P", "J0", "J1")
        self.time_choice = arm in ("T0", "J0", "T1", "J1")
        self.stress = arm in ("T1", "J1")
        self.limit, self.cap = limit, cap
        self.emit = journal or (lambda kind, data: None)
        self.caches = {"real": {}, "look": {}, "wave": {}}

    def _start(self, st):
        return max(st.dock, st.time + self.c["response"] + self.c["gate"])

    def _exit(self, st, jobs):
        return self._start(st) + self.c["work"] + self.c["each"] * sum(i.boxes for i in jobs)

    def _check(self, group, scope, optional):
        if optional:
            if self.cap is not None and self.meter["extra"] >= self.cap:
                raise Cutoff
            self.meter["extra"] += 1
        self.meter["logical"] += 1
        key = ids(group)
        cache = self.caches[scope]
        if key in cache:
            self.meter["hits"] += 1
        else:
            self.emit("candidate_start", list(key))
            start = perf_counter_ns()
            result = check(group, self.kinds, self.truck, self.limit)
            ns = perf_counter_ns()-start
            self.emit("candidate", dict(scope=scope, tickets=list(key), result=asdict(result), ns=ns))
            cache[key] = result
            self.meter["checks"] += 1
            self.meter["geometry_ns"] += ns
            self.meter["unknown"] += int(result.verdict == "UNRESOLVED")
        return cache[key]

    def _valid(self, st, jobs, scope, optional):
        self.meter["candidates"] += 1
        if self._exit(st, jobs) > jobs[0].scan + self.c["due"]:
            reason = "DEADLINE"
        elif sum(t.mass100 for t in jobs) > self.truck.payload100:
            reason = "MASS"
        elif sum(t.volume for t in jobs) > prod(self.truck[:3]):
            reason = "VOLUME"
        else:
            result = self._check(jobs, scope, optional)
            if result.verdict == "PLACED":
                return True
            reason = result.reason
        self.rejections[scope + "_" + reason] += 1
        return False

    def _primary(self, st, scope, allow_wait):
        ready = tuple(i for i in st.queue if i.scan + self.c["ready"] <= st.time)
        if not ready:
            return Move("EMPTY"), (), ready
        if not st.budget:
            return Move("NO_BUDGET"), (), ready
        first = next((g for g in choices(ready) if self._valid(st, g, scope, scope != "real")), ())
        if not first:
            return Move("BLOCKED"), (), ready
        permit = ()
        pending = st.queue[len(ready):]
        if allow_wait and pending and first[0].number not in st.waited:
            later = replace(st, time=st.time + self.c["step"])
            keep = set(ids(first))
            extra = set(ids(pending))
            for g in choices(st.queue):
                if len(g) <= len(first):
                    break
                candidate = set(ids(g))
                if keep <= candidate and candidate & extra and self._valid(later, g, scope, scope != "real"):
                    permit = g
                    break
        return Move("S0", first), permit, ready

    def _menu(self, st, scope, first, permit, ready):
        menu = [first]
        m = len(first.jobs)
        if self.swap and 1 < m < len(ready):
            # At fixed m all lists consist of the first m+1 tickets minus one,
            # trying the last omission first. Do not revisit S0 or any earlier one.
            front = ready[:m+1]
            for omit in range(m, 0, -1):
                g = front[:omit] + front[omit+1:]
                if ids(g) > ids(first.jobs) and self._valid(st, g, scope, True):
                    menu.append(Move("S1", g))
                    break
        if permit:
            menu.append(Move("WAIT"))
        return menu

    def _advance(self, st, move):
        later = st.time + self.c["step"]
        if not move.jobs:
            waited = st.waited | {st.queue[0].number} if move.label == "WAIT" else st.waited
            return replace(st, time=later, waited=waited), 0
        end = self._exit(st, move.jobs)
        gone = set(ids(move.jobs))
        waits = [end-i.scan for i in move.jobs]
        return (State(tuple(i for i in st.queue if i.number not in gone), later,
                      st.budget-1, end, st.waited, max(st.longest, max(waits))), sum(waits))

    def _worlds(self, st):
        yield ()
        if self.stress and st.time >= self.c["step"]:
            # All arrivals since the preceding call are necessarily still visible.
            delta = self.c["step"]
            recent = tuple(j for j in st.queue if st.time-delta < j.scan <= st.time)
            if recent:
                last = st.queue[-1].number
                yield tuple(j._replace(number=last+n, scan=j.scan+delta)
                            for n, j in enumerate(recent, 1))

    @staticmethod
    def _step_info(move):
        return [move.label, list(ids(move.jobs))]

    def _paths(self, start, first, world, added):
        st, w_first = self._advance(start, first)
        st = replace(st, queue=st.queue + added)
        scope = "wave" if world else "look"
        menu = self._menu(st, scope, *self._primary(st, scope, self.time_choice))
        for second in menu:
            here, w = self._advance(st, second)
            w += w_first
            route = [self._step_info(first), self._step_info(second)]
            # After the second call all outstanding tickets are ready. No new
            # arrivals or budget replenishment, and the deadline cannot improve.
            while here.queue and here.budget:
                tail = self._primary(here, scope, False)[0]
                route.append(self._step_info(tail))
                if not tail.jobs:
                    break
                here, delta = self._advance(here, tail)
                w += delta
            yield Outcome(first, second, world, start.budget-here.budget, w, here.longest,
                          len(start.queue)+len(added), tuple(route), ids(here.queue))

    def _plan(self, st, menu, event):
        worlds = tuple(self._worlds(st))
        event["worlds"] = len(worlds)
        plans = []
        for first in menu:
            for z, arrivals in enumerate(worlds):
                for p in self._paths(st, first, z, arrivals):
                    plans.append(p)
                    item = p.public()
                    if not p.left:
                        # Subtract the common clock offset within a world; the
                        # score remains comparable without revealing scan times.
                        item["exit_sum_from_call"] = p.wait + sum(t.scan-st.time for t in st.queue + arrivals)
                    event["paths"].append(item)
        peaks = sorted({p.peak for p in plans if not p.left})
        for p, item in zip(plans, event["paths"]):
            if not p.left:
                item["peak_rank"] = peaks.index(p.peak)

        # Enumerate the whole tree. The first move must be common; the second
        # may differ only after the additional wave has actually been revealed.
        if len(worlds) == 2:
            trees = []
            for first in menu:
                options = [[x for x in plans if x.first == first and x.world == z and not x.left]
                           for z in range(2)]
                for p, q in product(*options):
                    score = (max(p.trips, q.trips), max(p.mean, q.mean), max(p.peak, q.peak),
                             p.trips, p.mean, p.peak, first.rank, p.second.rank, q.second.rank)
                    trees.append((score, p, q))
            if trees:
                _, p, q = min(trees, key=lambda x: x[0])
                event["selected"] = [plans.index(p), plans.index(q)]
                return p.first
            event["drop_wave"] = True
        eligible = [p for p in plans if p.world == 0 and not p.left]
        if eligible:
            win = min(eligible, key=lambda p: (p.trips, p.wait, p.peak, p.first.rank, p.second.rank))
            event["selected"] = [plans.index(win)]
            return win.first
        event["fallback"] = "INCOMPLETE"
        return None

    def decide(self, st):
        require(type(st.time) is int and st.time >= 0 and st.time % self.c["step"] == 0
                and type(st.budget) is int and st.budget >= 0 and st.dock >= 0 and st.longest >= 0,
                "invalid state")
        require(all(0 <= j.scan <= st.time for j in st.queue)
                and all(i.scan <= j.scan and i.number < j.number for i, j in zip(st.queue, st.queue[1:])),
                "future or unordered tickets")
        self.caches["wave"].clear()
        self.meter, self.rejections = Counter(), Counter()
        first, permit, ready = self._primary(st, "real", self.time_choice or self.arm == "G1")
        event = dict(slot=st.time//self.c["step"], budget=st.budget, ready=len(ready),
                     pending=len(st.queue)-len(ready), head=ready[0].number if ready else None,
                     certified=list(ids(first.jobs)), forecast=list(ids(permit)), alt=[],
                     paths=[], selected=[], worlds=0, fallback=None, drop_wave=False)
        base = Move("WAIT") if permit else first
        decision = base
        if first.jobs and self.arm not in ("G0", "G1"):
            try:
                menu = self._menu(st, "real", first, permit, ready)
                event["alt"] = next((list(ids(m.jobs)) for m in menu if m.label == "S1"), [])
                if len(menu) > 1:
                    decision = self._plan(st, menu, event) or base
            except Cutoff:
                event["fallback"] = "CAP"
                event["selected"] = []
                decision = base
        event.update(choice=decision.label, action="SEND" if decision.jobs else decision.label,
                     sent=list(ids(decision.jobs)), meter=dict(self.meter), rejected=dict(self.rejections))
        if decision.jobs:
            result = self.caches["real"][ids(decision.jobs)]
            require(result.verdict == "PLACED" and result.layout, "missing dispatch certificate")
            customers = {t.number: t.demand for t in decision.jobs}
            check_layout(Case(self.truck, 1, self.kinds, customers, {}), event["sent"], result.layout)
            event.update(dock=self._start(st), exit=self._exit(st, decision.jobs),
                         stats=result.stats, layout=result.layout)
        return event
