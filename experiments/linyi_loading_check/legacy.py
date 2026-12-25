"""Read-only replay of old geometry requests. Never change or reselect a trip."""
from collections import Counter
from dataclasses import asdict
import json
import platform
import shutil
import sys
import traceback
from types import FunctionType

import ortools

from experiments.linyi_floor_check.inputs import trace, protected
from experiments.linyi_floor_check.review import review, _same_record
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_public_fifo.verify import reproduce
from .checker import Budget
from .integration import trial, validate
from .panel import HERE, load

SOURCE = "artifacts/linyi_loading_check/RUN_20261217_013514_recheck"
PIN = "2712a48c56dd458ef945f1f9ebebb684194851d22bdcfca8cbfd6fc5c5c31550"
COMMAND = "python -B -X utf8 -m experiments.linyi_loading_check.legacy"
PLAN = dict(mode="fixed candidate replay and repeatability; no schedule generation",
            target="every distinct unresolved candidate from the archived 472B G1 trace, in first-seen order",
            known=7, additional=9, occurrences=17, unique=16, old_unique_queries=282,
            repeat="exact results for 88 fixed lists and all 208 new G1 lists; ignore only elapsed ns",
            stopping="once, no retuning, keep all statuses")


def lines(file):
    return [json.loads(s) for s in file.read_text(encoding="utf-8").splitlines()]


def original_candidates(case, scans, clock, events):
    answers = {}

    def capture(instance, seq):
        require(instance is case and tuple(seq) not in answers, "unexpected legacy query")
        answer = reproduce(instance, seq)
        answers[tuple(seq)] = answer[0]
        return answer

    # Replay only the frozen independent reviewer. No call to a dispatch strategy.
    audit = FunctionType(review.__code__, {**review.__globals__, "reproduce": capture})
    stats = protected(audit(case, scans, 3, clock, "G1", events))
    calls = sum(e[k].get("UNRESOLVED", 0) for e in events for k in ("rejected", "forecast_rejections"))
    unknowns = [seq for seq, status in answers.items() if status == "UNRESOLVED"]
    require((len(answers), calls, len(unknowns)) ==
            (PLAN["old_unique_queries"], PLAN["occurrences"], PLAN["unique"]), "legacy targets")
    return stats, dict(Counter(answers.values())), unknowns


def main():
    require(type(ROOT).cwd() == ROOT and len(sys.argv) == 1, "root without arguments")
    start = now()
    source = ROOT/SOURCE
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_legacy")
    out = source.parent/tag
    serial = 1
    while out.exists():
        serial += 1
        out = source.parent/f"{tag}_{serial:02d}"
    out.mkdir(parents=True)
    cfg = read(HERE/"design.json")
    budget = Budget(**cfg["budget"])
    m = dict(run_id=out.name, started_at=start.isoformat(), mode=PLAN["mode"], git_commit=git("rev-parse", "HEAD"),
             git_branch=git("branch", "--show-current"), git_dirty=bool(git("status", "--porcelain")),
             command=COMMAND, cwd=str(ROOT), algorithm_version=cfg["version"], strategy_id="G1 archived requests",
             parameters=dict(audit=PLAN, check=cfg), data_hash={"v2": dict(reference=SOURCE+"/manifest.json", sha256=PIN)},
             protocol_hash=digest(HERE/"protocol.md"), config_hash=digest(HERE/"design.json"),
             audit_code_hash=digest(HERE/"legacy.py"), business_rules="frozen two-layer research checks",
             random_seed=budget.seed, solver=dict(name="CP-SAT feasibility", workers=1, **asdict(budget)),
             environment=dict(os=platform.platform(), python=platform.python_version(), ortools=ortools.__version__),
             status="PARTIAL", stage="snapshot", exit_code=None, formal_optimization=False,
             business_accepted=False, enterprise_or_live_changes=False)
    print(out.name, flush=True)
    write(out/"manifest.json", m)
    try:
        require(digest(source/"manifest.json") == PIN, "source manifest")
        v = read(source/"manifest.json")
        require(v["environment"] == m["environment"] and v["parameters"] == cfg and v["exit_code"] == 0 and
                files(source/"source") == v["source_hashes"] and
                all(digest(source/p) == h for p, h in v["outputs"].items()), "V2 outputs or environment changed")
        for path in list(v["source_hashes"]) + [(HERE/"legacy.py").relative_to(ROOT).as_posix()]:
            dst = out/"source"/path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/path, dst)
        m["source_hashes"] = files(out/"source")
        require(all(m["source_hashes"][p] == h for p, h in v["source_hashes"].items()), "changed check program")
        m["stage"] = "coverage"
        cases, clocks, old, _ = load(cfg, m["data_hash"])
        g1 = read(source/"integration.json")
        case, scans, clock = cases[472], clocks["B"], old["clock"]
        previous = trace((ROOT/cfg["base"]).parent, old, "472B", "G1")
        before, summary, keys = original_candidates(case, scans, clock, previous)
        require(before == g1["before"], "legacy dispatch mismatch")
        require(validate(case, scans, 3, clock, g1["events"], g1["candidates"], budget) == g1["stats"],
                "V2 event review")
        fixed = lines(source/"fixed.jsonl")
        first = ROOT/cfg["development"][0]["path"]
        earlier = read(first.parent/"integration.json")
        known = {tuple(row["tickets"]) for row in fixed if row["key"][:3] == "472"}
        known.update(tuple(row["tickets"]) for trip in (earlier, g1) for row in trip["candidates"])
        require(len(known.intersection(keys)) == PLAN["known"] and
                len(set(keys)-known) == PLAN["additional"], "overlap accounting")
        require(len(fixed) == 88 and len(g1["candidates"]) == 208, "repeat coverage")
        m.update(stage="legacy requests", old_unique=summary)
        write(out/"manifest.json", m, "w")
        counts = Counter()
        with (out/"legacy.jsonl").open("x", encoding="utf-8", newline="\n") as f:
            for seq in keys:
                tag = "PREVIOUSLY_CHECKED" if seq in known else "ADDITIONAL"
                row = dict(coverage=tag, **trial(case, list(seq), budget))
                f.write(json.dumps(row)+"\n")
                f.flush()
                counts[tag, row["result"]["verdict"]] += 1
                print(tag, seq, row["result"]["verdict"], flush=True)
        m["counts"] = {name: dict((st, n) for (k, st), n in counts.items() if k == name)
                       for name in ("PREVIOUSLY_CHECKED", "ADDITIONAL")}
        m["stage"] = "repeat positions and verdicts"
        write(out/"manifest.json", m, "w")
        with (out/"repeat.jsonl").open("x", encoding="utf-8", newline="\n") as f:
            for group, records in (("fixed", fixed), ("G1", g1["candidates"])):
                for i, original in enumerate(records, 1):
                    k = int(original.get("key", "472B")[:3])
                    row = trial(cases[k], original["tickets"], budget)
                    same = _same_record(original["result"], row["result"])
                    f.write(json.dumps(dict(group=group, index=i, identical=same, **row))+"\n")
                    f.flush()
                    require(same, "repeat mismatch")
        require(all(digest(ROOT/p) == h for p, h in m["source_hashes"].items()), "source drift")
        m.update(status="SUCCESS", stage="verified", exit_code=0, repeated_identically=[88, 208])
        print(m["counts"], m["repeated_identically"])
    except BaseException as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__,
                 missing="unwritten rows or final validation",
                 trace=[(type(ROOT)(e.filename).name, e.lineno) for e in traceback.extract_tb(exc.__traceback__)])
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.name: digest(p) for p in out.iterdir() if p.is_file() and p.name != "manifest.json"}
        write(out/"manifest.json", m, "w")


if __name__ == "__main__":
    main()
