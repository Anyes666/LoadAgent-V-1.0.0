"""Fixed, fully artificial small examples. No fitted parameters, no real scans."""
from math import prod

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle

TRUCK = Vehicle(60, 25, 30, 1259500)
FOUR = 4*3600


def single_boxes(specs, quota=3, catalog=()):
    """One whole ticket per box. Length, width, height, unscaled mass, optional bearing."""
    kinds, demand, totals = {}, {}, {}

    def register(spec):
        length, width, height, mass, *extra = spec
        box = Kind(length, width, height, mass*100, 0, extra[0] if extra else 0)
        if box not in kinds.values():
            kinds[len(kinds)+1] = box
        return next(k for k, value in kinds.items() if value == box)

    for spec in catalog:
        register(spec)
    for i, spec in enumerate(specs, 1):
        n = register(spec)
        demand[i] = {n: 1}
        totals[i] = (1, kinds[n].mass100, prod(kinds[n][:3]))
    return Case(TRUCK, quota, kinds, demand, totals)


def fixtures():
    a, b = (39, 12, 30, 5000), (36, 13, 30, 5000)
    q1 = (3600, 4200, 4800, 13500)
    q2 = (3600, 12900, 13200, 13500)
    t, thin, wide = (60, 10, 30, 1000), (60, 1, 30, 1000), (60, 15, 30, 1000)
    common_types = (t, thin, wide)
    sq = (30, 25, 30, 1000)
    wave = (60, 12, 30, 1000)
    stack = (40, 25, 15, 1000, 10**7)

    def small(*mass):
        return [(10, 10, 20, x) for x in mass]

    return {
        "q1_loading": (single_boxes((a, a, b, b)), q1),
        "q1_quota": (single_boxes((a, a, b, b), 2), q1),
        "q2_joint": (single_boxes((a, a, b, b)), q2),
        "q3_thin": (single_boxes((t, t, thin), 2, common_types), (3600, 13500, 18000)),
        "q3_wide": (single_boxes((t, t, wide), 2, common_types), (3600, 13500, 18000)),
        "q4_quota": (single_boxes(small(5000, 7000, 7000), 2), (3600, 12900, 13500)),
        "q4_free": (single_boxes(small(5000, 7000, 7000)), (3600, 12900, 13500)),
        "q5_unlock": (single_boxes(small(2000, 8000, 2000, 2000, 2000), 2),
                      (3600, 4200, 12900, 13200, 13500)),
        "q6_merge": (single_boxes((sq, sq), 2), (3600, 13500)),
        "q6_conflict": (single_boxes((sq, (50, 15, 30, 1000)), 2), (3600, 13500)),
        "q7_wave": (single_boxes((wave, wave), 2), (13500, 27900)),
        "q8_stack": (single_boxes((stack, stack), 1), (0, 0)),
        "q8_height": (single_boxes([(1, 1, 31, 10)], 1), (0,)),
        "q8_empty": (single_boxes([], 0), ()),
        # First two choices both leave three width-10 boxes. A third legal
        # selection [1,3,4] leaves [2,5,6] exactly as wide as the vehicle.
        "extra_third": (single_boxes([(60, w, 30, 4000) for w in (5, 5, 10, 10, 10, 10)]),
                        (1800, 2400, 3000, 3600, 4200, 4800)),
        # Physical optimum may idle at 04:00, but no unready known ticket exists.
        "extra_idle": (single_boxes((sq, sq), 2), (3600, 18000)),
    }
