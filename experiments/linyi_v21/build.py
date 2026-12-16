"""Build the frozen enterprise extension. Run from the workbench root, offline."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

import openpyxl

from .cargo import reconstruct
from .inputs import HERE, ROOT, check, digest, load_inputs, network, read
from .resources import Warehouse, daily_offers, specs, screen, seconds
from .verify import verify_bookings, verify_piece

TZ = timezone(timedelta(hours=8))


def now():
    return datetime.now(TZ)


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2)+"\n", encoding="utf8")


def store_rows(path, entries):
    with path.open("x", encoding="utf8") as out:
        for entry in entries:
            out.write(json.dumps(entry, ensure_ascii=False, sort_keys=True)+"\n")


def summarize(items, vehicles):
    coverage = Counter()
    model_counts = Counter()
    for c in items:
        eligible = [label for label, truck in vehicles.items() if not screen([c], truck)]
        model_counts.update(eligible)
        coverage["no_model_passes_filters"] += not eligible
        coverage["rounding_review"] += c["review_rounding"]
        coverage["total"] += 1
    return {**coverage,"filters_per_model":model_counts, "families":Counter(c["template"] for c in items),
            "basis": Counter(c["basis"] for c in items), "distinct_shapes":len({c["mm"] for c in items}),
            "max_rounding_pct":max(100*c["residual_mm3"]/c["declared_mm3"] for c in items),
            "pieces":sum(c["pieces"] for c in items), "weight_g":sum(c["weight_g"] for c in items),
            "declared_mm3":sum(c["declared_mm3"] for c in items),
            "outer_mm3":sum(c["outer_mm3"] for c in items)}


def pilot(items, vehicles, cfg, lanes):
    # Fixture chosen before capacity checks. No retries with more favorable cargo.
    first = {}
    for c in sorted(items, key=lambda z:(z["scan_proxy"], z["id"])):
        first.setdefault(c["stop"], c)
    wh = Warehouse(cfg["warehouse"], vehicles)
    traces, calendar = [], {}
    for c in first.values():
        t = seconds(c["scan_proxy"])
        day = t // 86400 * 86400
        if day not in calendar:
            calendar[day] = daily_offers(day, lanes, cfg["fleet"])
        attempts = []
        result = {"status":"NO_UNUSED_OFFER"}
        for offer in calendar[day]:
            if offer.key in wh.used:
                continue
            result = wh.reserve(t,[c],offer)
            attempts.append({"key":offer.key,"status":result["status"],"reasons":result.get("reasons",[])})
            if result["status"] == "SHADOW_RESERVED":
                break
        traces.append(dict(result, id=c["id"], attempts=attempts))
    passed = verify_bookings(traces, {v["id"]:v for v in first.values()}, vehicles, cfg["warehouse"])
    check(passed == sum(t["status"]=="SHADOW_RESERVED" for t in traces), "lost booking")
    return traces, {"input":len(first), "statuses":Counter(t["status"] for t in traces),
                    "verified_shadow_plans":passed, "calendar_days":len(calendar),
                    "offer_source":Counter(t["offer"].split("-")[1] for t in traces if "offer" in t),
                    "authorized_dispatches":0}


def git(*args):
    return subprocess.check_output(["git",*args], cwd=ROOT).decode("utf-8", errors="replace").strip()


def main():
    check(Path.cwd().resolve() == ROOT, "run in workbench root")
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_models")
    out = ROOT/"artifacts"/"linyi_v21"/name
    private = ROOT.parent/"企业数据"/"LoadAgent_临沂V21_模型开发"/name
    out.mkdir(parents=True)
    cfg, scope = read(HERE/"development.json"), read(HERE/"scope.json")
    m = dict(run_id=name,started_at=start.isoformat(),mode="enterprise_extension_dev",status="PARTIAL",
             git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
             config_hash=digest(HERE/"development.json"),scope_hash=digest(HERE/"scope.json"),
             algorithm_version=cfg["version"],business_rules=scope["version"],fleet="finite_one_way",
             random_seed={"upstream_clock":cfg["clock_seed"],"model":None},
             command="python -B -X utf8 -m experiments.linyi_v21.build",cwd="showcase-workbench",
             environment=dict(python=platform.python_version(),os=platform.platform(),openpyxl=openpyxl.__version__),
             private_output="企业数据/LoadAgent_临沂V21_模型开发/"+name,
             data_hash=dict(scope["files"]),stage="snapshot")
    print(name,flush=True)
    try:
        private.mkdir(parents=True)
        source=out/"source"
        for path in [*HERE.glob("*.py"),*HERE.glob("*.json"), ROOT/"tests/test_linyi_v21.py",
                     ROOT/"warehouse_execution/competition_docks/economic_20h/fleet.py"]:
            target=source/path.relative_to(ROOT)
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(path,target)
        m["source_hashes"]={p.relative_to(source).as_posix():digest(p) for p in source.rglob("*") if p.is_file()}
        m["stage"]="source_check"
        save(out/"manifest.json",m)
        orders, rules, fleet_path = load_inputs(cfg,scope,m["data_hash"])
        # Static historical truck dimensions only. Import after checking the file hash.
        from warehouse_execution.competition_docks.economic_20h import fleet
        check(Path(fleet.__file__).resolve() == fleet_path.resolve(),"wrong fleet reference")
        vehicles = specs(fleet.TRUCKS, cfg["fleet"]["door_mm"])
        save(out/"vehicles.json",vehicles)
        result={}
        for year in cfg["year_sets"]:
            group=[e for e in orders if e["year"]==year]
            result[year]={}
            filtered={}
            for profile in cfg["cargo"]["profiles"]:
                m["stage"]=f"{year}_{profile}"
                items=[reconstruct(e,rules,cfg["cargo"],profile) for e in group]
                for e,c in zip(group,items):
                    verify_piece(e,c)
                result[year][profile]=summarize(items,vehicles)
                store_rows(private/f"{year}_{profile}.jsonl",items)
                filtered[profile]={c["id"] for c in items if any(not screen([c],v) for v in vehicles.values())}
                if profile=="base":
                    traces, summary=pilot(items,vehicles,cfg,sorted(set(network(scope).values())))
                    store_rows(private/f"{year}_pilot.jsonl",traces)
                    result[year]["pilot"]=summary
            result[year]["filter_outcome_changed"]=len(set.union(*filtered.values())-set.intersection(*filtered.values()))
        m["stage"]="output_check"
        save(out/"summary.json",result)
        m["private_hashes"]={p.name:digest(p) for p in private.glob("*.jsonl")}
        m["outputs"]={p.name:digest(p) for p in [out/"summary.json",out/"vehicles.json"]}
        check(all(digest(ROOT/name)==h for name,h in m["source_hashes"].items()), "source changed")
        m.update(status="SUCCESS",stage="complete",exit_code=0)
    except BaseException as exc:
        m.update(status="FAILED",error_type=type(exc).__name__,exit_code=1)
        raise
    finally:
        m["finished_at"]=now().isoformat()
        save(out/"manifest.json",m)
        (out/"run.log").write_text(f"{m['status']} {m['stage']}\n",encoding="utf8")
    print("SUCCESS",out/"summary.json")


if __name__ == "__main__":
    main()
