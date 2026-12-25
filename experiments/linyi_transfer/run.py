"""Versioned local pilot, development regression, and one frozen transfer panel."""
import argparse
import os
from pathlib import Path
import platform
import shutil
from time import monotonic
import traceback

import ortools

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_rolling_v1.run import hashes
from . import hands, inputs, panel
from .policy import ARMS

BASE = ROOT/"artifacts"/"linyi_transfer"
SELECTION = ROOT/"acceptance/临沂跨箱型配载与发车_20261217_180258/RUN_20261217_100258_transfer/inputs/selection.json"
SEAL = "17cf755b8223c0d38b40d8a29f826713ad86784628d9899c7935d5aef1bfa659"
COMMAND = "python -B -X utf8 -m experiments.linyi_transfer.run"
STAGES = ("pilot","dev","transfer")


def sources():
    found = inputs.early.sources()
    extras = [*inputs.HERE.glob("*.py"), inputs.HERE/"design.json", inputs.HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_transfer*.py")]
    found.update({p.relative_to(ROOT).as_posix():digest(p) for p in sorted(extras)})
    return found


def approved(name, stage, frozen):
    require(name and name == Path(name).name and name.startswith("RUN_"), "batch name")
    out = (BASE/name).resolve()
    require(out.parent == BASE.resolve(), "batch outside experiment")
    m = read(out/"manifest.json")
    require(m["run_id"] == name and m["mode"] == stage and m["status"] == "SUCCESS"
            and m["verified"] and m["exit_code"] == 0 and m["algorithm_version"] == "LY-TRANSFER-1.0"
            and m["config_hash"] == inputs.DESIGN and m["protocol_hash"] == inputs.PROTOCOL
            and m["selection_hash"] == SEAL and files(out/"source") == m["source_hashes"] == frozen
            and hashes(out) == m["outputs"], "changed stage or source")
    if stage == "pilot":
        require(m["hand_cases"] >= 20 and m["new_traces"] == 10 and not m["previous"], "pilot completion")
    else:
        if stage == "dev":
            require(m["new_traces"] == 240 and m["legacy_checked"] == 160, "development coverage")
        previous = m["previous"]
        approved(previous, STAGES[STAGES.index(stage)-1], frozen)
        require(m["previous_hash"] == digest(BASE/previous/"manifest.json"), "broken prerequisite")
    return m


def execute(stage, after=None):
    require(Path.cwd() == ROOT and stage in STAGES and (stage == "pilot") == (after is None),
            "run at project root with required stage predecessor")
    t0, start = monotonic(), now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_")+stage
    out = BASE/name
    index = 1
    while out.exists():
        index += 1
        out = BASE/(name+f"_{index:02d}")
    out.mkdir(parents=True)
    m = dict(run_id=out.name, mode=stage, previous=after, started_at=start.isoformat(),
             command=COMMAND+" "+stage+(" --after "+after if after else ""),
             cwd=str(ROOT), status="PARTIAL", verified=False, exit_code=None, stage="init",
             config_hash=inputs.DESIGN, protocol_hash=inputs.PROTOCOL, selection_hash=SEAL,
             git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), data_hash={}, algorithm_version="LY-TRANSFER-1.0",
             strategy_id=list(ARMS), strategy_version="LY-TRANSFER-1.0",
             environment=dict(os=platform.platform(),cpu=os.environ.get("PROCESSOR_IDENTIFIER"),
                              python=platform.python_version(),ortools=ortools.__version__),
             business_accepted=False, enterprise_or_live_changes=False, deployment=False,
             supply="original K per case; one dock, one call every four hours, no replenishment",
             privacy="local mapped registration times in RAM only; no private order identifiers")
    def log(msg):
        with (out/"run.log").open("a",encoding="utf8",newline="\n") as stream:
            stream.write(now().isoformat()+" "+msg+"\n")
        print(msg,flush=True)

    def mark(label):
        m["stage"] = label
        write(out/"manifest.json",m,"w")
        if monotonic()-t0 > m.get("max_seconds",14400):
            raise TimeoutError("stage budget exhausted")

    try:
        mark("snapshot")
        log(out.name)
        m["source_hashes"] = sources()
        for f in m["source_hashes"]:
            dst = out/"source"/f
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT/f,dst)
        mark("protocol and input audit")
        cfg, base = inputs.pin()
        require(cfg["arms"] == list(ARMS) and digest(SELECTION) == SEAL, "protocol or pre-run roster")
        m.update(business_rules=base["rules"], checker=base["geometry"],
                 parameters=dict(study=cfg,clock=base["clock"],budget=base["budget"]),
                 random_seed=base["budget"]["seed"], solver={**base["solver"],**base["budget"]},
                 max_seconds=cfg["max_seconds_per_stage"])
        if after:
            approved(after, STAGES[STAGES.index(stage)-1], m["source_hashes"])
            m["previous_hash"] = digest(BASE/after/"manifest.json")
        panels, catalog, book, budget = inputs.load(cfg,base)
        roster = read(SELECTION)
        require(catalog == roster["files"] and book == roster["hashes"], "transfer roster changed")
        shutil.copyfile(SELECTION,out/"selection.json")
        m["data_hash"] = book
        m["vehicles"] = dict(shape=cfg["vehicle"], payload=cfg["payload"],
                             quotas={str(v["number"]):v["quota"] for v in catalog if "quota" in v})
        m["new_traces"] = m["legacy_checked"] = 0
        m["panels"] = {}
        levels = cfg["transfer"] if stage == "transfer" else [cfg["dev"]]
        if stage == "pilot":
            mark("synthetic examples and exact controls")
            m["data_hash"] = {**book,"artificial":{f:h for f,h in m["source_hashes"].items()
                if f.endswith(("/hands.py","/examples.py"))}}
            m.update(hands.run(out,base["clock"],budget,cfg["cap"]))
            log("Artificial and offline checks passed")
        if stage == "transfer":
            exclusions = [r for r in catalog if r["status"] in ("INVALID","DUPLICATE")]
            unavailable = [{"key":str(r["number"])+t, "arm":a, "status":r["status"], "source":r["name"]}
                           for r in exclusions for t in cfg["profiles"] for a in ARMS]
            write(out/"input_exceptions.json", unavailable)
            m["unavailable"] = len(unavailable)
        for n in levels:
            items = panels[n]
            if stage == "pilot":
                items = {k:items[k] for k in cfg["pilot"]}
            result = panel.compute(out/f"bt{n}",items,cfg,base,budget,stage,log,mark)
            m["panels"][str(n)] = {k:v for k,v in result.items() if k != "timing"}
            m["new_traces"] += result["fresh"]
            m["legacy_checked"] += result["audited_legacy"]
        if stage == "transfer":
            require(m["new_traces"]+m["unavailable"] == cfg["max_transfer_trajectories"],
                    "migration coverage")
        mark("final source and frozen inputs")
        require(sources() == files(out/"source") == m["source_hashes"] and inputs.pin() == (cfg,base)
                and digest(SELECTION) == digest(out/"selection.json") == SEAL
                and inputs.load(cfg,base)[2] == book, "input or source drift")
        if after:
            require(digest(BASE/after/"manifest.json") == m["previous_hash"], "predecessor drift")
        mark("verification")
        m.update(status="SUCCESS", stage="verified", verified=True, exit_code=0)
        log("PASS: technical checks for valid inputs; outcomes and coverage evaluated separately")
    except BaseException as err:
        m.update(status="FAILED", verified=False, exit_code=1, error=type(err).__name__,
                 frames=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(err.__traceback__)],
                 missing="remaining trajectories, estimates or completed checks")
        log(f"Stopped at {m['stage']}: {m['error']} {m['frames']}")
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = hashes(out)
        write(out/"manifest.json",m,"w")
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage",choices=STAGES)
    cli.add_argument("--after")
    args = cli.parse_args()
    execute(args.stage,args.after)
