"""Paired waiting time accounting uses synthetic calls and toy order sets only."""
from unittest import TestCase
from experiments.linyi_wait_mechanism.account import (
    compare_cut, difference, known_signals, pairs, profile_check, screen, window_account
)

CLOCK = dict(step=1000, gate=1, response=1, work=1, each=1)


def tick(s, data=(), held=(), budget=3, pending=0):
    return dict(slot=s,action="WAIT" if held else "SEND" if data else "EMPTY",
                head=(data or held or [None])[0],ready=1 if data or held else 0,pending=pending,
                budget=budget,certified=list(data or held),sent=list(data),layout=[0]*len(data),
                exit=1000*s+3+len(data))


def scenario():
    now = [tick(0,[1]),tick(1,[2]),tick(2,[3]),tick(3),tick(4)]
    wait = [tick(0,held=[1]),tick(1,[1,2]),tick(2,held=[3]),tick(3,[3]),tick(4)]
    return now,wait


class Accounting(TestCase):
    def test_closed_windows_and_shift(self):
        now,wait = scenario()
        first,second = window_account(now,wait,CLOCK).values()
        self.assertEqual((first["saved"],first["slot_extra"],first["handling_extra"]),(1,1000,2))
        self.assertEqual((first["rejoin"],second["rejoin"]),(1,3))
        self.assertEqual((second["saved"],second["extra"],second["extra_slot_causes"]),(0,1000,["EMPTY"]))

    def test_no_same_ticket_account_for_unequal_leftovers(self):
        now,wait = scenario()
        now[2] = tick(2,[3])
        wait[3] = tick(3,[3,4])
        last = window_account(now,wait,CLOCK)[2]
        self.assertEqual(last["sent_only_by_held"],[4])
        self.assertIsNone(last["saved"])
        self.assertIsNone(last["extra"])

    def test_ticket_reunion_does_not_restore_a_spent_vehicle(self):
        now = [tick(0,[1],budget=2),tick(1,[2],budget=1),tick(2,budget=0)]
        held = [tick(0,held=[1],budget=2),tick(1,[1,2],budget=2),tick(2,[3],budget=1)]
        now[2]["action"] = "NO_BUDGET"
        d = window_account(now,held,CLOCK)[0]
        self.assertEqual((d["rejoin"],d["budget_gap_at_rejoin"],d["first_resplit"]),(1,1,2))
        self.assertEqual(d["sent_only_by_held"],[3])
        self.assertIsNone(d["saved"])

    def test_early_unequal_set_is_not_silently_used(self):
        now,wait = scenario()
        wait[1] = tick(1,[1])
        with self.assertRaisesRegex(ValueError,"unequal delivered"):
            window_account(now,wait,CLOCK)

    def test_hidden_service_or_dock_violation(self):
        now,wait = scenario()
        self.assertFalse(difference(now,wait,CLOCK)["matched"])
        wait[1]["exit"] += 1
        with self.assertRaisesRegex(ValueError,"unaccounted"):
            difference(now,wait,CLOCK,service=False)
        with self.assertRaisesRegex(ValueError,"nonbinding"):
            window_account(now,wait,{**CLOCK,"step":400})

    def test_changed_later_hold_is_not_a_frozen_suffix(self):
        now,held = scenario()
        alt = [tick(0,[1]),tick(1,held=[2]),tick(2,[2,3]),tick(3),tick(4)]
        r = compare_cut(held,alt,0,CLOCK)
        self.assertEqual((r["new_waits"],r["removed_later"]),([1],[2]))
        with self.assertRaisesRegex(ValueError,"not paired"):
            compare_cut(held,now,1,CLOCK)


class Diagnostic(TestCase):
    def test_inputs_do_not_look_up_unknown_loads(self):
        floor = {(1,):600,(1,2):890}.__getitem__
        q = known_signals([1,2],[1],[1,2],[2],floor)
        self.assertEqual(q,dict(headroom=900,predicted_floor=890,growth=290,extra_tickets=1,clears_visible=1))
        for visible,future in [([1],[1,2]),([1,2],[2]),([1,2],[1,1,2])]:
            with self.assertRaisesRegex(ValueError,"visibility"):
                known_signals(visible,[1],future,[2],floor)

    def test_file_weight_and_no_self_pair(self):
        rows = [dict(key=k+"A",cut=t,saved=y,x=x) for k,t,y,x in [
            ("1",0,1,8),("1",2,1,4),("2",0,0,6),("3",0,1,7)]]
        self.assertEqual(pairs(rows,"x",weighted=False)["score"],round(2/3,8))
        self.assertEqual(pairs(rows,"x")["score"],0.75)
        self.assertEqual(pairs(rows,"x",same_slot=True)["score"],1.0)
        rows.append(dict(key="1A",cut=1,saved=0,x=0))
        self.assertEqual(pairs(rows,"x")["comparable"],4)

    def test_no_pairs_and_ties(self):
        a,b = [dict(key=k,cut=0,saved=v,x=1,unknown_pair=False)for k,v in [("1A",1),("2A",0)]]
        self.assertIsNone(pairs([a],"x")["score"])
        self.assertEqual(pairs([a,b],"x")["score"],0.5)
        self.assertFalse(profile_check([a,b],"x")["drop_ok"])
        self.assertFalse(screen([a,b],"x")["passed"])
        with self.assertRaisesRegex(ValueError,"separate registration"):
            pairs([a,dict(b,key="2B")],"x")
