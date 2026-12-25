"""Hand-recorded traces exercise the audit without running the dispatch or loading search."""

from copy import deepcopy
from dataclasses import asdict
from unittest import TestCase
from unittest.mock import patch

from experiments.linyi_loading_check.checker import Budget, Result
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_six_recheck.review import validate


ARMS = ("V0", "F0", "G0", "V1", "F1", "G1")
CLOCK = dict(step=10, ready=10, response=2, gate=1, work=3, each=2, due=40)
BUDGET = Budget(0, 1)


def case_for_repeated_boxes(count, side=1):
    customers = {i: {1: 1} for i in range(1, count + 1)}
    ledger = dict.fromkeys(customers, (1, 1, side**2))
    return Case(Vehicle(3, 3, 1, 10), 1, {1: Kind(side, side, 1, 1, 0, 0)}, customers, ledger)


def candidate(tickets, code="PLACED", *, layout=None, area=1, method="ORIGINAL", solver=None):
    count = len(tickets)
    stats = dict(boxes=count, mass100=count, volume=area*count, cross=0, columns=count, floor=area*count)
    verdict = code if code in ("PLACED", "UNRESOLVED") else "INFEASIBLE"
    answer = Result(verdict, code, method, stats, layout, 0, {} if solver is None else solver, {})
    return dict(tickets=tickets, ns=5, result=asdict(answer))


def event(slot, **fields):
    row = dict(slot=slot, budget=1, ready=0, pending=0, head=None, action="EMPTY", proposed=[],
               rejected={}, returned=[], certified=[], forecast=[], forecast_rejections={}, sent=[], ns=7)
    row.update(fields)
    return row


def release(slot, record, **fields):
    group = record["tickets"]
    result = record["result"]
    dock = slot*CLOCK["step"] + CLOCK["response"] + CLOCK["gate"]
    row = event(slot, proposed=group, certified=group, sent=group, stats=result["stats"],
                layout=result["layout"], action="SEND", dock=dock,
                exit=dock + CLOCK["work"] + CLOCK["each"]*result["stats"]["boxes"])
    row.update(fields)
    return row


def waiting_trace(arm):
    single = candidate([1], layout=[[1, 1, 1, 0, 0, 0, 1, 1, 1]])
    pair = candidate([1, 2], layout=[[1, 1, 1, 0, 0, 0, 1, 1, 1], [2, 1, 1, 0, 1, 0, 1, 1, 1]])
    start = event(0, pending=1)
    if arm.endswith("1"):
        return [start, event(1, ready=1, pending=1, head=1, action="WAIT", proposed=[1],
                             certified=[1], forecast=[1, 2]),
                release(2, pair, ready=2, pending=1, head=1),
                event(3, budget=0, ready=1, head=3, action="NO_BUDGET")], [single, pair]
    return [start, release(1, single, ready=1, pending=1, head=1),
            event(2, budget=0, ready=1, pending=1, head=2, action="NO_BUDGET"),
            event(3, budget=0, ready=2, head=2, action="NO_BUDGET")], [single]


class SixArmReview(TestCase):
    def test_all_arms_use_current_visibility_and_preserve_stats(self):
        case = case_for_repeated_boxes(3)
        with patch("experiments.linyi_loading_check.checker.check", side_effect=AssertionError), \
             patch("experiments.linyi_joint_check.policy.Rule.decide", side_effect=AssertionError):
            for arm in ARMS:
                with self.subTest(arm=arm):
                    events, candidates = waiting_trace(arm)
                    stats = validate(case, [0, 5, 11], 0, CLOCK, arm, events, candidates, BUDGET)
                    waited = arm.endswith("1")
                    self.assertEqual(stats, dict(
                        full=False, trips=1, used_boxes=2 if waited else 1, ontime=2 if waited else 1,
                        late=0, unsent=[3] if waited else [2, 3], wait_s=55 if waited else 18,
                        max_s=30 if waited else 18, elapsed_ns=28, decisions=4, active=2 if waited else 1,
                        peak_ns=7, returns=0, return_reasons={}, bypasses=0, holds=int(waited),
                        actions=({"EMPTY": 1, "WAIT": 1, "SEND": 1, "NO_BUDGET": 1} if waited else
                                 {"EMPTY": 1, "SEND": 1, "NO_BUDGET": 2}),
                        forecast_kept=int(waited), forecast_not_kept=0, new_boarded=int(waited)))

    def test_unknown_and_solver_negative_keep_their_codes(self):
        case = case_for_repeated_boxes(2, 2)
        single = candidate([1], layout=[[1, 1, 1, 0, 0, 0, 2, 2, 1]], area=4)
        for code, info, budget in (
            ("UNRESOLVED", {"status": "DISABLED"}, Budget(0, 0)),
            ("UNRESOLVED", dict(status="UNKNOWN", conflicts=0, branches=0, deterministic=0.0), BUDGET),
            ("NO_PACKING", dict(status="INFEASIBLE", conflicts=0, branches=0, deterministic=0.0), BUDGET),
        ):
            pair = candidate([1, 2], code, area=4, method="CP_SAT", solver=info)
            for arm in ARMS:
                with self.subTest(arm=arm, solver=info["status"]):
                    reason = {"rejected": {code: 1}} if arm.startswith("G") else {
                        "proposed": [1, 2], "returned": [[2, code]]}
                    events = [event(0, pending=2), release(1, single, ready=2, head=1, **reason)]
                    events.extend(event(slot, budget=0, ready=1, head=2, action="NO_BUDGET")
                                  for slot in (2, 3))
                    stats = validate(case, [0, 0], 0, CLOCK, arm, events, [pair, single], budget)
                    self.assertEqual(stats["return_reasons"], {} if arm.startswith("G") else {code: 1})
                    self.assertEqual(stats["unsent"], [2])

    def test_unknown_forecast_cannot_hold_g1(self):
        case = case_for_repeated_boxes(2, 2)
        single = candidate([1], layout=[[1, 1, 1, 0, 0, 0, 2, 2, 1]], area=4)
        pair = candidate([1, 2], "UNRESOLVED", area=4, method="CP_SAT", solver={"status": "DISABLED"})
        events = [event(0, pending=1), release(1, single, ready=1, pending=1, head=1,
                                               forecast_rejections={"UNRESOLVED": 1})]
        events.extend(event(slot, budget=0, ready=1, head=2, action="NO_BUDGET") for slot in (2, 3))
        stats = validate(case, [0, 5], 0, CLOCK, "G1", events, [single, pair], Budget(0, 0))
        self.assertEqual(stats["holds"], 0)

    def test_deadline_equality_and_exhausted_budget(self):
        case = case_for_repeated_boxes(1)
        single = candidate([1], layout=[[1, 1, 1, 0, 0, 0, 1, 1, 1]])
        clock = {**CLOCK, "due": 18}
        events = [event(0, pending=1), release(1, single, ready=1, head=1)]
        self.assertEqual(validate(case, [0], 0, clock, "V0", events, [single], BUDGET)["max_s"], 18)
        events[1] = event(1, ready=1, head=1, action="BLOCKED", rejected={"DEADLINE": 1})
        stats = validate(case, [0], 0, {**clock, "due": 17}, "V0", events, [], BUDGET)
        self.assertIsNone(stats["max_s"])
        events[0] = event(0, budget=0, pending=1)
        events[1] = event(1, budget=0, ready=1, head=1, action="NO_BUDGET")
        stats = validate(case._replace(count=0), [0], 0, clock, "V0", events, [], BUDGET)
        self.assertEqual(stats["active"], 0)

    def test_floor_filter_allows_one_omission_at_exact_capacity(self):
        kinds = {1: Kind(4, 4, 1, 1, 0, 0), 2: Kind(2, 4, 1, 1, 0, 0)}
        case = Case(Vehicle(6, 4, 1, 10), 1, kinds, {1: {1: 1}, 2: {1: 1}, 3: {2: 1}},
                    {1: (1, 1, 16), 2: (1, 1, 16), 3: (1, 1, 8)})
        # Use height two so the volume rule does not reject ahead of the floor rule.
        case = case._replace(vehicle=case.vehicle._replace(height=2))
        layout = [[1, 1, 1, 0, 0, 0, 4, 4, 1], [3, 2, 1, 4, 0, 0, 2, 4, 1]]
        stats = dict(boxes=2, mass100=2, volume=24, cross=0, columns=2, floor=24)
        row = dict(tickets=[1, 3], ns=5, result=asdict(Result("PLACED", "PLACED", "ORIGINAL", stats,
                                                               layout, 0, {}, {})))
        events = [event(0, pending=3), release(1, row, ready=3, head=1, rejected={"FLOOR": 2})]
        events.extend(event(slot, budget=0, ready=1, head=2, action="NO_BUDGET") for slot in (2, 3))
        verified = validate(case, [0, 0, 0], 0, CLOCK, "F0", events, [row], BUDGET)
        self.assertEqual((verified["bypasses"], verified["unsent"]), (1, [2]))
        with self.assertRaisesRegex(ValueError, "candidate order"):
            validate(case, [0, 0, 0], 0, CLOCK, "G0", events, [row], BUDGET)

    def test_rejects_missing_duplicate_future_and_malformed_records(self):
        case = case_for_repeated_boxes(3)
        events, rows = waiting_trace("G1")
        for logs, error in (
            (rows[:1], "missing candidate"), (rows[::-1], "candidate order"),
            ([rows[0], rows[0], rows[1]], "candidate order"), (rows + [rows[1]], "unused candidate"),
            ([{**rows[0], "tickets": [True]}, rows[1]], "candidate order"),
            ([rows[0], {**rows[1], "tickets": [1, 3]}], "candidate order"),
            ([{**rows[0], "ns": True}, rows[1]], "candidate time"),
            ([{**rows[0], "result": {}}, rows[1]], "candidate result"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                validate(case, [0, 5, 11], 0, CLOCK, "G1", events, logs, BUDGET)
        for slot, key, value in ((1, "forecast", [1, 3]), (1, "pending", 2), (2, "sent", [1]),
                                 (2, "exit", 31), (3, "action", "SEND")):
            with self.subTest(slot=slot, key=key), self.assertRaisesRegex(ValueError, f"event {key}"):
                changed = deepcopy(events)
                changed[slot][key] = value
                validate(case, [0, 5, 11], 0, CLOCK, "G1", changed, rows, BUDGET)

    def test_recovered_layout_and_evidence_are_checked(self):
        kinds = {1: Kind(2, 2, 1, 1, 0, 0), 2: Kind(3, 1, 1, 1, 0, 0)}
        case = Case(Vehicle(4, 4, 1, 10), 1, kinds, {1: {1: 1, 2: 4}}, {1: (5, 5, 16)})
        layout = [[1, 1, 1, 1, 1, 0, 2, 2, 1], [1, 2, 1, 0, 0, 0, 3, 1, 1],
                  [1, 2, 2, 3, 0, 0, 1, 3, 1], [1, 2, 3, 1, 3, 0, 3, 1, 1],
                  [1, 2, 4, 0, 1, 0, 1, 3, 1]]
        stats = dict(boxes=5, mass100=5, volume=16, cross=0, columns=5, floor=16)
        solver = dict(status="OPTIMAL", conflicts=0, branches=0, deterministic=0.0)
        answer = Result("PLACED", "PLACED", "CP_SAT", stats, layout, 0, solver, {})
        row = dict(tickets=[1], ns=5, result=asdict(answer))
        events = [event(0, pending=1), release(1, row, ready=1, head=1),
                  event(2, budget=0), event(3, budget=0)]
        self.assertTrue(validate(case, [0], 0, CLOCK, "F0", events, [row], BUDGET)["full"])
        for key, val, error in (("solver", {**solver, "status": "UNKNOWN"}, "solver evidence"),
                                ("nodes", 1, "node budget"), ("stats", {**stats, "floor": 15}, "cargo totals"),
                                ("layout", [[*layout[0][:3], 0, 0, *layout[0][5:]], *layout[1:]], "overlap")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, error):
                altered = {**row, "result": {**row["result"], key: val}}
                validate(case, [0], 0, CLOCK, "F0", events, [altered], BUDGET)
