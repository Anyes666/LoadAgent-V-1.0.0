"""Isolated queue boundary check. Run python3 linyi_night_guard.py.
Synthetic. Not a dispatch simulation, shipment manifest or measured data.
Four pre-cleared jobs, each on a dedicated door with 2 forklifts, all ready
at 22:00. One team per job until loading ends. No further jobs. The guard is
an imposed remaining time to departure (40 min), not a new service contract.
"""
from itertools import permutations
from decimal import Decimal, ROUND_HALF_UP

LINES = ('兰州','哈尔滨','沈阳于洪','长春')
def simulate(order, n, teams):
    resources = [0] * teams
    rows = []
    for lane in order:
        start = min(resources)
        load_end = start + 30 + 30 * n
        resources[resources.index(start)] = load_end
        depart = load_end + 600
        fee_fen = int((Decimal(max(0,start - 1800)) * 12000 / 3600).quantize(1,rounding=ROUND_HALF_UP))
        rows.append((lane,start,load_end,depart,depart>2400,fee_fen))
    return rows

def test():
    for (units,teams),expected in {
        (29,2):(2400,0,0), (30,2):(2460,2,0), (39,2):(3000,2,0), (39,4):(1800,0,0)
    }.items():
        outcomes=set()
        for order in permutations(LINES):
            rows=simulate(order,units,teams)
            outcomes.add((max(r[3] for r in rows),sum(r[4] for r in rows),sum(r[5] for r in rows)))
        assert outcomes == {expected}
        print('units=%d teams=%d all 24 priorities: last departure +%d s, late jobs %d, wait fee %d fen' %
              (units,teams,*expected))
    print('96 synthetic schedules verified; no source system run or real shipment records used.')
if __name__ == '__main__':
    test()
