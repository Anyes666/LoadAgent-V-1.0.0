"""首日固定 F11 CHECK，后续只从早期重合点迁移日量变化。

AP 用于按当地日历日计数。F11 的 scans[0] 仍为估计时刻。
三周历史对全网的代表性有限，整票有放回抽样也会产生同秒重复到货。
"""
from collections import Counter
from datetime import date, timedelta
from random import Random

from experiments.linyi_cargo_evidence.linked_timing import _selected_columns
from experiments.linyi_cargo_fit.history_check import EXCLUDED_STATES, SOURCE_DAY_LIMITS
from experiments.linyi_service import archive as old
from experiments.linyi_warehouse import road


SOURCE_RUN = "RUN_20261215_122001_inputs"
SOURCE_PIN = "059a16fa52bbeccae6b9db0d5b589707688bc74dd71c6145dee89d70c4e14678"
ANCHOR = date(2026, 4, 1)
FIRST_THURSDAY = date(2025, 7, 3)
DEV_SEED = 20261215
RESERVED_SEED = 9031729
DAY = 86400
COLUMNS = {3: "运单号", 7: "目的网点", 8: "运单状态", 40: "开单时间", 41: "装车时间", 42: "入库时间"}


def _pin(label, path, expected, origin=None):
    old.check(old.digest(path) == expected, "demand source mismatch " + label)
    return path


def _templates():
    public, private, manifest = old.parent(SOURCE_RUN, "inputs")
    _pin("service manifest", public / "manifest.json", SOURCE_PIN)
    payload = old.read(_pin("CHECK", private / "inputs.json", manifest["private_hashes"]["inputs.json"]))
    rows = payload["variants"]["check"]
    templates = {r["id"]: r for r in rows}
    old.check(payload["day"] == ANCHOR.isoformat() and len(rows) == len(templates) == 1399
              and all(r["lane"] == r["stop"][:3] for r in rows), "CHECK cohort")
    return templates


def _history(spec, sha):
    source = spec["source"]
    path = (road.ENTERPRISE / spec["file"]).resolve()
    old.check(path.parent == road.ENTERPRISE.resolve() and spec["sha256"] == sha,
              "controlled history " + source)
    n = 0
    for number, row in _selected_columns(source, path, sha, spec["sheet"], COLUMNS):
        if number not in spec["nonrecord_rows"]:
            n += 1
            yield row
    old.check(n == spec["valid"], "waybill coverage " + source)


def _screen(source, status, opened, loaded, inbound):
    """互斥排除原因。缺失装车不据此排除，已有装车记录则必须可比较。"""
    if str(status).strip() in EXCLUDED_STATES:
        return "cancelled"
    start, end = SOURCE_DAY_LIMITS[source]
    issued, ap, ao = map(road._registration_clock, (opened, inbound, loaded))
    if issued is None or not date(2025, 7, start) <= issued.date() <= date(2025, 7, end):
        return "bad_open"
    if ap is None or (loaded not in ("", None) and ao is None):
        return "bad_clock"
    if ap < issued:
        return "before_open"
    if ao is not None and ap > ao:
        return "after_load"
    if ap.date() > date(2025, 7, 27):
        return "outside_window"
    return ap.date()


def _aggregate(sources, points):
    seen, stops = set(), set()
    daily, all_rows, matched = Counter(), Counter(), Counter()
    for source, rows in sources:
        for key, destination, status, opened, loaded, inbound in rows:
            key = str(key or "").strip()
            old.check(key and key not in seen, "missing or duplicate waybill")
            seen.add(key)
            result = _screen(source, status, opened, loaded, inbound)
            bucket = "eligible" if isinstance(result, date) else result
            all_rows[bucket] += 1
            if destination in points:
                matched[bucket] += 1
                if isinstance(result, date):
                    stops.add(points[destination])
                    daily[result] += 1
    return daily, dict(waybills=len(seen), all_counts=dict(all_rows), matched_counts=dict(matched),
                       matched_stops=len(stops), matched_lanes=len({p[:3] for p in stops}))


def calibrate():
    """只读校准。可归档汇总计数及哈希，不输出运单、原网点、映射或逐票时刻。"""
    templates = _templates()
    stops = {r["stop"] for r in templates.values()}
    fit = old.read(_pin("fit", road.FIT / "manifest.json", road.FIT_PIN))
    hashes = fit["data_hash"]
    inventory = old.read(_pin("inventory", old.ROOT / road.INVENTORY, hashes["r32_inventory"]))
    specs = {r["source"]: r for r in inventory}
    points = {k: v for k, v in road._point_map(_pin, hashes).items() if v in stops}
    sources = ((k, _history(specs[k], hashes[k])) for k in SOURCE_DAY_LIMITS)
    daily, evidence = _aggregate(sources, points)
    old.check(len(daily) == 27 and FIRST_THURSDAY.weekday() == (ANCHOR.weekday() + 1) % 7,
              "incomplete support or weekday mismatch")
    # 开单覆盖 7/1–27。去掉两端后，从首个周四起只用完整周，避免末周截短。
    weeks = [[daily[FIRST_THURSDAY + timedelta(days=7*w+i)] for i in range(7)] for w in range(3)]
    params = dict(weekly_counts=weeks, template_digest=old.canonical(templates))
    evidence.update(
        sha256={k: hashes[k] for k in (*SOURCE_DAY_LIMITS, "r32_inventory", "stop_mapping")},
        source_run=SOURCE_RUN, manifest_sha256=SOURCE_PIN, params_sha256=old.canonical(params),
        anchor=ANCHOR.isoformat(), anchor_n=len(templates), anchor_stops=len(stops),
        anchor_lanes=len({r["lane"] for r in templates.values()}), measured_anchor_scans=0,
        ap_days=len(daily), ap_start=min(daily).isoformat(), ap_end=max(daily).isoformat(),
        fit_start=FIRST_THURSDAY.isoformat(), fit_end=(FIRST_THURSDAY + timedelta(days=20)).isoformat(),
        fit_n=sum(map(sum, weeks)), weekly_counts=weeks,
        screen="去掉非明细、撤销和无效时钟，开单≤AP，若有 AO 则 AP≤AO。仅目的网点标签精确重合。",
        sampling="按周四至周三整周有放回抽日量，用三周日均量归一至首日票数，四舍五入。"
                 "从 F11 等概率有放回抽整票并保留估计到货时分秒。",
        limits="仅迁移小样本日量波动，可能放大全网方差。未验证同源部门、季节性或跨周关联。"
               "首日已查看，后续为合成需求，重复模板可同秒到货。",
        development_seed=DEV_SEED, prefix_days=[7, 14, 30], reserved_synthetic_seed=RESERVED_SEED,
        independent_enterprise_holdout=False)
    return params, evidence


def generate(templates, params, days, seed):
    """输出按到货秒、实例键排序的引用。所有货物、费用和作业属性统一查 base。"""
    old.check(type(days) is int and 1 <= days <= 30 and type(seed) is int, "demand horizon or seed")
    old.check(seed != RESERVED_SEED, "reserved synthetic holdout")
    old.check(templates and old.canonical(templates) == params["template_digest"], "template identity")
    weeks = params["weekly_counts"]
    old.check(len(weeks) == 3 and all(len(w) == 7 and all(type(n) is int and n > 0 for n in w)
                                     for w in weeks), "invalid daily support")
    total = sum(map(sum, weeks))
    seconds = {}
    for key, row in templates.items():
        scans = row.get("scans")
        old.check(isinstance(key, str) and key and row["id"] == key and scans
                  and type(scans[0]) is int and 0 <= scans[0] < DAY, "invalid first scan or key")
        seconds[key] = scans[0]
    keys = sorted(seconds)
    out = [dict(id=k, base=k, day=0, arrival_s=seconds[k]) for k in keys]
    volume, tickets = Random(f"weekly:{seed}"), Random(f"ticket:{seed}")
    for day in range(1, days):
        offset = (day - 1) % 7
        if offset == 0:
            week = volume.choice(weeks)
        count = (len(keys) * week[offset] * 21 + total // 2) // total
        for index in range(1, count + 1):
            base = tickets.choice(keys)
            uid = f"D{day:02d}-{index:04d}"
            old.check(uid not in templates, "synthetic key collision")
            out.append(dict(id=uid, base=base, day=day, arrival_s=day*DAY + seconds[base]))
    return sorted(out, key=lambda r: (r["arrival_s"], r["id"]))
