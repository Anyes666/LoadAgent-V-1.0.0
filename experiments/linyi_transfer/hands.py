"""Hand-checkable examples, including an adverse continuation with the same known cargo."""
from experiments.linyi_early_dispatch.hands import example_inputs
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_rolling_v1.examples import fixtures, single_boxes
from experiments.linyi_rolling_v1.hands import _verify_oracle
from experiments.linyi_rolling_v1.oracle import solve
from experiments.linyi_rolling_v1.simulation import score
from .policy import ARMS
from .replay import one


def examples():
    rows = fixtures()
    rows.update(example_inputs())
    # A,B fit together, C,D conflict on width. Later heavy tickets cannot travel
    # with B or with one another. They can each go with C or D.
    catalog = [(39,12,30,5000), (39,12,30,6000), (36,13,30,4000), (39,12,30,7500)]
    a,b,c,e = catalog
    for n, extra in (("pair_quiet", []), ("pair_wave", [e,e])):
        rows[n] = single_boxes([a,b,c,c]+extra, 3, catalog), (3600,4200,4800,13500)+(18000,)*len(extra)
    saving = single_boxes([(60,w,30,1000) for w in (12,9,6,6,4)])
    saving.customers[3] = {next(iter(saving.customers[3])):2}
    saving.ledger[3] = tuple(2*n for n in saving.ledger[3])
    rows["pair_wait"] = saving, (0,)*5
    return rows


def _stable(value):
    if isinstance(value, dict):
        return {k:_stable(v) for k,v in value.items() if k not in ("ns","geometry_ns","timing")}
    if isinstance(value, list):
        return list(map(_stable, value))
    return value


def run(out, c, budget, cap):
    folder = out/"hands"
    (folder/"traces").mkdir(parents=True)
    scores, same, exact = {}, {}, {}
    for key, (case, scans) in examples().items():
        data = {arm:one(folder, key, arm, (case,scans,1), c, budget, cap) for arm in ARMS}
        refs = solve(case, scans, 1, c)
        _verify_oracle(case, scans, c, refs)
        exact[key] = refs
        row = scores[key] = {a:dict(score=score(s), unsent=s["unsent"], trips=s["trips"],
                                    first=events[1]["sent"], why=events[1]["exchange"]["reason"])
                             for a,(events,s) in data.items()}
        for arm in ARMS:
            v = row[arm]["score"]
            if v is not None:
                optimum = refs["expanded" if arm in ("G2","E2") else "restricted"]["score"]
                require(optimum is not None and v >= optimum, "online better than certified optimum")
        if key in ("pair_quiet", "pair_wave", "four", "five"):
            same[key] = {a:_stable(events[:2]) for a,(events,s) in data.items()}
    for k, other in (("pair_quiet","pair_wave"), ("four","five")):
        require(same[k] == same[other], "anticipation in same-prefix examples")
    quiet, wave = scores["pair_quiet"], scores["pair_wave"]
    for orig, alt in (("G1","G2"), ("E1","E2")):
        require(quiet[orig]["trips"] == 3 and quiet[alt]["trips"] == 2
                and quiet[alt]["first"] == [1,3] and quiet[alt]["why"] == "RESCUE"
                and not wave[orig]["unsent"] and wave[alt]["unsent"] == [6],
                "same-prefix swap counterexample")
        require(scores["extra_third"][alt]["first"] == [1,3,4]
                and scores["extra_third"][alt]["trips"] == 2
                and scores["pair_wait"][orig]["score"][1]-scores["pair_wait"][alt]["score"][1] == 30
                and scores["pair_wait"][alt]["why"] == "SAVE_WAIT", "exchange positive controls")
    require(scores["four"]["E1"]["trips"] == 2 and scores["five"]["E1"]["trips"] == 3
            and scores["one_later"]["R"]["first"] == [1] and not scores["one_later"]["E1"]["first"]
            and scores["q8_height"]["E2"]["unsent"] == [1], "timing and structural controls")
    write(folder/"scores.json", scores)
    write(folder/"oracles.json", exact)
    return dict(hand_cases=len(scores), offline=len(scores)*3, online=len(scores)*len(ARMS),
                same_prefix_pairs=2)
