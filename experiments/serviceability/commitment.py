"""Exact, finite two-future booking example with explicit release and quote assumptions."""
import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from .independent_certificate import check_geometry


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT/"artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock"
LANE = "兰州"
SMALL, MEDIUM = "6.8米", "9.6米"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ticket(identity):
    return dict(id=identity,route=LANE,hus=[dict(id=f"{identity}-{i}",l=.90,w=.45,h=.38,kg=400,
                                                 can_stack=False,max_top_load_kg=0,unload_seq=1)
                                            for i in range(13)])


def certified_truckload(truck, tickets):
    # The longest column is loaded first. Rows are centred and no units are stacked.
    hu = [h for o in tickets for h in o["hus"]]
    columns = (len(hu)+3)//4
    placements = []
    for j in range(columns):
        column = hu[4*j:4*j+4]
        x = (truck["length_cm"]-90*columns)/2 + 90*(columns-1-j)
        for i, h in enumerate(column):
            placements.append(dict(cargo_id=h["id"],load_seq=1+len(placements), x=x,
                                   y=(truck["width_cm"]-45*len(column))/2+45*i,z=0,
                                   dim_x=90,dim_y=45,dim_z=38,orientation=0))
    return dict(truck=truck,orders=tickets,placements=placements,
                verdict=check_geometry(tickets,placements,truck))


def evaluate(config, prices, vehicle, future, due_first, certs):
    lead, per_hu, depart_delay = [config[k] for k in ("response_seconds","loading_seconds_per_hu","departure_seconds")]
    reveal, second_due = lead, 3*lead
    phases = []
    def dispatch(model, called, tickets):
        count = len(tickets)
        assert certs[model,str(count)]["verdict"]["status"] == "GEOMETRY_CERTIFIED"
        arrived = called+lead
        start = max(arrived, reveal if "U" in tickets else 0, phases[-1]["depart"] if phases else 0)
        loaded = start+30+13*count*per_hu
        waiting = max(0,start-arrived-config["free_seconds"])
        assert waiting == 0
        phases.append(dict(model=model,tickets=tickets,called=called,arrived=arrived,start=start,
                           load_end=loaded,depart=loaded+depart_delay,fare_cents=prices[model],wait_cents=0))

    if vehicle == "wait_until_reveal":
        dispatch(MEDIUM if future else SMALL,reveal,["K","U"] if future else ["K"])
    elif vehicle == SMALL and future:
        dispatch(SMALL,0,["K"])
        dispatch(SMALL,reveal,["U"])
    else:
        dispatch(vehicle,0,["K","U"] if future else ["K"])
    depart = {t:p["depart"] for p in phases for t in p["tickets"]}
    assert set(depart) == ({"K","U"} if future else {"K"})
    meets = depart["K"] <= due_first and ("U" not in depart or depart["U"] <= second_due)
    return dict(all_due_met=meets,cash_cents=sum(p["fare_cents"]+p["wait_cents"] for p in phases),
                depart=depart,trips=phases)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out",type=Path,required=True)
    out = ap.parse_args().out
    cfg_path = ARCHIVE/"factorial/1/control/world/config.json"
    input_path = ARCHIVE/"inputs/21d.json"
    cfg, source = [json.loads(p.read_bytes()) for p in (cfg_path,input_path)]
    support = Counter((h["l"],h["w"],h["h"],h["kg"]) for o in source for h in o["hus"])
    count = support[(.9,.45,.38,400)]
    assert count > 0
    prices = cfg["tariff"]["quotes_cents"][LANE]
    small_cap = cfg["truck_specs"][SMALL]["max_kg"]
    assert 5200 <= small_cap < 10400 <= cfg["truck_specs"][MEDIUM]["max_kg"]
    assert sorted(prices,key=prices.get)[:2] == [SMALL,MEDIUM]
    certs = {}
    for vehicle, truck in cfg["truck_specs"].items():
        for n in (1,2):
            certs[vehicle,str(n)] = certified_truckload(truck,[ticket(i) for i in ("K","U")[:n]])
    assert certs[SMALL,"2"]["verdict"]["status"] == "CAPACITY_INFEASIBLE"
    prefix = dict(known_orders=["K"],known_hu=13,first_ready=0,available_tariff_cents=prices,
                  dock="single",previously_locked=[],future_order_announced=False)
    tight, loose = 3300, 5100
    outcomes, stats = {}, {}
    for due in (tight,loose):
        matrix = {a:{str(f):evaluate(cfg,prices,a,f,due,certs) for f in (0,1)}
                  for a in [*prices,"wait_until_reveal"]}
        oracle = {f:min(a[f]["cash_cents"] for a in matrix.values() if a[f]["all_due_met"]) for f in ("0","1")}
        regrets = {a:max(v[f]["cash_cents"]-oracle[f] for f in ("0","1"))
                   for a,v in matrix.items() if all(v[f]["all_due_met"] for f in ("0","1"))}
        outcomes[str(due)] = matrix
        stats[str(due)] = dict(oracle_cents=oracle,robust_actions=list(regrets),max_regret_cents=regrets,
                               best_max_regret_cents=min(regrets.values()))
    expensive_no_arrival = prices[MEDIUM]-prices[SMALL]
    two_smalls_extra = 2*prices[SMALL]-prices[MEDIUM]
    assert min(expensive_no_arrival,two_smalls_extra) == stats[str(tight)]["best_max_regret_cents"]
    assert stats[str(loose)]["best_max_regret_cents"] == 0
    threshold = Fraction(expensive_no_arrival,prices[SMALL])
    conclusion = dict(synthetic=True,source_hashes={p.relative_to(ROOT).as_posix():digest(p.read_bytes())
                                                     for p in (cfg_path,input_path)},
                      matching_constructed_units=count,common_prefix=prefix,
                      prefix_sha256=digest(json.dumps(prefix,ensure_ascii=False,sort_keys=True).encode()),
                      reveal_s=1800,due_first_seconds=[tight,loose],due_second_s=5400,
                      controls="Locked noncancellable paid fare; empty early commitments cannot be dropped for free. One booking before opening the dock, one route, one dock, no earlier bookings. No dwell charges in the witnesses. No probability is fitted.",
                      expectation_threshold_future_probability=str(threshold),
                      optimal_randomized_fraction_small=str(threshold),
                      randomized_minimax_expected_regret_cents=str(threshold*two_smalls_extra),
                      summary=stats,trajectories=outcomes)
    out.mkdir(parents=True,exist_ok=False)
    for name,data in (("results.json",conclusion),("geometry.json",{f"{k[0]}/{k[1]}":v for k,v in certs.items()})):
        (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(stats,ensure_ascii=False))


if __name__=="__main__":
    main()
