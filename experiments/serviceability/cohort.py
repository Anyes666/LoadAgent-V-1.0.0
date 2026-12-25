"""Screen 96 stratified derived tickets and nine prespecified three-box variations."""
import argparse
from collections import Counter,defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

from .independent_certificate import check_geometry

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT/"warehouse_execution/competition_docks/economic_20h"
sys.path.insert(0,str(ENGINE))
from batch_pack import pack_orders
from constraints import ordered_check, Rejected
from fleet import TRUCKS
from loading_sequence import sequence


def sha(data):
    return hashlib.sha256(data).hexdigest()


def trial(row, truck):
    chosen, result = pack_orders([row],truck=truck)
    if chosen != [row["id"]]:
        return "empty", None
    units = {h["id"]:h for h in row["hus"]}
    try:
        result = sequence(result,units)
        ordered_check(result,units,truck)
    except Rejected as exc:
        return "production_reject", str(exc).split(":")[0]
    validation = check_geometry([row],result,truck)
    return "returned", validation["status"]


def band(n):
    if n <= 2:
        return str(n)
    return "3-4" if n<=4 else "5+"


def run(out, runpath):
    frozen = runpath/"inputs/cohort-design.json"
    source = ROOT/"artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/inputs/21d.json"
    stage = runpath/"simulation/probe-03"
    fixtures = stage/"inputs/orders.json"
    traces = stage/"raw/stage-results.json"
    truck = TRUCKS["6.8米"]
    strata = defaultdict(list)
    for o in json.loads(source.read_bytes()):
        strata[band(len(o["hus"]))].append(o)
    output = {}
    for stratum,population in sorted(strata.items()):
        ordered = sorted(population,key=lambda o:sha(("R02-UNIT-SCREEN-v1|"+o["id"]).encode()))
        selected = ordered[:24]
        assert len(selected)==24
        cases = []
        for rank,row in enumerate(selected,1):
            status,verdict = trial(row,truck)
            if status == "empty":
                verdict = check_geometry([row],None,truck)["status"]
            cases.append(dict(rank=rank,handling_units=len(row["hus"]),pack=status,certificate=verdict))
        output[stratum] = dict(population=len(population),sample=len(selected),cases=cases,
                               selected_set_sha256=sha(json.dumps([o["id"] for o in selected]).encode()),
                               counts=dict(Counter(c["pack"]+"/"+str(c["certificate"]) for c in cases)))
    template = json.loads(fixtures.read_bytes())["miss"][0]
    witness = json.loads(traces.read_bytes())["packing"]["miss"]["witness"]["placements"]
    variations=[]
    for delta in (-5,0,5):
        for height in (40,50,60):
            row,positions=deepcopy(template),deepcopy(witness)
            for h in row["hus"]:
                h["l"]=(round(h["l"]*100)+delta)/100
                h["h"]=height/100
            row["m3"]=sum(h["l"]*h["w"]*h["h"] for h in row["hus"])
            for p in positions:
                p["dim_x"]+=delta
                p["dim_z"]=height
                # The next two boxes begin 1 cm behind the first box. Keep that clearance.
                if p["cargo_id"] != row["hus"][0]["id"]:
                    p["x"]+=delta
            status,verdict=trial(row,truck)
            checked=check_geometry([row],positions,truck)
            checked_native="PASS"
            try:
                ordered_check(positions,{h["id"]:h for h in row["hus"]},truck)
            except Rejected as exc:
                checked_native=str(exc)
            variations.append(dict(length_delta_cm=delta,height_cm=height,pack=status,returned_certificate=verdict,
                                   supplied_certificate=checked["status"],native_ordered=checked_native,
                                   research_orders=[row],supplied_placements=positions))
    output=dict(screening=output,three_box_perturbations=variations,
                source_sha256={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in
                               (source,fixtures,traces,frozen,ENGINE/"batch_pack.py",ENGINE/"constraints.py",
                                ENGINE/"loading_sequence.py",ENGINE/"fleet.py",Path(__file__).with_name("independent_certificate.py"))})
    out.mkdir(parents=True,exist_ok=False)
    (out/"results.json").write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print([(k,v["counts"]) for k,v in output["screening"].items()])
    print(Counter((v["pack"],v["supplied_certificate"],v["native_ordered"]) for v in variations))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    run(a.out.resolve(),a.run.resolve())
