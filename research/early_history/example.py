"""Make a fully artificial, deterministic forecast fixture with Python 3.10+."""
from collections import defaultdict
import csv
import io
import json
from pathlib import Path
from random import Random
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
CONTRACT = json.loads((ROOT / "config/booking_v1.json").read_text(encoding="utf-8"))
AREAS = CONTRACT["province_universe"][:3]  # Arbitrary public codes.
METRICS = ("order_count", "item_quantity", "weight_kg", "outer_volume_m3")


def generate(day):
    """Quarter-hour events. Neither probabilities nor amounts use enterprise records."""
    rng = Random(791 + day)
    events = []
    for minute in range(480, 961, 15):
        for offset, area in enumerate(AREAS):
            if minute not in (480, 960) and rng.random() < 0.4 + 0.12 * offset:
                continue
            events.append((minute, area, (1, rng.randint(1, 7), rng.randint(12, 900),
                                         rng.randint(1, 40) / 10)))
    # Force independent tests for missing measurement and unknown destination.
    events.extend([(615, AREAS[0], (1, 5, None, 3.5)), (735, None, (1, 2, 77, 0.3))])
    return events


def window(events, low, high, area):
    observed = [0] * 4
    missing = [0] * 4
    unknown = 0
    for minute, code, values in events:
        if not low < minute <= high:
            continue
        if code is None:
            unknown += 1
        elif code == area:
            for i, value in enumerate(values):
                if value is None:
                    missing[i] += 1
                else:
                    observed[i] += value
    return unknown, [round(x, 4) for x in observed], missing


def sample(events, day, t, area):
    row = dict(is_synthetic_event=True, day=day, split="train" if day < 6 else "test",
               X_province_code=area, X_weekday=day % 7, X_hour=t // 60, X_minute=t % 60,
               X_minutes_since_midnight=t)
    for h in CONTRACT["history_windows_minutes"]:
        unknown, obs, missing = window(events, t-h, t, area)
        prefix = f"X_hist_{h}m_"
        row[prefix + "unmapped_order_count_any_province"] = unknown
        for i, key in enumerate(METRICS):
            row[prefix + key + "_observed"] = obs[i]
            if i:
                row[prefix + key + "_missing_count"] = missing[i]
    for h in CONTRACT["forecast_horizons_minutes"]:
        unknown, obs, missing = window(events, t, t+h, area)
        for i, key in enumerate(METRICS):
            label = f"y_{h}m_{key}"
            ok = unknown == 0 and missing[i] == 0
            row["mask_" + label] = ok
            row[label] = obs[i] if ok else None
    return row


def examples():
    for day in range(8):
        events = generate(day)
        for t in range(600, 901, 15):
            for area in AREAS:
                yield sample(events, day, t, area)


def fixture(rows):
    buf = io.StringIO()
    keys = (["is_synthetic_event", "day", "split"] + CONTRACT["feature_columns"] +
            CONTRACT["target_columns"] + list(CONTRACT["target_mask_columns"].values()))
    writer = csv.DictWriter(buf, fieldnames=keys, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def compare(rows, target):
    """Score only held-out synthetic days. All group statistics use earlier days."""
    groups = defaultdict(list)
    errors = defaultdict(list)
    for r in rows:
        if r["mask_" + target] and r["split"] == "train":
            groups[r["X_province_code"], r["X_hour"]].append(r[target])
    suffix = target.removeprefix("y_30m_")
    for r in rows:
        if r["mask_" + target] and r["split"] == "test":
            history = groups[r["X_province_code"], r["X_hour"]]
            estimates = {"zero": 0, "recent_60m": r[f"X_hist_60m_{suffix}_observed"] / 2,
                         "province_hour_median": median(history), "province_hour_mean": mean(history)}
            for name, p in estimates.items():
                errors[name].append(abs(p - r[target]))
    return {name: round(mean(e), 6) for name, e in errors.items()}


if __name__ == "__main__":
    data = list(examples())
    print("Synthetic only:", len(data), "windows")
    for target in ("y_30m_outer_volume_m3", "y_30m_weight_kg"):
        print(target, "MAE", compare(data, target))
