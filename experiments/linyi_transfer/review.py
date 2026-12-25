"""Replay every physical certificate in order against the actual dispatch history."""
from collections import Counter
from itertools import combinations
from math import prod

from experiments.linyi_early_dispatch.replay import verify_times
from experiments.linyi_early_dispatch.review import _Replay
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout


class _Transfer(_Replay):
    def _inspect(self, group, scope, end, allowance):
        if end > min(self.registered[i] for i in group) + self.clock["due"]:
            return "DEADLINE", None
        if sum(self.case.ledger[i][1] for i in group) > self.case.vehicle.payload100:
            return "MASS", None
        if sum(self.case.ledger[i][2] for i in group) > prod(self.case.vehicle[:3]):
            return "VOLUME", None
        if self.meter["extra"] >= allowance:
            return "CAP", None
        # Only the old primary/permit/look scopes persist. Even repeated exchange
        # queries must consume a fresh, independently audited journal entry.
        self.meter["extra"] += 1
        result = self._certificate(group, scope, False)
        del self.cache[scope, group]
        return result.reason, result

    def _burden(self, tail):
        return (sum(self.case.ledger[i][1] for i in tail),
                sum(self.case.ledger[i][2] for i in tail), self._floor(tail))

    def _rank(self, trial, peak):
        a, b = trial["exits"]
        waits = [a - self.registered[i] for i in trial["first"]]
        waits.extend(b - self.registered[i] for i in trial["tail"])
        return sum(waits), max(peak, max(waits)), trial["first"]

    def _winner(self, trials, tick, peak):
        reference = trials[0]
        placed = ["PLACED", "PLACED"]
        paired = reference["result"] == placed
        if paired:
            limits = self._burden(reference["tail"])
            total, longest, _ = self._rank(reference, peak)
        horizon = tick + 2*self.clock["step"] + self.clock["response"] + self.clock["gate"]
        scores = {}
        for index, candidate in enumerate(trials[1:], 1):
            if candidate["result"] != placed or candidate["exits"][1] > horizon:
                continue
            rank = self._rank(candidate, peak)
            if paired:
                if rank[0] >= total or rank[1] > longest:
                    continue
                if any(x > y for x, y in zip(self._burden(candidate["tail"]), limits)):
                    continue
            scores[index] = rank
        if not scores:
            return 0, "KEEP"
        return min(scores, key=scores.get), "SAVE_WAIT" if paired else "RESCUE"

    def _exchange(self, arm, base, tick, free, waits):
        x = dict(reason="BASE", trials=[], chosen=0, meter={})
        if base["budget"] < 2 or base["meter"].get("touches"):
            return x, None
        if arm == "R" and base["forecast"] and base["ready"] > len(base["certified"]):
            x["reason"] = "EARLY"
            return x, None
        anchor = tuple(base["sent"])
        m = len(anchor)
        if arm not in ("G2", "E2") or base["forecast"] or not 2 <= m < base["ready"]:
            return x, None

        self.phase, self.meter = "exchange", Counter()
        allowance = self.cap - base["meter"].get("extra", 0)
        visible = [i for i in self.registered if i not in waits]
        witnesses = {}
        for rest in combinations(visible[1:m+1], m-1):
            first = (visible[0], *rest)
            if first < anchor:
                continue
            tail = tuple(i for i in visible if i not in first)
            trial = dict(first=list(first), tail=list(tail), result=[], exits=[])
            x["trials"].append(trial)
            end = free
            for offset, (scope, group) in enumerate((("swap", first), ("tail", tail))):
                end = self._exit(tick + offset*self.clock["step"], end, group)
                trial["exits"].append(end)
                if not offset and first == anchor:
                    outcome = "PLACED"  # The replay of the base release verified this manifest.
                else:
                    outcome, evidence = self._inspect(group, scope, end, allowance)
                    if not offset:
                        witnesses[len(x["trials"])-1] = evidence
                trial["result"].append(outcome)
                if outcome in ("CAP", "UNRESOLVED"):
                    x.update(reason="CAP" if outcome == "CAP" else "UNKNOWN", meter=dict(+self.meter))
                    return x, None
                if outcome != "PLACED":
                    break
        x["meter"] = dict(+self.meter)
        x["chosen"], x["reason"] = self._winner(x["trials"], tick, max(waits.values(), default=0))
        return x, witnesses.get(x["chosen"])

    def actual(self, arm, tick, free, quota, waits, delayed, recorded):
        require(type(recorded) is dict and type(recorded.get("ns")) is int, "decision schema")
        b = self.slot(tick, free, quota, waits, delayed, recorded.get("base"))
        x, witness = self._exchange(arm, b, tick, free, waits)
        require(recorded["ns"] >= b["ns"] + x["meter"].get("geometry_ns", 0), "decision time")
        expected = {k: b[k] for k in ("slot", "head", "ready", "pending", "budget", "certified",
                                     "forecast", "choice", "action", "sent", "fallback")}
        expected.update(base=b, exchange=x, ns=recorded["ns"],
                        meter=dict(Counter(b["meter"]) + Counter(x["meter"])))
        if x["reason"] == "CAP":
            expected["fallback"] = "CAP"
        if x["chosen"]:
            expected.update(choice="S1", action="SEND", sent=x["trials"][x["chosen"]]["first"])
        elif x["reason"] == "EARLY":
            expected.update(choice="S0", action="SEND", sent=b["certified"])
        group = tuple(expected["sent"])
        if group:
            if not x["chosen"]:
                witness = self.cache["real", group]
            end = self._exit(tick, free, group)
            require(quota > 0 and witness.verdict == "PLACED" and group[0] == b["head"]
                    and all(i not in waits and self.registered[i]+self.clock["ready"] <= tick
                            and end <= self.registered[i]+self.clock["due"] for i in group),
                    "invalid release")
            check_layout(self.case, group, witness.layout)
            expected.update(dock=self._dock(tick, free), exit=end, stats=witness.stats, layout=witness.layout)
        require(recorded.keys() == expected.keys(), "decision fields")
        for key, value in expected.items():
            require(_same_record(recorded[key], value), f"slot {self.index} {key}")
        return expected


def validate(case, scans, days, clock, arm, events, candidates, budget, cap=128):
    """Verify the full trace without rerunning search. Keep individual waits in memory."""
    require(arm in ("G1", "R", "E1", "G2", "E2") and type(cap) is int and cap >= 0, "arm or cap")
    require(type(case.count) is int and case.count >= 0 and type(days) is int and days > 0, "limits")
    require(all(type(clock.get(k)) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and 0 < clock["ready"] <= clock["step"] and clock["due"] > 0, "clock")
    ticks = range(0, days*DAY + clock["due"], clock["step"])
    scans, candidates = list(scans), list(candidates)
    ids = range(1, len(scans)+1)
    require(len(events) == len(ticks) and case.customers.keys() == case.ledger.keys() == set(ids),
            "calendar or ticket coverage")
    require(all(type(t) is int and 0 <= t < days*DAY and t <= ticks[-1] for t in scans)
            and scans == sorted(scans), "registration order")
    baseline = "E1" if arm in ("E1", "E2") else "G1"
    replay = _Transfer(case, clock, baseline, candidates, budget, cap)
    delayed, waits = set(), {}
    trips = free = unknown = fallback = 0
    for tick, row in zip(ticks, events):
        while len(replay.registered) < len(scans) and scans[len(replay.registered)] <= tick:
            i = len(replay.registered) + 1
            q = case.customers[i]
            require(q and all(type(n) is int and n > 0 and k in case.kinds for k, n in q.items()), "demand")
            totals = [sum(q.values()), sum(n*case.kinds[k].mass100 for k, n in q.items()),
                      sum(n*prod(case.kinds[k][:3]) for k, n in q.items())]
            require(_same_record(list(case.ledger[i]), totals), "ticket ledger")
            replay.registered[i] = scans[i-1]
        event = replay.actual(arm, tick, free, case.count-trips, waits, delayed, row)
        unknown += event["meter"].get("unknown", 0)
        fallback += int(event["fallback"] == "CAP")
        if event["action"] == "WAIT":
            delayed.add(event["head"])
        elif event["sent"]:
            trips += 1
            free = event["exit"]
            for i in event["sent"]:
                waits[i] = free - replay.registered[i]
    require(not any(True for _ in replay.records), "surplus candidate")
    try:
        verify_times([e["base"] for e in events], [q for q in candidates if q["phase"] != "exchange"])
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("base timing schema") from exc
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
