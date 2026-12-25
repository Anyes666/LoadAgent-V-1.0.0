"""LY-EARLY-1.0 two immutable stages. No dashboard, live service, database or writeback."""
import argparse
from pathlib import Path
import platform
import shutil
import traceback

import ortools

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import git, now, write, files
from experiments.linyi_rolling_v1 import run as previous
from . import hands, panel

HERE = Path(__file__).resolve().parent
BASE = ROOT/"artifacts"/HERE.name
DESIGN = "94c49fef0af03e7fcfcc22811096c900681bec14bbed195ea4e163b84df20b43"
PROTOCOL = "010e6c4b421c41cd29ade6726cc33607189583a654e6eebba74fabebf4dae624"
COMMAND = "python -B -X utf8 -m experiments.linyi_early_dispatch.run"


def pin():
    require(digest(HERE/"design.json")==DESIGN and digest(HERE/"protocol.md")==PROTOCOL, "decision rule drift")
    cfg = read(HERE/"design.json")
    for key in ("parent","main","g1"):
        require(digest(ROOT/cfg[key])==cfg[key+"_sha256"], "archive seal drift")
    seal = ROOT/cfg["parent"]
    evidence = read(seal)
    require(all(digest(seal.parent/k)==v for k,v in evidence["files"].items()), "prior evidence drift")
    legacy = previous.pin()
    require(cfg["base_config_hash"]==previous.DESIGN and cfg["cap"]==legacy["additional_checks_per_tick"]
            and len(evidence["source_identities"])==76, "budget or lineage changed")
    previous.check_batch((ROOT/cfg["main"]).parent,"main",evidence["source_identities"])
    require({p:digest(ROOT/p)for p in previous.source_paths()}==evidence["source_identities"], "parent sources")
    return cfg,legacy


def sources():
    found = {ROOT/name for name in previous.source_paths()}
    found.update(p for p in HERE.iterdir() if p.suffix in (".py",".json",".md"))
    found.update((ROOT/"tests").glob("test_linyi_early_dispatch*.py"))
    return {p.relative_to(ROOT).as_posix():digest(p) for p in sorted(found)}


def check_batch(folder, stage, frozen=None):
    folder = folder.resolve()
    require(folder.parent==BASE and folder.name.startswith("RUN_"), "not a local evidence directory")
    m = read(folder/"manifest.json")
    require(m["run_id"]==folder.name and m["mode"]==stage and m["algorithm_version"]=="LY-EARLY-1.0"
            and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==DESIGN and m["protocol_hash"]==PROTOCOL
            and files(folder/"source")==m["source_hashes"] and previous.hashes(folder)==m["outputs"],
            "unverified evidence")
    if frozen is not None:
        require(m["source_hashes"]==frozen, "implementation changed after synthetic checks")
    if stage=="small":
        require(m["synthetic_cases"]==12 and m["offline_checks"]==36 and m["new_traces"]==24,
                "missing synthetic checks")
    if stage=="paired":
        require(m["new_traces"]==160 and m["old_anchors"]==160 and m["previous"]
                and Path(m["previous"]).name==m["previous"]
                and m["small_sha256"]==digest(BASE/m["previous"]/"manifest.json"), "incomplete replay chain")
        check_batch(BASE/m["previous"],"small",m["source_hashes"])
    return m


def execute(stage, after=None):
    require(Path.cwd()==ROOT and stage in ("small","paired") and (stage=="small")==(after is None),
            "root, stage or predecessor")
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_")+stage
    folder = BASE/name
    n = 1
    while folder.exists():
        n += 1
        folder = BASE/(name+f"_{n:02d}")
    folder.mkdir(parents=True)
    m = dict(run_id=folder.name, mode=stage, previous=after, started_at=start.isoformat(),
             status="PARTIAL", exit_code=None, verified=False, stage="initialize", source_hashes={},
             cwd=str(ROOT), command=COMMAND+" "+stage+(" --after "+after if after else ""),
             environment=dict(python=platform.python_version(),os=platform.platform(),ortools=ortools.__version__),
             config_hash=DESIGN,protocol_hash=PROTOCOL,algorithm_version="LY-EARLY-1.0",
             strategy_id=["G1","E1"],strategy_version="LY-EARLY-1.0", business_accepted=False,
             formal_optimization=stage=="paired", unseen_validation=False, deployment=False,
             enterprise_or_live_changes=False, data_hash={})

    def mark(label):
        m["stage"] = label
        write(folder/"manifest.json",m,"w")

    def log(message):
        with (folder/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+message+"\n")
        print(message,flush=True)

    try:
        log(folder.name)
        mark("source snapshot")
        m.update(git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
                 git_dirty=bool(git("status","--porcelain")),source_hashes=sources())
        for path in m["source_hashes"]:
            target = folder/"source"/path
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/path,target)
        cfg,base = pin()
        m.update(business_rules=base["rules"],checker=base["geometry"],random_seed=base["budget"]["seed"],
                 solver={**base["solver"],**base["budget"]},supply="fixed original K; one vehicle per 4h call",
                 parameters=dict(study=cfg,clock=base["clock"],budget=base["budget"]),
                 privacy="frozen local mapping; no new private identifiers, per-ticket wait levels or scan times")
        m["data_hash"]["lineage"] = {cfg[k]:cfg[k+"_sha256"] for k in ("parent","g1","main")}
        if stage=="small":
            m["data_hash"]["synthetic"] = {name:h for name,h in m["source_hashes"].items()
                if name in ("experiments/linyi_rolling_v1/examples.py","experiments/linyi_early_dispatch/hands.py")}
            mark("artificial cases and exact small controls")
            result = hands.run(folder,base["clock"],Budget(**base["budget"]),cfg["cap"],log)
            m.update(synthetic_cases=result["cases"],new_traces=result["traces"],offline_checks=result["oracle_scores"])
        else:
            require(after and Path(after).name==after, "predecessor id")
            prior = BASE/after
            check_batch(prior,"small",m["source_hashes"])
            m["small_sha256"] = digest(prior/"manifest.json")
            mark("panel source and clock contract")
            book = {}
            inputs = previous.input_panel(base,book)
            main = read(ROOT/cfg["main"])
            require(main["data_hash"]["frozen"]==book and len(inputs[0])==cfg["sample"]["rows"],
                    "changed clocks or orders")
            m["vehicles"] = main["vehicles"]
            m["data_hash"]["frozen"] = book
            log("All 80 prior inputs verified. Paired serial comparison. No additional samples.")
            result = panel.compute(folder,cfg,inputs,log,mark)
            m.update(new_traces=result["new_traces"],old_anchors=result["old_anchors"],
                     efficacy=result["primary_gate"], clean_efficacy=result["clean_gate"])
            mark("recheck controlled data")
            final = {}
            previous.input_panel(base,final)
            require(final==book and m["small_sha256"]==digest(prior/"manifest.json"), "data drift")
        mark("source and design integrity")
        require((cfg,base)==pin() and sources()==files(folder/"source")==m["source_hashes"],"code drift")
        m.update(status="SUCCESS",exit_code=0,verified=True,stage="verified")
        log("PASS "+stage+" technical checks. Efficacy is evaluated separately.")
    except BaseException as err:
        m.update(status="FAILED",exit_code=1,verified=False,error=type(err).__name__,
                 frames=[(Path(row.filename).name,row.lineno) for row in traceback.extract_tb(err.__traceback__)],
                 missing="remainder of failed stage and verification")
        log(f"Stopped at {m['stage']}: {m['error']} {m['frames']}")
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = previous.hashes(folder)
        write(folder/"manifest.json",m,"w")
    return folder


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("small","paired"))
    parser.add_argument("--after")
    opts = parser.parse_args()
    execute(opts.stage,opts.after)
