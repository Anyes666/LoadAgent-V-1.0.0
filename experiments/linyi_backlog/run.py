"""Local diagnostics. Use a new run on each execution and never modify its input."""
from pathlib import Path
import json
import platform
import shutil
import traceback
import openpyxl

from experiments.linyi_single_lane.run import git, hashes, now
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, sha
from experiments.linyi_single_lane.analysis import save
from .study import perform

HERE = Path(__file__).resolve().parent


def main():
    check(Path.cwd()==ROOT,"workbench root")
    cfg = read(HERE/"design.json")
    parent = ROOT/"artifacts/linyi_handling_units"/cfg["parent"]
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_backlog")
    out = ROOT/"artifacts/linyi_backlog"/name
    private = PRIVATE/"LoadAgent_单专线积压核查_DEV"/name
    m = dict(run_id=name,started_at=start.isoformat(),status="PARTIAL",stage="snapshot",exit_code=None,
             mode="DEV_RECONCILIATION_ONLY",git_commit=git("rev-parse","HEAD"),
             git_dirty=bool(git("status","--porcelain")),git_branch=git("branch","--show-current"),
             config_hash=sha(HERE/"design.json"),data_hash={},algorithm_version=cfg["version"],
             strategy_id="SL1_FIFO_AND_VISIBLE_FILL_DIAGNOSTIC",strategy_version=cfg["version"],
             business_rules="HU-1 B, D2, D3 and SL1 prices. Inbound+48h exit, no service authorization.",
             resources="one dock, two 13m + two 17.5m, 48 hours from exit to next call",
             parameters=cfg,random_seed=None,solver="none, deterministic calculations",
             command="python -B -X utf8 -m experiments.linyi_backlog.run",cwd=str(ROOT),
             environment=dict(os=platform.platform(),python=platform.python_version(),openpyxl=openpyxl.__version__),
             private_output=private.relative_to(ROOT.parent).as_posix())
    out.mkdir(parents=True)
    def note(line):
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+line+"\n")
        print(line,flush=True)

    def checkpoint():
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

    made=False
    try:
        note(name)
        checkpoint()
        private.mkdir(parents=True)
        made = True
        check(sha(parent/"manifest.json")==cfg["parent_sha256"],"HU reference")
        prev = read(parent/"manifest.json")
        stored = ROOT.parent/prev["private_output"]
        check(prev["status"]=="SUCCESS" and hashes(stored)==prev["private_hashes"] and
              all(sha(parent/k)==v for k,v in prev["outputs"].items()),"original batch")
        sl = ROOT/"artifacts/linyi_single_lane"/prev["parent"]/"manifest.json"
        check(sha(sl)==prev["data_hash"]["manifest.json"]["sha256"],"SL reference")
        slm = read(sl)
        src = out/"source"
        paths = [ROOT/k for k in prev["source_hashes"]]+[*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
                                                        ROOT/"tests/test_linyi_backlog.py"]
        for p in paths:
            dst = src/p.relative_to(ROOT)
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,dst)
        m["source_hashes"] = hashes(src)
        check(all(m["source_hashes"][k]==v for k,v in prev["source_hashes"].items()),"HU source drift")
        m["stage"]="check inputs"
        data=m["data_hash"]
        data.update({k:v for k,v in prev["data_hash"].items() if k in ["inventory"]+[f"F{j:02}" for j in range(1,9)]})
        data.update({k:slm["data_hash"][k] for k in ("orders","batches")})
        for k,p in [("HU",parent/"manifest.json"),("SL",sl),("settings",parent/"settings.json")]+[
                (n,stored/n) for n in prev["private_hashes"]]:
            data[k]=dict(reference=p.relative_to(ROOT.parent).as_posix(),sha256=sha(p))
        s=read(parent/"settings.json")
        check([s[k] for k in ("deadline","gate","dock","unit","lift","lift_mm","cadence")]==
              [172800,45,415,30,2000000,85,14400] and
              [(x["quantity"],x["turn_s"],x["response_s"],x["cost_fen"]) for x in s["fleet"][-2:]]==
              [(2,172800,1800,730000),(2,172800,1800,823048)],"inherited rules")
        save(out/"settings.json",s)
        save(out/"design.json",cfg)
        m["stage"]="direct records and diagnostic replays"
        checkpoint()
        perform(cfg,{k:read(stored/(k+".json")) for k in cfg["coverage_cases"]},s,stored,data,out,private,note)
        m["stage"]="integrity"
        check(all(sha(ROOT/k)==v for k,v in m["source_hashes"].items()),"sources changed")
        check(sha(parent/"manifest.json")==cfg["parent_sha256"] and hashes(stored)==prev["private_hashes"] and
              all(sha(ROOT.parent/e["reference"])==e["sha256"] for k,e in data.items() if not k.startswith("F")),
              "inputs changed")
        m.update(status="SUCCESS",stage="complete",exit_code=0)
        note("Diagnostics complete only. No optimization, dispatch or profit authorization.")
    except Exception as exc:
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,missing="remaining checks")
        note("failure "+m["stage"]+" "+type(exc).__name__)
        if made:
            (private/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(),private_hashes=hashes(private) if made else {},
                 outputs={p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!="manifest.json"})
        checkpoint()


if __name__=="__main__":
    main()
