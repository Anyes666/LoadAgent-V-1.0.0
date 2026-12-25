"""Blind one-pass evaluation of locked local methods; replay does not run a solver."""
import argparse
import csv
import gzip
import json
import subprocess
from contextlib import nullcontext
from dataclasses import asdict
from time import monotonic

from experiments.linyi_public_fifo.inputs import ROOT, digest, require, read
from experiments.linyi_public_fifo.run import now, write
from experiments.linyi_frontier.evidence import pin
from experiments.linyi_notice.replay import reference
from experiments.linyi_window_plan import run as previous
from experiments.linyi_tiling.corner import Runner
from . import reference as r, methods, judge, stats

CMD = "python -B -X utf8 -m experiments.dispatch_holdcheck.run"


def sources():
    s = {**previous.sources(), **r.sources()}
    for f in [*r.HERE.glob("*.py"), *(ROOT/"tests").glob("test_dispatch_holdcheck*.py")]:
        s[f.relative_to(ROOT).as_posix()] = digest(f)
    return s


def archive(cfg):
    path = ROOT/cfg["prior"]
    hashes = read(path)["files"]
    tables = []
    for name in ("双重守时逐批对照", "同口径逐批归因"):
        file = f"RUN_20261217_105139_frontier/tables/{name}.csv"
        require(digest(path.parent/file) == hashes[file], "old pilot table")
        with (path.parent/file).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        data = {(row["批次"], int(row["预告小时"])//4):row for row in rows}
        require(len(rows) == len(data) == 480, "old score table")
        tables.append(data)
    return tables


def pilot_check(key, plans, exits, tables):
    for h in range(6):
        a, b = (x[key, h] for x in tables)
        base = exits["R"]
        f, w, g = (plans[m+str(h)] for m in "FWG")
        fg = [i for i in sorted(base) if exits["F"+str(h)][i] > exits["G"+str(h)][i]]
        changes = "、".join(str(k) for k, end, choice, _ in g["changes"] if choice == "W")
        spans = "、".join(f"{k}至{end}" for k, end, *_ in f["changes"])
        require(len(base) == int(a["发出票数"]) == 60-int(b["未发票次"]) and
                g["trips"] == int(a["车次"]) == int(b["R车次"]) and
                changes == a["采用重排的起班"] and spans == b["H宽采纳段"] and
                f["saved_s"] == int(b["H宽少等秒"]) and w["saved_s"] == int(b["W少等秒"]) and
                g["saved_s"] == int(a["比原R少等总秒"]) and g["earlier"] == int(a["比原R早走票数"]) and
                g["saved_s"]-f["saved_s"] == int(a["比H宽少等总秒"]) and len(fg) == int(a["比H宽早走票数"]) and
                "、".join(map(str, fg)) == a["比H宽早走公开票号"], "pilot mismatch "+key+"/"+str(h))


def inputs(cfg, mode, after, base):
    if mode == "pilot":
        _, data, c, budget, _, _, refs, stamps = pin()
        ident = dict(prior=cfg["prior_sha256"], archived=stamps,
                     reference=digest(refs["R"].parent/"manifest.json"))
        return {k:data[k] for k in cfg["pilot"]}, c, budget, refs["R"], ident, archive(cfg), None
    pilot = r.recorded(after, "pilot", sources)
    require(pilot["pilot_checks"] == len(cfg["pilot"])*6, "pilot not completed")
    origin = r.recorded(base, "reference", r.sources)
    data, rows, stamps, budget, c = r.load()
    path = r.BASE/base
    old = read(path/"summary.json")
    require(origin["data_hash"] == stamps and rows == read(path/"roster.json") and set(old) == set(data)
            and c == origin["clock"] and origin["solver"] == asdict(budget), "incorrect parent")
    ident = dict(original=stamps, pilot=digest(r.BASE/after/"manifest.json"),
                 reference=digest(path/"manifest.json"))
    return data, c, budget, path, ident, None, old


def paired(exits, plans, meta, level, meters):
    untouched = not (meta["unknown"] or meta["fallback"] or
                     any(a["unknown"] or a["caps"] for a in meters.values()))
    trips = meta["trips"]
    missing = sorted(set(range(1, 61))-exits["R"].keys())
    require(missing == meta["left"] and set(exits) == set(stats.METHODS), "ticket ledger")
    ledger = {}
    for name, times in exits.items():
        require(times.keys() == exits["R"].keys(), "unsent mismatch")
        if name != "R":
            p = plans[name]
            require(trips == len(p["loads"]) == p["trips"] and
                    len(missing) == p["unsent"] and p["later"] == 0 and
                    p["saved_s"] == sum(exits["R"].values())-sum(times.values()), "trip match")
            if name.endswith("0"):
                require(times == exits["R"] and not p["changes"], "unannounced leak")
        ledger[name] = dict(trips=trips, unsent=len(missing), late=0, exit=times)
    return dict(level=level, clean=untouched, methods=ledger)


def summarize_batch(rec, meta, plans, meters, quota):
    methods = rec["methods"]
    base = methods["R"]["exit"]
    gains = {}
    for k, p in plans.items():
        gains[k] = dict(changes=p["changes"], saved_s=p["saved_s"], earlier=p["earlier"],
                        deltas={str(i):t-methods[k]["exit"][i] for i,t in sorted(base.items())
                                if t != methods[k]["exit"][i]})
    return dict(level=rec["level"], quota=quota, clean=rec["clean"], R=meta, meters=meters, gains=gains)


def decision(rows, cfg):
    report = {}
    for level in cfg["types"]:
        by_level = [a for a in rows if a["level"] == level]
        adverse = [a for a in by_level if not a["clean"] and a["panel"] == "all"
                   and a["pair"] in ("R_G", "F_G") and
                   (a["later_tickets"] or a["test_late"] or a["extra_unsent"] or a["added_trips"])]
        require(len(by_level) == 240, "panel completeness")
        focused = [a for a in by_level if a["h"] == cfg["primary_h"] and a["pair"] == cfg["primary_pair"]]
        require(len(focused) == 8, "primary missing")
        checks = {}
        for a in focused:
            checks[str(a["clean"])+"_"+a["panel"]] = dict(
                sufficient=a["both_complete_sources"] >= cfg["minimum"],
                positive=(a["mean_saved_seconds"] or 0) > 0, stable=a["loo_all_positive"])
        report[str(level)] = dict(no_added_harm=not adverse, checks=checks,
                                 passed=not adverse and all(all(v.values()) for v in checks.values()))
    return report


def readback(path, result=None):
    if result is not None:
        with path.open("xb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as f:
            f.write(json.dumps(result, separators=(",", ":")).encode("utf-8"))
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def execute(p, m, log, after, base, verify=False):
    cfg = r.design()
    mode = m["mode"]
    cases, c, budget, origin, ident, tables, previous_meta = inputs(cfg, mode, after, base)
    pilot = mode == "pilot"
    require(c["step"] == 14400 and cfg["h"] == list(methods.HORIZONS) == list(stats.HORIZONS)
            and cfg["cap"] == methods.F_CAP and cfg["minimum"] == stats.MIN_BOTH_SOURCES, "parameters")
    if verify:
        require(ident == m["data_hash"] and m["clock"] == c and m["solver"] == asdict(budget), "source drift")
    else:
        m.update(after=after, base=base, stage="scoring", data_hash=ident, clock=c, solver=asdict(budget))
        m["environment"]["java"] = subprocess.run(["java", "-version"], capture_output=True,
                                                   text=True, check=True).stderr.splitlines()[0]
        write(p/"manifest.json", m, "w")
        (p/"files").mkdir()
    start = monotonic()
    checks = 0

    def guard(request=False):
        nonlocal checks
        if not verify and (monotonic()-start >= cfg["study_seconds"] or now().isoformat() >= cfg["deadline"]):
            raise TimeoutError("evaluation cutoff")
        if request:
            require(checks < cfg["max_checks"], "W query ceiling")
            checks += 1

    panel, details = {}, {}
    with (nullcontext() if verify else Runner()) as worker:
        for j, (key, data) in enumerate(sorted(cases.items()), 1):
            guard()
            raw, queries, meta = r.reference(origin, key, data, c, budget, cfg["cap"])
            if not pilot:
                require(meta == previous_meta[key], "reference not reproduced")
            ref = reference(raw)
            obj = None if verify else methods.run_case(data, c, ref, queries, worker, budget, guard)
            result = readback(p/"files"/(key+".json.gz"), obj)
            exits = judge.validate(data, c, ref, queries, budget, result)
            plans = result["plans"]
            rec = paired(exits, plans, meta, len(data[0].kinds), result["meters"])
            if pilot:
                pilot_check(key, plans, exits, tables)
            else:
                require(rec["level"] in cfg["types"], "unregistered level")
            details[key] = summarize_batch(rec, meta, plans, result["meters"], data[0].count)
            panel[key] = rec
            log(f"{mode} {j}/{len(cases)} validated {key}")
    total = sum(x["meters"]["W"]["queries"] for x in details.values())
    require(0 <= total <= cfg["max_checks"] and (verify or checks == total), "global query accounting")
    require(set(panel) == set(cases) and len(list((p/"files").glob("*.json.gz"))) == len(cases), "lost case")
    artifacts = {"details":details}
    if not pilot:
        rows = stats.summarize(panel)
        artifacts.update(panels=rows, verdict=decision(rows, cfg))
    for name, value in artifacts.items():
        path = p/(name+".json")
        if verify:
            require(read(path) == value, "changed derived results "+name)
        else:
            write(path, value)
    counts = dict(batches=len(cases), w_checks=total, pilot_checks=6*len(panel) if pilot else 0)
    if verify:
        require(all(m[k] == v for k,v in counts.items()), "aggregate drift")
    else:
        guard()
        m.update(**counts, elapsed_sim_check_seconds=monotonic()-start)


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("mode", choices=["pilot","study"])
    a.add_argument("--after")
    a.add_argument("--base")
    a.add_argument("--verify")
    args = a.parse_args()
    if args.verify:
        require(not args.after and not args.base, "verify uses stored lineage")
        m = r.recorded(args.verify, args.mode, sources)
        execute(r.BASE/args.verify, m, print, m["after"], m["base"], True)
        print("Evidence replay passed")
    else:
        require((args.mode == "pilot" and not args.after and not args.base) or
                (args.mode == "study" and args.after and args.base), "expected pilot and R")
        label = CMD+" "+args.mode
        if args.after:
            label += " --after "+args.after+" --base "+args.base
        r.record(args.mode, label, sources, lambda p, m, log:execute(p, m, log, args.after, args.base))


if __name__ == "__main__":
    main()
