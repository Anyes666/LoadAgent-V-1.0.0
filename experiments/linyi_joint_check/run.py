"""Execute exactly the four registered rules, both clocks, all 40 files, in a new local batch."""
import gzip
import json
import platform
from pathlib import Path
import shutil
import sys

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import git, now, write, files
from .policy import simulate
from .review import review
from .source import HERE, DESIGN, PROTOCOL, prepare


def write_events(path, events):
    with path.open("xb") as out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0, compresslevel=5) as f:
            f.write(json.dumps(events, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def events_from(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def main():
    require(Path.cwd() == ROOT and len(sys.argv) == 1, "run at repository root without parameters")
    cfg = read(HERE/"design.json")
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_compare")
    parent = ROOT/"artifacts"/HERE.name
    out = parent/name
    idx = 1
    while out.exists():
        idx += 1
        out = parent/f"{name}_{idx:02d}"
    m = dict(run_id=out.name, started_at=start.isoformat(), status="PARTIAL", mode=cfg["mode"],
             git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), environment=dict(python=platform.python_version(),
             platform=platform.platform(), dependencies="Python stdlib, local Git"), data_hash={},
             algorithm_version=cfg["version"], strategy_id=cfg["arms"], strategy_version=cfg["version"],
             support_packer="OVGU-FIFO-1.0", parameters=cfg, config_hash=DESIGN, protocol_hash=PROTOCOL,
             business_rules=cfg["rules"], supply="source K one-use bookings; 1 dock; 1 truck per epoch",
             solver="no optimization solver, deterministic rule evaluation, no time cutoff", random_seed=None,
             command="python -B -S -X utf8 -m experiments.linyi_joint_check.run",cwd=str(ROOT),
             stage="snapshot",exit_code=None, verified_trajectories=0, formal_optimization=False,
             business_accepted=False, private_outputs="none, use pinned clocks in memory only")
    out.mkdir(parents=True)
    (out/"traces").mkdir()

    def log(s):
        print(s, flush=True)
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+s+"\n")

    def checkpoint(stage):
        m["stage"] = stage
        write(out/"manifest.json", m, "w")

    try:
        checkpoint("snapshot")
        log(out.name)
        old = ROOT/cfg["base"]/"manifest.json"
        require(digest(old) == cfg["base_hash"],"first stage reference")
        paths = [ROOT/p for p in read(old)["source_hashes"]] + [
            *HERE.glob("*.py"), HERE/"design.json", HERE/"protocol.md", ROOT/"tests/test_linyi_joint_check.py"]
        for f in paths:
            dest = out/"source"/f.relative_to(ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
        m["source_hashes"] = files(out/"source")
        checkpoint("inputs")
        cases,clocks,screen = prepare(cfg,m["data_hash"])
        write(out/"screen.json",screen)
        arms = cfg["arms"]
        require(arms == ["V0","V1","G0","G1"] and cfg["profiles"] == ["A","B"], "arm registry")
        log("Inputs verified. 40 files, 80 file-clock pairs, 37 known necessary-condition failures retained.")
        rows = {}
        for file_index, (file_id, case) in enumerate(sorted(cases.items())):
            for clock_index, label in enumerate(cfg["profiles"]):
                key = str(file_id)+label
                a,b = cfg["clock"]["windows"][label]
                rows[key] = {}
                offset = (file_index*2+clock_index)%4
                for arm in arms[offset:]+arms[:offset]:
                    checkpoint(key+" "+arm+" simulate")
                    events = simulate(arm,case,clocks[label],b-a+1,cfg["clock"])
                    target = out/"traces"/f"{key}_{arm}.json.gz"
                    write_events(target,events)
                    checkpoint(key+" "+arm+" verify")
                    disk = events_from(target)
                    require(events == disk, "trace roundtrip")
                    stats = review(case,clocks[label],b-a+1,cfg["clock"],arm,disk)
                    require(not (screen[key]["hard"] and stats["full"]), "violation of necessary condition")
                    if stats["full"]:
                        require(screen[key]["lower"] <= stats["trips"] <= min(case.count,screen[key]["slots"]),
                                "trip bounds")
                    rows[key][arm] = stats
                    with (out/"progress.jsonl").open("a", encoding="utf-8") as f:
                        f.write(json.dumps(dict(pair=key,arm=arm,summary=stats),ensure_ascii=False)+"\n")
                    m["verified_trajectories"] += 1
                require(set(rows[key]) == set(arms), "arm coverage")
            log(f"File {file_id} complete | {m['verified_trajectories']}/320 reviewed")
        require(set(rows) == set(screen) and m["verified_trajectories"] == 320, "balanced panel")
        write(out/"results.json",rows)
        checkpoint("integrity")
        require(all(digest(ROOT/path)==h for path,h in m["source_hashes"].items()),"source drift")
        require(all(digest(ROOT.parent/e["reference"])==e["sha256"] for e in m["data_hash"].values()
                    if "reference" in e),"input drift")
        m["ordered_completions"] = {arm:sum(r[arm]["full"] for r in rows.values()) for arm in arms}
        log("Paired traces closed, no enterprise operational or economic authorization.")
        m.update(stage="complete",status="SUCCESS",exit_code=0)
    except Exception as err:
        # Preserve non-identifying source line locations even for failed input reads.
        tb = err.__traceback__
        frames = []
        while tb:
            frames.append((Path(tb.tb_frame.f_code.co_filename).name,tb.tb_lineno))
            tb = tb.tb_next
        m.update(status="FAILED",exit_code=1,error=type(err).__name__,frames=frames,
                 missing="remaining unverified traces or final integrity checks from recorded stage")
        log(f"STOP {m['stage']} {m['error']} {frames}")
        return 1
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {f.relative_to(out).as_posix():digest(f) for f in sorted(out.rglob("*"))
                        if f.is_file() and f!=out/"manifest.json" and out/"source" not in f.parents}
        write(out/"manifest.json",m,"w")
    return 0


if __name__ == "__main__":
    sys.exit(main())
