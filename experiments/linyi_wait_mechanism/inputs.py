"""Load the sealed panel, verify the source chain, and preserve controlled clocks in memory."""
from dataclasses import asdict
from pathlib import Path

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files
from experiments.linyi_six_recheck.inputs import pin as pin_six, frozen
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_six_recheck.review import validate as review_source
from experiments.linyi_floor_check.inputs import protected
from experiments.linyi_floor_check.review import _same_record

HERE = Path(__file__).resolve().parent
DESIGN = "6bdf7bbac3f7a8e343bb3e1219203ed983445e545af93b536d3129b790abb907"
PROTOCOL = "616d3d06200aa81a2da33206a74f65784af2972a6bee523db53d99c702dd35e7"


def pin():
    require(digest(HERE/"design.json") == DESIGN and digest(HERE/"protocol.md") == PROTOCOL, "plan mismatch")
    return read(HERE/"design.json")


def inputs(parameters, hashes):
    require(parameters == pin(), "unregistered settings")
    source = ROOT/parameters["source"]
    seal = ROOT/parameters["sealed"]
    for key, p in (("source", source), ("sealed", seal)):
        h = digest(p)
        require(parameters[key+"_sha256"] == h, "prior panel changed")
        hashes["fixed_"+key] = dict(reference=parameters[key], sha256=h, source="archived simulation")
    m, index = read(source), read(seal)
    folder = source.parent
    require(m["status"] == "SUCCESS" and m["exit_code"] == 0 and m["new_verified"] == m["archived_verified"] == 480
            and m["reference_checked"] and not index["stable_joint_gain"], "previous validation")
    require(all(digest(folder/file) == h for file,h in m["outputs"].items()), "source traces")
    require(all(digest(seal.parent/file) == h for file,h in index["files"].items()), "source report")
    require(m["source_hashes"] == files(folder/"source") and
            all(digest(ROOT/f) == h for f,h in m["source_hashes"].items()), "frozen policy drift")
    six = pin_six()
    require(m["parameters"] == six and parameters["source_design"] == six["version"] == index["version"]
            and parameters["checker"] == six["geometry"] == index["checker"]
            and parameters["rule"] == six["rules"] and all(parameters[k] == six[k] for k in ("clock","budget","solver")),
            "frozen parameters")
    originals = {}
    cases,clocks,_,screen,_,tags,budget = frozen(six, originals)
    require(originals == m["data_hash"] and parameters["budget"] == asdict(budget), "clock or demand drift")
    hashes.update(originals)
    stats = read(folder/"results.json")
    require(set(stats) == set(screen) == set(tags), "input keys")
    return cases, clocks, budget, stats, folder, m


def verify_reference(case, scans, key, arm, cfg, folder, stats, budget):
    clock = cfg["clock"]
    lo, hi = clock["windows"][key[-1]]
    events, records = read_trace(folder, key, arm, scans, clock["step"])
    original = review_source(case, scans, hi-lo+1, clock, arm, events, records, budget)
    require(_same_record(protected(original), stats[key][arm]), "source record drift")
    return events, records


def category(zero, one):
    if zero["full"] and one["full"]:
        if zero["trips"] > one["trips"]:
            return "saving"
        require(zero["trips"] == one["trips"], "unexpected extra trip in frozen G1")
        return "same_trips" if one["holds"] else "unchanged"
    require(not zero["full"], "unexpected missed service in frozen G1")
    return "restored" if one["full"] else "both_open"
