"""Audit published summaries and reproduce the artificial dataset, without training."""
import ast
import csv
import json
from math import sqrt
import sys

from example import AREAS, CONTRACT, ROOT, compare, examples, fixture, generate, sample
from reference import business_rules_reference as rules

if not __debug__:
    raise RuntimeError("Run without -O")


def table(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check_fixture():
    data = list(examples())
    assert len(data) == 504
    assert fixture(data) == (ROOT / "data/synthetic_windows.csv").read_text(encoding="utf-8")
    assert len(CONTRACT["feature_columns"]) == 37 and len(CONTRACT["target_columns"]) == 12
    events = generate(0)
    x = sample(events, 0, 600, AREAS[0])
    assert x["y_15m_weight_kg"] is None and x["mask_y_15m_outer_volume_m3"]
    z = sample(events + [(615, AREAS[0], (1, 2, 500, 1.25))], 0, 600, AREAS[0])
    assert all(z[k] == x[k] for k in CONTRACT["feature_columns"])
    assert z["y_15m_order_count"] == x["y_15m_order_count"] + 1
    for area in AREAS:
        assert sample(events, 0, 720, area)["y_15m_order_count"] is None
        assert sample(events, 0, 735, area)["X_hist_15m_unmapped_order_count_any_province"] == 1
    if "--pandas" in sys.argv:
        import pandas as pd
        from reference import v1, v2
        f = pd.DataFrame(data)
        for target in v2.CFG["targets"]:
            expected = compare(data, target)
            valid = v2.valid(f, target)
            train, test = valid[valid.split == "train"], valid[valid.split == "test"]
            assert v1.feature_frame(test).equals(v2.Xframe(test))
            for lib in (v1, v2):
                p = lib.Baselines(train, target).predict(test)
                for method, mae in expected.items():
                    assert abs(lib.metrics(test[target], p[method])["MAE"] - mae) < 1e-6


def check_history():
    coverage = table("data/coverage.csv")
    counts = table("data/booking_v1_counts.csv")
    assert len(coverage) == 84 and len(counts) == 48
    for clock, total in [("booking_v1", 46221), ("scan_v2", 43772)]:
        assert sum(int(r["windows"]) for r in coverage if r["clock"] == clock
                   and r["target"] == "y_30m_weight_kg") == total
    for c in counts:
        match, = [r for r in coverage if r["clock"] == "booking_v1"
                  and r["split"] == c["split"] and r["target"] == c["target"]]
        assert c["total_samples"] == match["windows"]
        assert int(match["usable"]) == int(c["usable_samples"]) == int(c["zero_samples"]) + int(c["nonzero_samples"])
    assert sum(int(r["orders"]) for r in table("data/booking_v1_time.csv")) == 64887
    for file in (ROOT / "data").glob("*.csv"):
        rows = table(file)
        if "n" in rows[0]:
            assert min(int(r["n"]) for r in rows) >= 100
    for stem in ["real", "augmentation"]:
        folds = table(f"data/v2_{stem}_cv_scores.csv")
        for r in table(f"data/v2_{stem}_cv_pooled.csv"):
            subset = [a for a in folds if all(a[k] == r[k] for k in ("method", "target", "subset"))]
            assert {a["fold"] for a in subset} == {"f1", "f2", "f3"}
            assert sum(int(a["n"]) for a in subset) == int(r["n"])
            score = sqrt(sum(int(a["n"]) * float(a["RMSE"])**2 for a in subset) / int(r["n"]))
            assert abs(score - float(r["RMSE"])) < 2e-6
    for path, field, method, base, metric in [
        ("v1_evaluation_metrics", "split", "model", "province_hour_median", "MAE"),
        ("v2_historical_metrics", "fold", "mean_selected", "province_hour_mean", "RMSE")]:
        for target in ["y_30m_outer_volume_m3", "y_30m_weight_kg"]:
            scores = {r["method"]: float(r[metric]) for r in table("data/" + path + ".csv")
                      if r[field] == "test" and r["subset"] == "all" and r["target"] == target}
            print(path, target, metric, f"{1 - scores[method]/scores[base]:+.2%}")


def check_rules():
    assert rules.deadline("2030-01-01T00:00:00+08:00").day == 3
    parts = [dict(part_id=k, destination="demo", score=1) for k in "abc"]
    assert sum(rules.allocate_freight("10.01", parts, "demo").values()) == rules.money("10.01")
    opts = dict(all_revenues_confirmed=True, cost_confirmed=True, safety_passed=True)
    assert rules.trip_gate([4000], None, **opts)["status"] == "UNDETERMINED"
    assert rules.trip_gate([4000], 1000, **opts)["status"] == "NORMAL_THRESHOLD_MET"
    assert len(table("s01/parameters.csv")) == 34
    draft = table("s01/sensitivity_design.csv")
    assert len(draft) == 16
    for r in draft:
        assert sum(map(int, r["波次数量"].split(","))) == int(r["车辆数"])
    for r in table("s01/comparison.csv"):
        assert abs(float(r["第二策略"]) - float(r["FIFO"]) - float(r["差值_第二减FIFO"])) < .0002


if __name__ == "__main__":
    for p in ROOT.rglob("*.py"):
        ast.parse(p.read_text(encoding="utf-8"))
    for p in (ROOT / "config").glob("*.json"):
        json.loads(p.read_text(encoding="utf-8"))
    check_fixture()
    check_history()
    check_rules()
    print("PASS", "with optional pandas baseline checks" if "--pandas" in sys.argv else "standard library")
