"""Synthetic journals for a single suppressed G1 wait and its independent audit."""

from copy import deepcopy
from dataclasses import asdict
from unittest import TestCase
from unittest.mock import patch

from experiments.linyi_loading_check.checker import Budget, Result
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_six_recheck.review import validate as validate_reference
from experiments.linyi_wait_mechanism.review import validate


CLOCK = dict(step=10, ready=10, response=2, gate=1, work=3, each=2, due=50)
BUDGET = Budget(0, 1)


def sample(count=4):
    customers = {i: {1: 1} for i in range(1, count + 1)}
    return Case(Vehicle(3, 3, 1, 10), 2, {1: Kind(1, 1, 1, 1, 0, 0)},
                customers, dict.fromkeys(customers, (1, 1, 1)))


def certificate(*tickets):
    n = len(tickets)
    stats = dict(boxes=n, mass100=n, volume=n, cross=0, columns=n, floor=n)
    layout = [[ticket, 1, 1, 0, y, 0, 1, 1, 1] for y, ticket in enumerate(tickets)]
    result = Result("PLACED", "PLACED", "ORIGINAL", stats, layout, 0, {}, {})
    return dict(tickets=list(tickets), ns=3, result=asdict(result))


def event(slot, **fields):
    row = dict(slot=slot, budget=2, ready=0, pending=0, head=None, action="EMPTY", proposed=[], rejected={},
               returned=[], certified=[], forecast=[], forecast_rejections={}, sent=[], ns=7)
    row.update(fields)
    return row


def hold(slot, budget, head, extra):
    return event(slot, budget=budget, ready=1, pending=1, head=head, action="WAIT",
                 proposed=[head], certified=[head], forecast=[head, extra])


def release(slot, record, *, budget=2, pending=0, dock=None, each=2):
    order = record["tickets"]
    proof = record["result"]
    dock = slot*10 + 3 if dock is None else dock
    return event(slot, budget=budget, ready=len(order), pending=pending, head=order[0], action="SEND",
                 proposed=order, certified=order, sent=order, dock=dock, exit=dock+3+each*len(order),
                 stats=proof["stats"], layout=proof["layout"])


def reference_trace():
    first = certificate(1, 2)
    second = certificate(3, 4)
    events = [event(0, pending=1), hold(1, 2, 1, 2), release(2, first, pending=1),
              hold(3, 1, 3, 4), release(4, second, budget=1)]
    return events, [certificate(1), first, certificate(3), second]


def branch_trace():
    first = certificate(1)
    second = certificate(2, 3)
    events = [event(0, pending=1), release(1, first, pending=1), hold(2, 1, 2, 3),
              release(3, second, budget=1, pending=1),
              event(4, budget=0, ready=1, head=4, action="NO_BUDGET")]
    return events, [first, certificate(2), second]


class WaitReview(TestCase):
    def test_only_selected_slot_is_forced_and_g1_resumes(self):
        case = sample()
        scans = [0, 5, 15, 25]
        reference, control_log = reference_trace()
        self.assertTrue(validate_reference(case, scans, 0, CLOCK, "G1", reference, control_log, BUDGET)["full"])
        events, candidates = branch_trace()
        reference[0]["ns"] = 99
        with patch("experiments.linyi_joint_check.policy.Rule.decide", side_effect=AssertionError), \
             patch("experiments.linyi_loading_check.checker.check", side_effect=AssertionError):
            stats = validate(case, scans, 0, CLOCK, 1, events, candidates, BUDGET, reference)
        self.assertEqual(stats, dict(full=False, trips=2, used_boxes=3, ontime=3, late=0, unsent=[4],
                         wait_s=78, max_s=35, elapsed_ns=35, decisions=5, active=3, peak_ns=7,
                         returns=0, return_reasons={}, bypasses=0, holds=1,
                         actions={"EMPTY": 1, "SEND": 2, "WAIT": 1, "NO_BUDGET": 1},
                         forecast_kept=1, forecast_not_kept=0, new_boarded=1))

    def test_an_earlier_wait_and_its_candidate_cache_stay_intact(self):
        reference, log = reference_trace()
        events = reference[:3] + [release(3, log[2], budget=1, pending=1),
                                  event(4, budget=0, ready=1, head=4, action="NO_BUDGET")]
        stats = validate(sample(), [0, 5, 15, 25], 0, CLOCK, 3, events, log[:3], BUDGET, reference)
        self.assertEqual((stats["holds"], stats["forecast_kept"], stats["unsent"]), (1, 1, [4]))
        fake = deepcopy(reference)
        fake[1]["forecast"] = [1, 3]
        with self.assertRaisesRegex(ValueError, "reference prefix"):
            validate(sample(), [0, 5, 15, 25], 0, CLOCK, 3, events, log[:3], BUDGET, fake)

    def test_real_branch_dock_release_controls_the_next_service(self):
        clock = {**CLOCK, "each": 10}
        single, pair, tail = certificate(1), certificate(1, 2), certificate(2)
        reference = [event(0, pending=1), hold(1, 2, 1, 2), release(2, pair, each=10),
                     event(3, budget=1), event(4, budget=1)]
        events = [event(0, pending=1), release(1, single, pending=1, each=10),
                  release(2, tail, budget=1, dock=26, each=10), event(3, budget=0), event(4, budget=0)]
        stats = validate(sample(2), [0, 5], 0, clock, 1, events, [single, tail], BUDGET, reference)
        self.assertEqual((stats["wait_s"], stats["max_s"]), (60, 34))
        events[2] = release(2, tail, budget=1, each=10)
        with self.assertRaisesRegex(ValueError, "event dock"):
            validate(sample(2), [0, 5], 0, clock, 1, events, [single, tail], BUDGET, reference)

    def test_reference_must_have_an_eligible_wait(self):
        reference, _ = reference_trace()
        events, candidates = branch_trace()
        for field, value, error in (("action", "SEND", "reference wait"),
                                    ("certified", [1, 2], "reference wait fields"),
                                    ("forecast", [1, 3], "reference forecast ineligible"),
                                    ("forecast", [True, 2], "reference forecast"),
                                    ("forecast_rejections", {"UNRESOLVED": 1}, "forecast rejection counts")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, error):
                fake = deepcopy(reference)
                fake[1][field] = value
                validate(sample(), [0, 5, 15, 25], 0, CLOCK, 1, events, candidates, BUDGET, fake)
        with self.assertRaisesRegex(ValueError, "intervention slot"):
            validate(sample(), [0, 5, 15, 25], 0, CLOCK, True, events, candidates, BUDGET, reference)

    def test_branch_rejects_hidden_forecasts_bad_events_and_bad_candidates(self):
        reference, _ = reference_trace()
        events, candidates = branch_trace()
        for slot, field, value in ((1, "forecast", [1, 2]), (1, "sent", [1, 2]), (2, "forecast", [2, 4]),
                                   (2, "action", "SEND"), (4, "budget", True)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, f"event {field}"):
                fake = deepcopy(events)
                fake[slot][field] = value
                validate(sample(), [0, 5, 15, 25], 0, CLOCK, 1, fake, candidates, BUDGET, reference)
        for rows, error in ((candidates[:2], "missing candidate"), (candidates + [certificate(1, 2)], "unused candidate"),
                            ([candidates[0], certificate(1, 2), *candidates[1:]], "candidate order"),
                            ([{**candidates[0], "tickets": [True]}, *candidates[1:]], "candidate order"),
                            ([{**candidates[0], "ns": -1}, *candidates[1:]], "candidate time")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                validate(sample(), [0, 5, 15, 25], 0, CLOCK, 1, events, rows, BUDGET, reference)
        fake = deepcopy(candidates)
        fake[0]["result"]["layout"][0][3] = -1
        with self.assertRaisesRegex(ValueError, "original decision or placement changed"):
            validate(sample(), [0, 5, 15, 25], 0, CLOCK, 1, events, fake, BUDGET, reference)
