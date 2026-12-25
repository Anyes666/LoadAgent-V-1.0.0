"""Verify pilot outcomes, scope counts and draw the paired simulation results."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from matplotlib import font_manager
from matplotlib.figure import Figure

ROOT = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def draw(rows, target):
    font = font_manager.FontProperties(family="Microsoft YaHei")
    fig = Figure(figsize=(8.4, 4.6), dpi=160, layout="constrained")
    ax = fig.subplots()
    for group, label, color in [("normal", "常态", "#246780"), ("peak", "波峰", "#c06934")]:
        points = [r for r in rows if r["family"] == group]
        ax.scatter([float(r["saving_fraction"])*100 for r in points],
                   [int(r["extra_max_wait"]) for r in points], color=color, alpha=.65,
                   s=17, edgecolors="none", label=f"{label}（{len(points)} 对）")
    ax.axvline(0, lw=.8, color="#69767a")
    ax.axhline(0, lw=.8, color="#69767a")
    ax.axhline(60, lw=1.2, ls="--", color="#a43c38", label="等待退化门槛（+60 分钟）")
    ax.set_xlabel("每条轨迹的现金成本节约率（%，正值表示联合策略更便宜）", fontproperties=font)
    ax.set_ylabel("最长就绪至开装等待的变化（分钟）", fontproperties=font)
    ax.set_title("联合反馈策略与单向组合基线的逐轨迹比较", loc="left", fontproperties=font, fontsize=15, pad=14)
    ax.grid(True, linewidth=.5, alpha=.22)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(prop=font, loc="lower left", framealpha=.94)
    fig.savefig(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    batch = parser.parse_args().batch.resolve()
    out = batch/"tables/scope.json"
    chart = batch/"figures/paired-cost-wait.png"
    billing = ROOT/"artifacts/four-lane-billing/RUN_20261119_1795092952861/inputs/billing.json"
    course, = (ROOT/"artifacts/course-linyi/RUN_20261201_110247_offline_optimum/evidence").glob("*/orders.json")
    counts = {"historical_constructed": Counter(r[0] for r in read(billing)["rows"]),
              "course": {r["id"]:len(r["hus"]) for r in read(course)}}
    population = {k:dict(tickets=len(v), units=sum(v.values()), max_units_per_ticket=max(v.values()),
                         at_least_53=sum(n >= 53 for n in v.values()))
                  for k,v in counts.items()}
    raw = batch/"raw/boundary"
    witnesses = {}
    for w in read(raw/"witnesses.json"):
        native = dict(Counter(w["native"].values())) if isinstance(w["native"], dict) else w["native"]
        witnesses[w["units"]] = {"ordered":w["ordered"], "native":native}
    outcomes = read(raw/"outcomes.json")
    entry = {}
    for case, r in outcomes.items():
        replay = read(raw/case/"replay.json")
        actual = Counter(item["cargo_id"] for v in replay["vehicles"] for item in v["loads"])
        assert actual == r["loaded_units"] and actual["CTRL"] == 1
        assert len(r["engine_source_hashes"]) == 14
        assert r["input_sha256"] == hashlib.sha256((raw/case/"input.xlsx").read_bytes()).hexdigest()
        trucks = [v for v in replay["vehicles"] if v["lane"] == "兰州"]
        assert len(trucks) <= 1
        entry[case] = dict(lane_trips=len(trucks), total_pending=r["summary"]["pending"],
                           total_cents=r["summary"]["cost_cents"], test_lane_units=sum(actual.values())-1)
        if trucks:
            v = trucks[0]
            departure = datetime.fromtimestamp(v["departure"], tz=timezone(timedelta(hours=8)))
            entry[case].update(truck=v["type"], departure=departure.isoformat(),
                               reason=v["dispatch_economics"]["trigger"])
    assert [entry[k]["test_lane_units"] for k in ["single52","single53","split53"]] == [52,0,53]
    assert all(witnesses[n]["native"] == {"pass":13,"report_only":1} for n in [52,53,80])
    data = dict(source_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [billing,course]},
                population=population, witness=witnesses, api=entry)
    with (batch/"tables/recount/paired.csv").open(encoding="utf-8") as f:
        draw(list(csv.DictReader(f)), chart)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
