"""Retrospective July 2025 clock-v1 masking check. Return aggregates only."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
START, CUT, END = datetime(2025, 7, 1), datetime(2025, 7, 21), datetime(2025, 7, 28)
SEEDS = (101, 202, 303)


class Record(NamedTuple):
    key: str
    opened: datetime
    inbound: datetime | None
    loaded_before: bool | None


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _coverage(rows):
    known = [r for r in rows if r.inbound is not None]
    return dict(tickets=len(rows), known_inbound=len(known), missing_inbound=len(rows) - len(known),
                negative_lag=sum(r.inbound < r.opened for r in known),
                loaded_before_inbound=sum(r.loaded_before is True for r in rows),
                load_order_unknown=sum(r.loaded_before is None for r in rows))


def _fit(train):
    groups = [[] for _ in range(4)]
    for r in train:
        _check(START <= r.opened < CUT, "training opening date")
        if r.inbound is None or not r.opened <= r.inbound < CUT:
            continue
        lag = (r.inbound - r.opened).total_seconds()
        _check(lag.is_integer(), "non-integral clock-v1 lag")
        groups[r.opened.hour // 6].append(int(lag))
    overall = sorted(lag for group in groups for lag in group)
    _check(overall, "empty visible training pool")
    return [sorted(group) for group in groups], overall


def _draw(key, opened, seed, groups, overall):
    pool = groups[opened.hour // 6]
    if len(pool) < 30:
        pool = overall
    digest = hashlib.sha256(f"clock-v1|{seed}|{key}".encode()).hexdigest()
    return opened + timedelta(seconds=pool[int(digest, 16) % len(pool)])


def _counts(actual, estimated, step):
    # Fixed calendar bins include zeros. Report spillover separately, never clamp it.
    n = (END - CUT) // step
    obs, pred = (Counter((t - CUT) // step for t in values) for values in (actual, estimated))
    errors = [abs(pred[i] - obs[i]) for i in range(n)]
    peak = max(obs[i] for i in range(n))
    predicted = max(pred[i] for i in range(n))
    return dict(bins=n, absolute_error_sum=sum(errors), mae=sum(errors) / n,
                max_absolute_error=max(errors), observed_peak=peak, estimated_peak=predicted,
                peak_bias=predicted - peak,
                common_peak_bin=bool(peak and predicted and any(
                    obs[i] == peak and pred[i] == predicted for i in range(n))))


def _score(test, estimates):
    pairs = [(r.inbound, estimates[r.key]) for r in test if r.inbound is not None]
    _check(pairs, "no recorded target times")
    actual, estimated = zip(*pairs)
    errors = sorted(abs((p - a).total_seconds()) for a, p in pairs)
    n = len(errors)
    hit = sum(e <= 300 for e in errors)
    cells = Counter((8 <= a.hour < 16, 8 <= p.hour < 16) for a, p in pairs)
    tp, tn = cells[True, True], cells[False, False]
    fp, fn = cells[False, True], cells[True, False]
    return dict(tickets=len(test), scored=n, median_absolute_error_s=median(errors),
                p95_absolute_error_s=errors[(95 * n - 1) // 100],
                within_5min=hit, within_5min_fraction=hit / n,
                window=dict(observed=tp + fn, estimated=tp + fp, tp=tp, tn=tn,
                            fp=fp, fn=fn, bias=fp - fn),
                observed_outside_calendar=sum(not CUT <= t < END for t in actual),
                estimated_outside_calendar=sum(not CUT <= t < END for t in estimated),
                daily=_counts(actual, estimated, timedelta(days=1)),
                hourly=_counts(actual, estimated, timedelta(hours=1)))


def _mask(rows):
    _check(len({r.key for r in rows}) == len(rows), "duplicate key")
    _check(all(START <= r.opened < END for r in rows), "opening outside July 1-27")
    train = [r for r in rows if r.opened < CUT]
    test = [r for r in rows if r.opened >= CUT]
    groups, overall = _fit(train)
    opened = {r.key: r.opened for r in test}
    predictions = {str(seed): {key: _draw(key, stamp, seed, groups, overall)
                                for key, stamp in opened.items()} for seed in SEEDS}
    return dict(
        scope="2025-07 F01-F07 matched development cohort, retrospective, not independent",
        target="warehouse_in_record only, neither verified physical scans nor 2026 validation",
        split="UTC+08:00 opening day 01-20 train, 21-27 mask. Train inbound before July 21 only",
        method="clock-v1 sorted nonnegative integer seconds, 6h opening groups, n<30 global fallback",
        scoring="All known targets. Nearest-rank P95. Daily [08,16) by local time. Bias = estimate - record",
        calendar="July 21-27, zero-filled calendar days and hours, same opening cohort",
        all=_coverage(rows), train=_coverage(train), test=_coverage(test),
        fit_n=len(overall), training_inbound_after_cutoff_inclusive=sum(
            r.inbound is not None and r.inbound >= CUT for r in train),
        train_group_n=[len(g) for g in groups],
        test_group_n=[sum(t.hour // 6 == i for t in opened.values()) for i in range(4)],
        fallback_tickets=sum(len(groups[t.hour // 6]) < 30 for t in opened.values()),
        opening_only=_score(test, opened),
        per_seed={seed: _score(test, values) for seed, values in predictions.items()})


def build() -> tuple[dict, dict[str, tuple[Path, str]]]:
    """Read only the pinned development archive. Do not persist inputs or ticket predictions."""
    inputs = {}

    def pin(alias, path, expected=None):
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        _check(expected is None or digest == expected, "clock mask input mismatch " + alias)
        inputs["clock_mask_" + alias] = (path, digest)
        return data

    cfg = json.loads(pin("config", ROOT / "experiments/linyi_v21/development.json"))
    folder = ROOT.parent / "企业数据" / cfg["source_dir"]
    manifest = json.loads(pin("manifest", folder / "manifest.json", cfg["reference_hashes"]["manifest"]))
    clock = json.loads(pin("clock", folder / "clock_manifest.json", cfg["reference_hashes"]["clock"]))
    _check(clock["source"] == inputs["clock_mask_manifest"][1] and clock["seeds"] == list(SEEDS),
           "clock-v1 parent or seeds")
    pin("recipe", ROOT / "acceptance/临沂V21_RSX设计核对_20261213_203117/时间补全命令.txt")

    def records(alias, name):
        raw = pin(alias, folder / name, manifest["outputs"][name])
        return (json.loads(line) for line in raw.splitlines())

    orders = list(records("orders", "orders_2025.jsonl"))
    keys = {e["id"] for e in orders}
    links = [e for e in records("links", "private_link.jsonl") if e["id"] in keys]
    _check(len(keys) == len(orders) == len(links) == 1769
           and {e["id"] for e in links} == keys
           and {e["source"] for e in links} == {f"F{i:02d}" for i in range(1, 8)}, "2025 cohort")
    stats = manifest["result"]["2025"]
    for field, label in (("candidate_stop_id", "按点"), ("lane_id", "按线")):
        _check(Counter(e[field] for e in orders) == stats[label], "network mismatch")
    flags = {}
    for e in records("audit", "audit_only.jsonl"):
        if e["id"] in keys:
            _check(e["id"] not in flags, "duplicate audit key")
            flags[e["id"]] = e["loaded_before_recorded_inbound"]
    _check(flags.keys() == keys, "missing audit key")
    rows = [Record(e["id"], datetime.fromisoformat(e["opened"]),
                   datetime.fromisoformat(e["warehouse_in_record"]) if e["warehouse_in_record"] else None,
                   flags[e["id"]]) for e in orders]
    summary = _mask(rows)
    summary.update(source_openings=stats["统计"]["开单总数"], lanes=len(stats["按线"]), stops=len(stats["按点"]))
    return summary, inputs
