"""Single release decision, fixed G1 versus E1. No sample, scoring or horizon access."""
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, replace
from math import prod
from time import perf_counter_ns

from experiments.linyi_floor_check.policy import minimum_area
from experiments.linyi_joint_check.policy import choices, ids
from experiments.linyi_loading_check.checker import Budget, check
from experiments.linyi_public_fifo.inputs import Case, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_rolling_v1.policy import Cutoff, Move, Policy

QUERY_PHASES = ("primary", "permit", "early", "hold")
PHASES = (*QUERY_PHASES, "screen", "verdict", "release")
PARTS = ("generate_ns", "cache_ns", "check_ns", "log_ns", "other_ns")


def _without(pool, jobs):
    gone = set(ids(jobs))
    return tuple(t for t in pool if t.number not in gone)


def _departures(path):
    return {key: end for group, end in zip(path["loads"], path["exits"], strict=True)
            for key in group}


def _verdict(paths, unresolved, next_dock):
    if unresolved:
        return "UNKNOWN"
    if any(p["left"] or len(p["loads"]) != 2 for p in paths.values()):
        return "INCOMPLETE"
    if any(p["exits"][-1] > next_dock for p in paths.values()):
        return "DOCK"
    early, hold = (_departures(paths[k]) for k in ("early", "hold"))
    require(early.keys() == hold.keys() and early, "path coverage")
    if any(early[k] > hold[k] for k in early):
        return "LATER"
    return "EARLY" if any(early[k] < hold[k] for k in early) else "NO_GAIN"


class Departure(Policy):
    """Reuse frozen time, capacity and real-certificate rules. Each instance has private caches."""

    def __init__(self, arm, truck, kinds, clock, *, limit=Budget(), cap=128, journal=None):
        require(arm in ("G1", "E1"), "early-dispatch arm")
        super().__init__("G1", truck, kinds, clock, limit=limit, cap=cap, journal=journal)
        self.arm = arm

    @contextmanager
    def _section(self, phase):
        timer = self.times[phase]
        self.phase, self.timer = phase, timer
        before = self.meter.copy()
        start = perf_counter_ns()
        try:
            yield
        finally:
            timer["total_ns"] = perf_counter_ns() - start
            timer["other_ns"] = timer["total_ns"] - sum(timer[k] for k in PARTS[:-1])
            if phase in QUERY_PHASES:
                part = dict(self.meter - before)
                if part.get("checks"):
                    part["geometry_ns"] = timer["check_ns"]
                self.counts[phase] = part

    def _check(self, group, scope, optional):
        if optional:
            if self.cap is not None and self.meter["extra"] >= self.cap:
                raise Cutoff
            self.meter["extra"] += 1
        self.meter["logical"] += 1
        tick = perf_counter_ns()
        key = ids(group)
        cache = self.caches[scope]
        result = cache.get(key)
        self.timer["cache_ns"] += perf_counter_ns() - tick
        if result is not None:
            self.meter["hits"] += 1
        else:
            tick = perf_counter_ns()
            self.emit("candidate_start", list(key))
            self.timer["log_ns"] += perf_counter_ns() - tick
            tick = perf_counter_ns()
            result = check(group, self.kinds, self.truck, self.limit)
            elapsed = perf_counter_ns() - tick
            self.timer["check_ns"] += elapsed
            tick = perf_counter_ns()
            self.emit("candidate", dict(scope=scope, tickets=list(key), result=asdict(result),
                                        ns=elapsed, slot=self.slot, phase=self.phase))
            self.timer["log_ns"] += perf_counter_ns() - tick
            tick = perf_counter_ns()
            cache[key] = result
            self.timer["cache_ns"] += perf_counter_ns() - tick
            self.meter["checks"] += 1
            self.meter["geometry_ns"] += elapsed
            if result.verdict == "UNRESOLVED":
                self.meter["unknown"] += 1
        if result.verdict == "UNRESOLVED":
            self.meter["touches"] += 1
        return result

    def _pick(self, st, pool, scope, keep=(), pending=()):
        """Time candidate generation even when removed by the wait-eligibility filter."""
        keep, pending = set(ids(keep)), set(ids(pending))
        tick = perf_counter_ns()
        groups = choices(pool)
        self.timer["generate_ns"] += perf_counter_ns() - tick
        while True:
            tick = perf_counter_ns()
            g = next(groups, None)
            self.timer["generate_ns"] += perf_counter_ns() - tick
            if g is None or len(g) <= len(keep):
                return ()
            if keep:
                present = set(ids(g))
                if not (keep <= present and present & pending):
                    continue
            if self._valid(st, g, scope, scope != "real"):
                return g

    def _anchor(self, st):
        with self._section("primary"):
            ready = tuple(q for q in st.queue if q.scan + self.c["ready"] <= st.time)
            if not ready:
                first = Move("EMPTY")
            elif not st.budget:
                first = Move("NO_BUDGET")
            else:
                batch = self._pick(st, ready, "real")
                first = Move("S0", batch) if batch else Move("BLOCKED")
        with self._section("permit"):
            pending = st.queue[len(ready):]
            permit = ()
            if first.jobs and pending and first.jobs[0].number not in st.waited:
                later = replace(st, time=st.time + self.c["step"])
                permit = self._pick(later, st.queue, "real", first.jobs, pending)
        return ready, pending, first, permit

    def _screen(self, st, ready, pending, jobs, permit):
        """Summaries reveal no exact scan or individual wait. Strict overflow uses merged columns."""
        def floor(group):
            return minimum_area(group, self.kinds, self.truck)

        def slack(group, time):
            exit_at = self._exit(replace(st, time=time), group)
            margin = min(job.scan + self.c["due"] for job in group) - exit_at
            require(margin >= 0, "negative margin on admitted manifest")
            return min(margin // self.c["step"], 2)

        if not permit:
            return None, "NO_PERMIT"
        after, skipped = _without(st.queue, jobs), _without(st.queue, permit)
        mass = sum(t.mass100 for t in ready)
        volume = sum(t.volume for t in ready)
        area = floor(ready)
        bounds = [name for name, excess in (("MASS", mass > self.truck.payload100),
                                             ("VOLUME", volume > prod(self.truck[:3])),
                                             ("FLOOR", area > prod(self.truck[:2]))) if excess]
        screen = dict(ready_ids=list(ids(ready)), pending_ids=list(ids(pending)),
                      left_ids=list(ids(after)), hold_left_ids=list(ids(skipped)),
                      ready_floor=area, first_floor=floor(jobs), permit_floor=floor(permit),
                      left_floor=floor(after), hold_left_floor=floor(skipped),
                      ready_mass100=mass, ready_volume=volume, bounds=bounds,
                      first_slack=slack(jobs, st.time), permit_slack=slack(permit, st.time+self.c["step"]))
        tests = ((self.arm == "G1", "BASE"), (self.meter["touches"] > 0, "UNKNOWN"),
                 (st.budget < 2, "QUOTA"), (not bounds, "NO_BOUND"),
                 (len(ready)-len(jobs) != 1, "NOT_ONE"))
        return screen, next((why for applies, why in tests if applies), None)

    def _two_trucks(self, st, first):
        """Use the first real-rule manifest in each subsequent step. Never reserve the permit."""
        loads, exits = [], []
        if not first:
            st = replace(st, time=st.time+self.c["step"])
        for k in range(2):
            if not st.queue or not st.budget:
                break
            jobs = first if first and k == 0 else self._pick(st, st.queue, "look")
            if not jobs:
                break
            loads.append(list(ids(jobs)))
            st, _ = self._advance(st, Move("S0", jobs))
            exits.append(st.dock)
        return dict(loads=loads, exits=exits, left=list(ids(st.queue)))

    def decide(self, st):
        begin = perf_counter_ns()
        require(type(st.time) is int and st.time >= 0 and st.time % self.c["step"] == 0
                and type(st.budget) is int and st.budget >= 0 and st.dock >= 0 and st.longest >= 0,
                "state or calendar")
        require(all(0 <= t.scan <= st.time for t in st.queue)
                and all(a.scan <= b.scan and a.number < b.number for a, b in zip(st.queue, st.queue[1:])),
                "future or unordered queue")
        self.slot = st.time // self.c["step"]
        self.meter, self.rejections = Counter(), Counter()
        self.times = {key: dict.fromkeys((*PARTS, "total_ns"), 0) for key in PHASES}
        self.counts = {phase: {} for phase in QUERY_PHASES}
        ready, pending, first, permit = self._anchor(st)

        with self._section("screen"):
            screen, why = self._screen(st, ready, pending, first.jobs, permit)
        paths = {}
        if why is None:
            try:
                with self._section("early"):
                    paths["early"] = self._two_trucks(st, first.jobs)
                with self._section("hold"):
                    paths["hold"] = self._two_trucks(st, ())
            except Cutoff:
                paths = {}
                why = "CAP"
        with self._section("verdict"):
            if why is None:
                third = st.time + 3*self.c["step"] + self.c["response"] + self.c["gate"]
                why = _verdict(paths, self.meter["touches"], third)
            choice = first if not permit or why == "EARLY" else Move("WAIT")
        event = dict(slot=self.slot, budget=st.budget, ready=len(ready), pending=len(pending),
                     head=ready[0].number if ready else None, certified=list(ids(first.jobs)),
                     forecast=list(ids(permit)), choice=choice.label, action="SEND" if choice.jobs else choice.label,
                     sent=list(ids(choice.jobs)), meter=dict(self.meter), phase_counts=self.counts,
                     rejected=dict(self.rejections), why=why, screen=screen, paths=paths,
                     fallback="CAP" if why == "CAP" else None)
        with self._section("release"):
            if choice.jobs:
                evidence = self.caches["real"][ids(choice.jobs)]
                require(evidence.verdict == "PLACED" and evidence.layout, "missing real certificate")
                customers = {t.number: t.demand for t in choice.jobs}
                check_layout(Case(self.truck, 1, self.kinds, customers, {}), event["sent"], evidence.layout)
                event.update(dock=self._start(st), exit=self._exit(st, choice.jobs), stats=evidence.stats,
                             layout=evidence.layout)
        elapsed = perf_counter_ns() - begin
        self.times["overhead_ns"] = elapsed - sum(row["total_ns"] for row in self.times.values())
        event.update(ns=elapsed, timing=self.times)
        return event
