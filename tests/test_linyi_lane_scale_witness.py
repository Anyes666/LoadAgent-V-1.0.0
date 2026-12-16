"""Artificial freight only. No file or business-data access."""
import unittest

from experiments.linyi_lane_scale.witness import SPAN, _axis, _repeat, _summary, _timed, _whole, _windows


class WitnessTests(unittest.TestCase):
    def test_strict_projection_at_divisible_boundary(self):
        self.assertEqual([_axis(x, 100, 4) for x in (19, 20, 21, 100)], [0, 0, 1, 4])
        self.assertEqual(_axis(42, 100, 0), 42)
        for a in range(1, 24):
            for b in range(1, 25-a):
                self.assertLessEqual(_axis(a, 24, 5) + _axis(b, 24, 5), 5)

    def test_replication_and_integer_rounding(self):
        self.assertEqual(_repeat([(5, 3), (10, 4)], 10), 23)
        self.assertEqual(_repeat([(10, 4)], 3), 0)
        self.assertEqual(_repeat([(10, 4), (5, 2)], 10), 25)
        self.assertEqual(_summary([99, 100, 101], 100)["remaining"], 2)

    def test_resource_inequalities(self):
        self.assertEqual(_whole([], 30, 10), (0, 1, 0))
        self.assertEqual(_whole([(7, 3, 0)], 2, 1), (4, 1, 0))
        self.assertEqual(_whole([(100000, 6, 1)]*3 + [(11, 1, 3)], 13, 3), (200003, 4, 1))
        self.assertEqual(_whole([(100000, 1, 6), (110000, 6, 1)], 6, 6), (110000, 4, 1))
        with self.assertRaises(ValueError):
            _whole([(1, 0, 2)], 2, 1)

    def test_time_cut_keeps_boundary_and_smaller_loads(self):
        truck = dict(mm=[17500, 2450, 3000], door_mm=[2400, 2900], payload_g=100)
        item = dict(netFreightFen=10, units=[dict(times={"load": 5}, grossG=1, mm=[800, 800, 300])])
        self.assertEqual(_timed([(0, item), (SPAN-10, item)], 0, truck, 27, 20), 20)
        self.assertEqual(_timed([(0, item), (SPAN-9, item)], 0, truck, 27, 20), 10)
        self.assertEqual(_timed([(0, item), (SPAN, dict(item, netFreightFen=19))],
                                0, truck, 27, 20), 19)

    def test_synthetic_clock_coverage(self):
        # The two scheduled calls cover the same 773 copies. Several scans
        # coincide, including the right boundary of the earlier call.
        truck = dict(door_mm=[2400, 2900], payload_g=40_000_000, cost_fen=823048)
        trucks = {length: dict(truck, mm=[length, 2450, 3000]) for length in (13000, 17500)}
        example = dict(netFreightFen=186500, units=[dict(mm=[2400, 1000, 500], grossG=6_000_000)])
        traffic = [(100646 + min(i, 154), example) for i in range(773)]
        old = [["STANDARD", "P", length, "L04-P01", 100646+i]
               for length, n in ((13000, 16), (17500, 155)) for i in range(n)]
        d = {"detail/windows": old}
        rem, screen, cuts = {"rows": []}, {"rows": []}, []
        for clock, times in (("FLEX", range(100646, 100692)), ("RESERVE", [100800, 187200])):
            for level, location in (("stop", "L04-P01"), ("lane", "L04")):
                screen["rows"].append(dict(level=level, location=location, pool="B", length=17500,
                                           clock=clock, remaining=len(times)))
            for i, time in enumerate(times):
                size = 773 if clock == "RESERVE" else 773-i
                for level, location in (("stop", "L04-P01"), ("lane", "L04")):
                    rem["rows"].append(dict(level=level, location=location, pool="B", length=17500,
                                            clock=clock, startS=time, stock=size*186500))
                cuts.append(dict(clock=clock, time=time, tickets=size, netCap=1119000,
                                 cases=size+1, tooBig=size-6, threshold=1123048,
                                 gap=4048, notExcluded=False))
        integer = dict(proofWindows=48, priorCount=96, tested=sum(r["cases"] for r in cuts), wholeRemaining=0)
        args = d, trucks, traffic, screen, rem, integer, cuts
        clocks, legacy, tightened = _windows(*args)
        self.assertEqual(clocks["RESERVE"]["gap"], 4048)
        self.assertEqual(legacy["remaining"], 0)
        self.assertEqual(tightened, legacy)
        cuts[-1]["netCap"] -= 1
        with self.assertRaisesRegex(ValueError, "whole-ticket"):
            _windows(*args)
        cuts[-1]["netCap"] += 1
        rem["rows"][0] = rem["rows"][1]
        with self.assertRaisesRegex(ValueError, "residual identity"):
            _windows(*args)


if __name__ == "__main__":
    unittest.main()
