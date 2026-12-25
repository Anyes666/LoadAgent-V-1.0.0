"""Run a bounded, local, deterministic handling-unit audit. Never update the parent."""
from pathlib import Path
import json
import platform
import shutil
import traceback

import openpyxl
from experiments.linyi_single_lane.run import git, hashes, now
from experiments.linyi_single_lane.source import ROOT, PRIVATE, check, read, sha
from experiments.linyi_single_lane.analysis import save
from .study import extract, run_study

HERE=Path(__file__).resolve().parent


def main():
    check(Path.cwd()==ROOT,"run from workbench")
    cfg=read(HERE/"design.json")
    parent=ROOT/"artifacts/linyi_single_lane"/cfg["parent"]
    start=now()
    rid=start.strftime("RUN_%Y%m%d_%H%M%S_units")
    out=ROOT/"artifacts/linyi_handling_units"/rid
    private=PRIVATE/"LoadAgent_单专线装载单位_DEV"/rid
    m=dict(run_id=rid,started_at=start.isoformat(),status="PARTIAL",stage="snapshot",exit_code=None,
           mode="DEV_CAPACITY_AND_TRADITIONAL_REPLAY",git_commit=git("rev-parse","HEAD"),
           git_dirty=bool(git("status","--porcelain")),git_branch=git("branch","--show-current"),
           config_hash=sha(HERE/"design.json"),data_hash={},algorithm_version=cfg["version"],
           strategy_id="FIFO_PREFIX_FIRST_FREE_4H",strategy_version="SL1-1.0",study="HU-1",
           business_rules="SL1 clock, existing unit checks with HU-1 variants, no release",
           supply="2 x 13m + 2 x 17.5m, 48h after exit",random_seed=None,solver="none; deterministic",
           command="python -B -X utf8 -m experiments.linyi_handling_units.run",cwd=str(ROOT),
           environment=dict(os=platform.platform(),python=platform.python_version(),openpyxl=openpyxl.__version__),
           private_output=private.relative_to(ROOT.parent).as_posix())
    out.mkdir(parents=True)
    def note(text):
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+text+"\n")
        print(text,flush=True)

    def checkpoint():
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

    made=False
    try:
        note(rid)
        checkpoint()
        private.mkdir(parents=True)
        made=True
        parent_hash=sha(parent/"manifest.json")
        check(parent_hash==cfg["manifest"],"parent identity")
        original=read(parent/"manifest.json")
        src=out/"source"
        snapshot=[ROOT/k for k in original["source_hashes"]]+[*HERE.glob("*.py"),HERE/"protocol.md",
                HERE/"design.json", ROOT/"tests/test_linyi_handling_units.py",ROOT/cfg["rule_source"]]
        for path in snapshot:
            dst=src/path.relative_to(ROOT)
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dst)
        m["source_hashes"]=hashes(src)
        check(all(m["source_hashes"][k]==h for k,h in original["source_hashes"].items()),"SL1 source drift")
        check(m["source_hashes"][cfg["rule_source"]]==cfg["rule_hash"],"load rules")
        m["stage"]="verify inputs"
        m["parent"]=cfg["parent"]
        stored=ROOT.parent/original["private_output"]
        data=m["data_hash"]
        data.update({k:v for k,v in original["data_hash"].items() if k=="inventory" or k.startswith("F")})
        for p,digest in [(parent/"manifest.json",parent_hash),(parent/"settings.json",original["outputs"]["settings.json"]),
                         (stored/"orders.json",original["private_hashes"]["orders.json"]),
                         (stored/"continuous_1800.json",original["private_hashes"]["continuous_1800.json"])]:
            check(sha(p)==digest,p.name)
            data[p.name]=dict(reference=p.relative_to(ROOT.parent).as_posix(),sha256=digest)
        check(sha(ROOT.parent/data["inventory"]["reference"])==data["inventory"]["sha256"],"inventory")
        check(original["status"]=="SUCCESS" and hashes(stored)==original["private_hashes"],"parent archive")
        check(all(sha(parent/k)==v for k,v in original["outputs"].items()),"parent results")
        settings=read(parent/"settings.json")
        check([settings[k] for k in ("deadline","gate","dock","unit","lift","lift_mm","cadence")]==
              [172800,45,415,30,2000000,85,14400],"SL1 constants")
        save(out/"settings.json",settings)
        rows=read(stored/"orders.json")
        reference=read(stored/"continuous_1800.json")
        checkpoint()
        names,info=extract(rows,cfg,data)
        note("Original F01-F07 quantities and F12 count check completed.")
        m["stage"]="all eight cases"
        checkpoint()
        run_study(rows,settings,reference,names,info,cfg,out,private,note)
        m["stage"]="integrity"
        check(all(sha(ROOT/k)==v for k,v in m["source_hashes"].items()),"source changed")
        check(sha(parent/"manifest.json")==cfg["manifest"] and hashes(stored)==original["private_hashes"],"parent changed")
        m.update(status="SUCCESS",stage="complete",exit_code=0)
        note("Technical completion only. No optimization, service or business approval.")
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
