"""Resolve empty proposals in the frozen screen with a floor-footprint pigeonhole bound."""
import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
from .cohort import ROOT, TRUCKS, band, sha


def floor_certificate(hu, truck):
    sizes = {(h["l"],h["w"]) for h in hu}
    if len(sizes) != 1:
        return None
    possible_pair = any(lower is not upper and lower["can_stack"] and not lower["fragile"] and
                        min(lower["kg"],lower["max_top_load_kg"]) >= upper["kg"]
                        for lower in hu for upper in hu)
    if possible_pair:
        return None
    length,width = sizes.pop()
    cells = [int(truck[k]//(s*100)) for k,s in (("length_cm",length),("width_cm",width))]
    if len(hu) <= cells[0]*cells[1]:
        return None
    return dict(code="NO_STACK_PAIR_AND_FIXED_FLOOR_GRID",hu=len(hu),identical_footprints=True,
                feasible_support_pairs=0,floor_cells_xy=cells,max_floor_hu=cells[0]*cells[1])


def run(runpath,out):
    p = ROOT/"artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/inputs/21d.json"
    rows = json.loads(p.read_bytes(),parse_float=Decimal)
    screen_path = runpath/"raw/cohort/results.json"
    screen = json.loads(screen_path.read_bytes())
    assert sha(p.read_bytes()) == screen["source_sha256"][p.relative_to(ROOT).as_posix()]
    result = {}
    for group, data in screen["screening"].items():
        eligible = sorted([o for o in rows if band(len(o["hus"]))==group],
                          key=lambda o:sha(("R02-UNIT-SCREEN-v1|"+o["id"]).encode()))
        subset = eligible[:data["sample"]]
        assert sha(json.dumps([o["id"] for o in subset]).encode()) == data["selected_set_sha256"]
        for case, o in zip(data["cases"],subset):
            if case["pack"] != "empty":
                continue
            if o["kg"] > TRUCKS["6.8米"]["max_kg"]:
                reason = dict(code="WEIGHT_OVER",kg=str(o["kg"]),limit_kg=TRUCKS["6.8米"]["max_kg"])
            else:
                reason = floor_certificate(o["hus"], TRUCKS["6.8米"])
            result[f"{group}/{case['rank']}"] = reason or {"code":"UNRESOLVED"}
    dims = Counter(len({(h["l"],h["w"],h["h"]) for h in o["hus"]}) for o in rows)
    full = dict(archive_sha256=sha(p.read_bytes()),screen_sha256=sha(screen_path.read_bytes()),
                distinct_3d_sizes_per_ticket_histogram=dict(dims),
                distinct_stops_per_ticket_histogram=dict(Counter(len({h["unload_seq"] for h in o["hus"]}) for o in rows)),
                empty_proposal_proofs=result)
    out.mkdir(parents=True,exist_ok=False)
    (out/"results.json").write_text(json.dumps(full,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(full,ensure_ascii=False))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    run(a.run.resolve(),a.out.resolve())
