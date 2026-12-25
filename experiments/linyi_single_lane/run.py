"""Run from the workbench root. Always create a new, locally controlled batch."""
from datetime import datetime, timedelta, timezone
import json
import platform
import shutil
import subprocess
import traceback

from .source import HERE, PRIVATE, ROOT, join, check, sha, read
from .analysis import work, save


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def git(*args):
    return subprocess.check_output(["git","--no-optional-locks",*args],cwd=ROOT).decode("utf-8","replace").strip()


def hashes(folder):
    return {p.relative_to(folder).as_posix():sha(p) for p in folder.rglob("*") if p.is_file()}


def main():
    check(ROOT == HERE.parents[1] and ROOT == type(ROOT).cwd(), "run at repository root")
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_diagnostic")
    out = ROOT/"artifacts"/"linyi_single_lane"/name
    private = PRIVATE/"LoadAgent_单点研究可行性_DEV"/name
    config = read(HERE/"design.json")
    m = dict(run_id=name,started_at=start.isoformat(),mode=config["mode"],git_commit=git("rev-parse","HEAD"),
             git_dirty=bool(git("status","--porcelain")),git_branch=git("branch","--show-current"),
             data_hash={},config_hash=sha(HERE/"design.json"),algorithm_version=config["version"],
             strategy_id=config["strategy"],business_rules="SL1 single layer FIFO, LY-SVC rate proxies",
             fleet="two inherited contracts per length, 48h after exit",random_seed=None,
             solver="none, deterministic checks only",command="python -B -S -X utf8 -m experiments.linyi_single_lane.run",
             cwd=str(ROOT), environment=dict(python=platform.python_version(),os=platform.platform(),deps="stdlib"),
             private_output=private.relative_to(ROOT.parent).as_posix(),stage="snapshot",status="PARTIAL",exit_code=None)
    out.mkdir(parents=True)
    def note(msg):
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(f"{now().isoformat()} {msg}\n")
        print(msg,flush=True)

    def checkpoint():
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

    created = False
    try:
        note(name)
        checkpoint()
        private.mkdir(parents=True)
        created = True
        source = out/"source"
        for p in [*HERE.glob("*.py"), HERE/"design.json",HERE/"protocol.md", ROOT/"tests/test_linyi_single_lane.py",
                  ROOT/"experiments/linyi_service/strip.py", ROOT/"experiments/linyi_continuous/economics.py",
                  ROOT/"experiments/linyi_service/__init__.py", ROOT/"experiments/linyi_continuous/__init__.py",
                  ROOT/"experiments/__init__.py"]:
            if p == ROOT/"experiments/__init__.py" and not p.exists():
                continue
            dst = source/p.relative_to(ROOT)
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(p,dst)
        m["source_hashes"] = hashes(source)
        m["stage"] = "source join"
        checkpoint()
        rows, shapes, spec, history = join(config,m["data_hash"])
        save(out/"settings.json",spec)
        note("R32, V2.1, F01-F08 fingerprints, row identity and all input totals checked")
        m["stage"] = "bounds and replay"
        checkpoint()
        work(rows,shapes,spec,history,config,out,private,note)
        m["stage"] = "source integrity"
        check(all(sha(ROOT/p) == h for p,h in m["source_hashes"].items()),"changed source")
        m.update(status="SUCCESS", exit_code=0, stage="completed")
        note("diagnostic completed, no release or optimization")
    except Exception as exc:
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,missing="subsequent stages")
        note("failed at "+m["stage"]+" "+type(exc).__name__)
        if created:
            (private/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(),private_hashes=hashes(private) if created else {},
                 outputs={p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!="manifest.json"})
        checkpoint()


if __name__ == "__main__":
    main()
