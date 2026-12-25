"""Run stage one only. Every execution writes a fresh local batch and a separate clock ledger."""
from datetime import datetime, timedelta, timezone
import json
import platform
import shutil
import subprocess
import sys
import traceback

from .fifo import audit_customers, replay
from .inputs import ROOT, HERE, digest, load, read, require
from .verify import verify_negative, verify_replay

COMMAND = "python -B -S -X utf8 -m experiments.linyi_public_fifo.run"
DESIGN = "462d5e0631fab009b35e23ef1f43c3c940a41d32dc7a22d583f47adda2d42be4"
PROTOCOL = "d2f7f54efcf0ff588725ad600909ec447f85edf8735b894eeee90d7033f5c2b1"


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT).decode("utf-8").strip()


def write(p, data, mode="x"):
    with p.open(mode, encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def files(folder):
    return {p.relative_to(folder).as_posix(): digest(p) for p in sorted(folder.rglob("*")) if p.is_file()}


def main():
    require(ROOT == type(ROOT).cwd() and len(sys.argv) == 1, "run at root without arguments")
    start = now()
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_fifo")
    base = ROOT / "artifacts" / HERE.name
    controlled = ROOT.parent / "企业数据" / "LoadAgent_单专线科研场景_DEV"
    require(controlled.resolve().is_relative_to((ROOT.parent / "企业数据").resolve()), "controlled output")
    name, serial = tag, 1
    while (base / name).exists() or (controlled / name).exists():
        serial += 1
        name = f"{tag}_{serial:02d}"
    out, vault = base / name, controlled / name
    cfg = read(HERE / "design.json")
    m = dict(run_id=name, started_at=start.isoformat(), mode=cfg["scope"], git_commit=git("rev-parse", "HEAD"),
             git_dirty=bool(git("status", "--porcelain")), git_branch=git("branch", "--show-current"),
             config_hash=digest(HERE / "design.json"), data_hash={}, parameters=cfg, algorithm_version=cfg["version"],
             strategy_id=cfg["method"], strategy_version=cfg["version"], business_rules=cfg["rules"],
             supply="One dock. Same vehicle, one use per call, file K. Independent A and B. No returns.",
             random_seed=None, solver="none, fixed integer scan, deterministic, no sampling or time cutoff",
             command=COMMAND, cwd=str(ROOT), environment=dict(os=platform.platform(), python=platform.python_version(),
             dependencies="Python standard library and local Git"), private_output=vault.relative_to(ROOT.parent).as_posix(),
             status="PARTIAL", stage="snapshot", exit_code=None, formal_optimization=False, economic_evaluation=False)
    out.mkdir(parents=True)
    made = False

    def log(line):
        with (out / "run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+line+"\n")
        print(line, flush=True)

    def mark(stage):
        m["stage"] = stage
        write(out / "manifest.json", m, "w")

    try:
        log(name)
        mark("snapshot")
        vault.mkdir(parents=True)
        made = True
        require(m["config_hash"] == DESIGN and digest(HERE / "protocol.md") == PROTOCOL, "frozen protocol")
        paths = [*HERE.glob("*.py"), HERE / "design.json", HERE / "protocol.md", ROOT / "tests/test_linyi_public_fifo.py"]
        for p in paths:
            dst = out / "source" / p.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dst)
        m["source_hashes"] = files(out / "source")
        mark("input verification")
        cases, times = load(cfg, m["data_hash"])
        pos, neg = cases["dispatch"], cases["audit_only"]
        require((pos.count, neg.count) == (14, 43), "vehicle metadata")
        log("662 registration times matched. Public manifests: 381 and 366, 60 orders / 400 boxes each.")
        summary = {"381": {}}
        for label, (a, b) in cfg["clock"]["windows"].items():
            mark("381 " + label + " single FIFO trace")
            trace = replay(pos, times[label], b-a+1, cfg["clock"])
            target = vault / (label + ".json")
            write(target, trace)
            mark("381 " + label + " independent checks")
            stats = verify_replay(pos, times[label], b-a+1, cfg["clock"], read(target))
            summary["381"][label] = stats
            log(f"381 {label}: {stats['trips']} trips, {stats['on_time']} on time, {len(stats['unsent'])} unsent.")
        mark("366 all individual orders")
        audit = audit_customers(neg)
        write(out / "366.json", audit)
        summary["366"] = verify_negative(neg, read(out / "366.json"), cfg["expected_negative_control"])
        log("366: " + json.dumps(summary["366"]["status_counts"], sort_keys=True))
        summary["stage1_met"] = any(r["full"] for r in summary["381"].values())
        write(out / "summary.json", summary)
        mark("integrity")
        require(all(digest(ROOT / p) == h for p, h in m["source_hashes"].items()), "source changed")
        require(all(digest(ROOT.parent / e["reference"]) == e["sha256"]
                    for e in m["data_hash"].values() if "reference" in e), "input changed")
        m.update(status="SUCCESS", stage="complete", exit_code=0, stage1_met=summary["stage1_met"])
        log(f"Technical verification complete. Stage 1 met: {summary['stage1_met']}. No operational release.")
    except Exception as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__, missing="unfinished items from current stage")
        log("Stopped at " + m["stage"] + ": " + type(exc).__name__)
        if made:
            (vault / "failure.log").write_text(traceback.format_exc(), encoding="utf-8")
        return 1
    finally:
        m.update(finished_at=now().isoformat(), private_hashes=files(vault) if made else {},
                 outputs={p.name: digest(p) for p in out.iterdir() if p.is_file() and p.name != "manifest.json"})
        write(out / "manifest.json", m, "w")
    return 0


if __name__ == "__main__":
    sys.exit(main())
