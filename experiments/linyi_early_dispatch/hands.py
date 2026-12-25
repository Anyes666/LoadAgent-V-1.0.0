"""Precomputed expectations for synthetic examples. No empirical panel data."""
from copy import deepcopy

from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_rolling_v1.examples import fixtures, single_boxes
from experiments.linyi_rolling_v1.hands import _verify_oracle
from experiments.linyi_rolling_v1.oracle import solve
from experiments.linyi_rolling_v1.simulation import score
from .replay import one

FIRST = (3600, 4200, 13500)
# (G1 trips, E1 trips, E1 incomplete tickets, E1 reason at 04:00)
EXPECTED = {
    "quiet": (2, 2, [], "EARLY"),
    "four": (2, 2, [], "EARLY"),
    "five": (2, 3, [], "EARLY"),
    "quota": (2, 2, [4], "EARLY"),
    "third": (2, 3, [], "EARLY"),
    "late": (3, 3, [], "EARLY"),
    "weight": (2, 2, [], "EARLY"),
    "partial": (2, 2, [], "INCOMPLETE"),
    "one_later": (2, 2, [], "LATER"),
    "q3_thin": (1, 1, [], "NO_BOUND"),
    "q3_wide": (2, 2, [], "NO_BOUND"),
    "q8_empty": (0, 0, [], "NO_PERMIT"),
}


def example_inputs():
    def box(width):
        return (60, width, 30, 1000)

    def packs(widths, quota=3):
        return single_boxes(tuple(map(box, widths)), quota, tuple(map(box, (16, 12, 9, 4, 5))))

    first, four, five = (16, 12, 9), (16, 12, 9, 4), (16, 12, 9, 5)
    paired = packs((16, 6, 9))
    half = paired.customers[2].copy()
    index = next(iter(half))
    paired.customers[2][index] = 2
    paired.ledger[2] = tuple(n*2 for n in paired.ledger[2])
    rows = {
        "quiet": (packs(first), FIRST),
        "four": (packs(four), FIRST + (18000,)),
        "five": (packs(five), FIRST + (18000,)),
        "quota": (packs(five, 2), FIRST + (18000,)),
        "third": (packs(five), FIRST + (32400,)),
        "late": (packs(five), FIRST + (46800,)),
        "weight": (single_boxes([(10, 10, 20, w) for w in (7000, 6000, 5000)]), FIRST),
        "partial": (packs((12, 15, 11)), FIRST),
        "one_later": (paired, FIRST),
    }
    old = fixtures()
    rows.update({k:old[k] for k in ("q3_thin","q3_wide","q8_empty")})
    return rows


def strip_time(e):
    result = deepcopy(e)
    for k in ("timing","ns"):
        result.pop(k)
    for row in [result["meter"], *result["phase_counts"].values()]:
        row.pop("geometry_ns", None)
    return result


def run(out, clock, budget, cap, log):
    proof = out/"examples"
    proof.mkdir()
    (out/"traces").mkdir()
    scores, prefixes = {}, {}
    for key, (case, scans) in example_inputs().items():
        rows, results = {}, {}
        for arm in ("G1","E1"):
            rows[arm], results[arm] = one(out, key, arm, (case, scans, 1), clock, budget, cap, None)
        # All future input stays outside the online mechanism.
        refs = solve(case, scans, 1, clock)
        _verify_oracle(case, scans, clock, refs)
        for arm in ("G1","E1"):
            value = score(results[arm])
            if value is not None:
                require(value >= refs["restricted"]["score"], "outperformed proven feasible optimum")
        a, b = results["G1"], results["E1"]
        require(not a["unsent"] and (a["trips"],b["trips"],b["unsent"],rows["E1"][1]["why"])
                == EXPECTED[key], "hand answer "+key)
        if key in ("quiet","four","five","quota","third","late"):
            plans = rows["E1"][1]["paths"]
            require(plans["early"] == dict(loads=[[1],[2,3]], exits=[16690,31120], left=[])
                    and plans["hold"] == dict(loads=[[1,3],[2]], exits=[31120,45490], left=[]),
                    "hand plans or seconds")
        if key == "four":
            require(rows["E1"][2]["sent"] == [2,3,4] and b["waits"][2]-a["waits"][2] == 30,
                    "new arrival affects one ticket")
        if key == "five":
            require(rows["E1"][2]["sent"] == [2,3] and rows["E1"][3]["sent"] == [4]
                    and rows["G1"][3]["sent"] == [2,4], "one width boundary")
        prefixes[key] = {arm:[strip_time(e) for e in r[:2]] for arm,r in rows.items()}
        scores[key] = dict(reason=rows["E1"][1]["why"],
                           G1=score(a), E1=score(b), unsent=b["unsent"], actual_trips=[a["trips"],b["trips"]],
                           known_future={mode:ref["score"] for mode,ref in refs.items()})
        write(proof/(key+".json"), dict(artificial=True, vehicle=case.vehicle, quota=case.count,
              kinds=case.kinds, customers=case.customers, ledger=case.ledger, registrations=scans,
              scores=scores[key], oracle=refs))
        log("Verified synthetic "+key+" | "+rows["E1"][1]["why"])
    for key in ("four","five","third","late"):
        require(prefixes["quiet"] == prefixes[key], "look-ahead in visible history")
    require(prefixes["q3_thin"] == prefixes["q3_wide"], "previous identical-prefix example")
    require(len(scores)==len(EXPECTED)==12, "example coverage")
    answer = dict(cases=len(scores), traces=2*len(scores), oracle_scores=3*len(scores),
                  prefix_groups=2, all_artificial=True, results=scores)
    write(out/"summary.json", answer)
    return answer
