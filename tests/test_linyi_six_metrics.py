"""Counterexamples for selection, sign conventions and the inherited scientific gates."""
import unittest

from experiments.linyi_six_recheck.metrics import (ARMS, common,
                                                    comparison, distribution, gates, interaction,
                                                    observe, service, split)

C = dict(step=100, response=0, gate=0, work=0, each=1, ready=0, due=1500)


def obs(groups):
    events = []
    for s in range(5):
        ids = groups.get(s, [])
        rec = dict(slot=s, sent=ids, action="SEND" if ids else "EMPTY", head=None, ready=0, pending=0,
                   budget=5-s, certified=ids)
        if ids:
            rec.update(layout=[None]*len(ids), dock=100*s, exit=100*s+len(ids))
        events.append(rec)
    unserved = sorted(set([1,2])-set(i for row in groups.values() for i in row))
    stats = dict(full=not unserved, trips=len(groups), late=0, ontime=2-len(unserved), unsent=unserved,
                 returns=0, holds=0, forecast_kept=0, new_boarded=0, bypasses=0)
    return observe(events,stats,[0,0],C)


class Metrics(unittest.TestCase):
    def test_file_averaging_guards_sign(self):
        d = distribution(["101A","101B","102B"],[3,3,-4])
        self.assertTrue(d["raw_direction"])
        self.assertEqual(d["file_mean"], -0.5)
        self.assertFalse(d["strong_direction"])
        self.assertEqual(d["leave_file_out_range"],[-4,6])
        self.assertFalse(distribution(["101A"],[0])["strong_direction"])
        self.assertIsNone(distribution([],[])["strong_direction"])
        self.assertEqual(split(["101A","101B","102A"])["both"], ["101A","101B"])

    def test_no_service_tradeoff(self):
        a = obs({1:[1]})
        b = obs({1:[2]})
        t = {("101A","x"):a, ("101A","y"):b}
        diff = service(t,["101A"],"x","y")
        self.assertFalse(diff["lost"])
        self.assertEqual(diff["added_unsent"],[["101A",1]])
        self.assertEqual(diff["recovered"],[["101A",2]])
        with self.assertRaises(ValueError):
            comparison(t,["101A"],"x","y",C)

    def test_fewer_trips_can_increase_wait(self):
        t = {("101A","x"):obs({1:[1],2:[2]}), ("101A","y"):obs({2:[1,2]})}
        d = comparison(t,["101A"],"x","y",C)
        self.assertEqual((d["trips"]["total"],d["waiting"]["total"]),(1,-102))
        self.assertEqual((d["slot_saved_s"],d["handling_saved_s"]),(-100,-2))
        self.assertEqual(d["earlier_equal_later"],[0,0,2])
        self.assertFalse(d["no_delay_cost"])
        self.assertIsNone(comparison(t,["101A"],"y","x",C)["extra_ticket_hours_per_trip"])

    def test_difference_of_differences_not_overall(self):
        t = {("101A","V0"):obs({1:[1],2:[2]}), ("101A","G0"):obs({1:[1,2]}),
             ("101A","V1"):obs({2:[1,2]}), ("101A","G1"):obs({2:[1,2]})}
        self.assertEqual(interaction(t,["101A"],"VG")["trips"]["total"],-1)
        self.assertEqual(comparison(t,["101A"],"V0","G1",C)["trips"]["total"],1)

    def test_four_and_six_are_separate(self):
        keys = ["101A","101B"]
        t = {(k,a):obs({1:[1,2]}) for k in keys for a in ARMS}
        t["101A","F1"] = obs({1:[1]})
        r = gates(t,keys,keys,C)
        self.assertEqual(r["common"]["all"]["keys"], ["101B"])
        self.assertEqual(r["four"]["VG"]["all"]["keys"],keys)
        self.assertFalse(r["stable_joint_gain"])
        self.assertTrue(r["historical_gates"]["robust_wait"])
        self.assertFalse(r["historical_gates"]["positive_interaction"])

    def test_empty_intersection(self):
        keys = ["101A"]
        t = {(k,a):obs({1:[1]}) for k in keys for a in ARMS}
        self.assertFalse(common(t,keys,ARMS))
        r = gates(t,keys,keys,C)
        self.assertFalse(r["stable_joint_gain"])
        self.assertEqual(r["common"]["all"]["keys"],[])


if __name__ == "__main__":
    unittest.main()
