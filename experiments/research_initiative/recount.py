"""Recount two completed studies from source ledgers. Does not invoke a solver."""
import argparse
import csv
from collections import Counter, defaultdict
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import mean, variance

from scipy.stats import t

ROOT = Path(__file__).resolve().parents[2]
COURSE = ROOT / "artifacts/course-linyi"
JOINT = (ROOT.parent / "loadagent-research-v12-20261125/artifacts/joint-research"
         / "RUN_20261125_222234_joint")


class Sources:
    def __init__(self):
        self.digests = {}

    def read(self, path):
        content = path.read_bytes()
        self.digests[str(path.relative_to(ROOT.parent))] = hashlib.sha256(content).hexdigest()
        return content

    def json(self, path):
        return json.loads(self.read(path).decode("utf-8-sig"))

    def csv(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8-sig"))))


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def historical_run(directory, src):
    manifest = src.json(directory / "manifest.json")
    metrics = src.json(directory / "metrics.json")
    ledger = src.csv(directory / "costs.csv")
    orders = [json.loads(line) for line in gzip.decompress(
        src.read(directory / "order_results.jsonl.gz")).splitlines() if line]
    cost = sum(int(row["amount_cents"]) for row in ledger if row["class"] == "contract_payable")
    completed = sum(row["complete_at"] is not None for row in orders)
    on_time = sum(row["complete_at"] is not None and row["complete_at"] <= row["due"] for row in orders)
    assert len({row["order_id"] for row in orders}) == len(orders) == metrics["orders"]
    assert (cost, completed, on_time) == (metrics["cash_cents"], metrics["completed_orders"], metrics["on_time_orders"])
    assert manifest["status"] == "SUCCESS"
    return dict(source=manifest["source_digest"], config=manifest["config_hash"], input=manifest["data_hash"],
                orders=len(orders), completed=completed, on_time=on_time, cents=cost, trips=metrics["trips"],
                max_wait=metrics["max_wait_min"], selected=metrics["feedback_selected"])


def paired(src):
    freeze = src.json(JOINT / "freeze.json")
    cells = defaultdict(dict)
    for name, expected in freeze["cases"].items():
        if not name.startswith("final-four-") or not name.endswith(("-p1d1", "-j")):
            continue
        _, _, family, seed, _, _, method = name.split("-")
        record = historical_run(JOINT / "raw" / name, src)
        assert record["source"] == freeze["source"] and record["config"] == expected
        assert method not in cells[family, int(seed)]
        cells[family, int(seed)][method] = record
    rows = []
    for (family, seed), cell in sorted(cells.items()):
        b, j = cell["p1d1"], cell["j"]
        assert j["input"] == b["input"] and j["orders"] == b["orders"]
        saving = b["cents"] - j["cents"]
        rows.append(dict(family=family, seed=seed, orders=j["orders"], input_sha256=j["input"],
                         b_cents=b["cents"], j_cents=j["cents"], saving_cents=saving,
                         saving_fraction=saving/b["cents"], selected_repairs=j["selected"],
                         b_on_time=b["on_time"], j_on_time=j["on_time"],
                         b_complete=b["completed"], j_complete=j["completed"],
                         b_max_wait=b["max_wait"], j_max_wait=j["max_wait"],
                         extra_max_wait=j["max_wait"]-b["max_wait"]))
    groups = {k:[r["saving_fraction"] for r in rows if r["family"] == k] for k in ["normal", "peak"]}
    assert all(len(x) == freeze["n_per_family"] for x in groups.values())
    # The historical protocol gives the normal and peak families equal weight.
    terms = [variance(x)/(4*len(x)) for x in groups.values()]
    var = sum(terms)
    df = var**2 / sum(k**2/(len(x)-1) for k,x in zip(terms,groups.values()))
    point = mean(mean(x) for x in groups.values())
    half = t.ppf(.975, df)*math.sqrt(var)
    zero = [r for r in rows if r["selected_repairs"] == 0]
    summary = dict(per_family={k:len(x) for k,x in groups.items()}, pairs=len(rows), point=point,
                   ci95=[point-half, point+half], cheaper=sum(r["saving_cents"]>0 for r in rows),
                   equal=sum(r["saving_cents"]==0 for r in rows), costlier=sum(r["saving_cents"]<0 for r in rows),
                   wait_fail=[r["seed"] for r in rows if r["extra_max_wait"] > 60],
                   no_selected_pairs=len(zero), no_selected_cost_changed=sum(r["saving_cents"]!=0 for r in zero),
                   total_per_arm=sum(r["orders"] for r in rows),
                   completed={k:sum(r[k+"_complete"] for r in rows) for k in ["j","b"]},
                   on_time={k:sum(r[k+"_on_time"] for r in rows) for k in ["j","b"]})
    return rows, summary


def course(src):
    paths = {"online":"RUN_20261201_104151_release","offline":"RUN_20261201_110247_offline_optimum"}
    out = {}
    for label, name in paths.items():
        evidence, = (COURSE/name/"evidence").glob("RUN-EXP-*")
        inputs = src.json(evidence/"orders.json")
        by_order = {r["id"]:r for r in inputs}
        world = evidence/"world"
        rows, trips, costs = [src.csv(world/(f+".csv")) for f in ["orders","trips","costs"]]
        assert len(by_order) == len(rows) == len({r["id"] for r in rows})
        assert set(by_order) == {r["id"] for r in rows}
        ledger = Counter()
        for c in costs:
            ledger[c["component"]] += int(c["amount_cents"])
        elapsed = [int(r["depart"])-int(r["ready"]) for r in rows if r["depart"]]
        assert len(elapsed) == len(rows) and min(elapsed) >= 0
        checks = src.json(evidence/"check.json")
        assert checks["status"] in ("PASS","OPTIMAL")
        canonical = json.dumps(sorted(inputs, key=lambda o:o["id"]), ensure_ascii=False,
                               sort_keys=True, separators=(",", ":")).encode("utf-8")
        out[label] = dict(orders=len(rows), hus=sum(len(r["hus"]) for r in inputs),
                          full_orders_sha256=hashlib.sha256(canonical).hexdigest(), served=len(elapsed),
                          trips=len(trips), mix=dict(Counter(r["vehicle_type"] for r in trips)),
                          checked_cost_cents=sum(ledger.values()), costs_cents=dict(ledger),
                          sum_ready_to_depart_seconds=sum(elapsed), mean_wait_minutes=mean(elapsed)/60,
                          max_wait_minutes=max(elapsed)/60)
        if label == "offline":
            assert checks["minimum_transport_and_wait_cents"] == checks["achieved_cents"] == sum(ledger.values())
            assert checks["second_objective"]["best_bound_seconds"] == sum(elapsed)
    assert out["online"]["full_orders_sha256"] == out["offline"]["full_orders_sha256"]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    src = Sources()
    rows, main_summary = paired(src)
    with (out/"paired.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    transfer = {m:historical_run(JOINT/"raw"/("hybrid-three-day-"+m),src) for m in ["p1d1","j"]}
    assert transfer["p1d1"]["input"] == transfer["j"]["input"]
    result = dict(frozen=main_summary, transfer=transfer, course=course(src))
    dump(out/"summary.json", result)
    dump(out/"input-sha256.json", src.digests)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
