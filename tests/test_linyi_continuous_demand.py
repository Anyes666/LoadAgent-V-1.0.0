"""Small synthetic fixtures only. Do not read controlled sources in the unit suite."""
from collections import Counter
from datetime import date

import pytest

from experiments.linyi_continuous import demand


def test_ap_local_date_exact_overlap_and_mutually_exclusive_filters():
    opened = "2025-07-01 23:59:00"
    late = "2025-07-02 00:00:00"
    rows = [
        ("a", "target", "已入库", opened, None, late),
        ("b", "target", "已签收", opened, opened, opened),
        ("c", "target ", "已签收", opened, late, late),
        ("d", "target", "已取消", opened, None, None),
        ("e", "target", "已签收", opened, None, None),
        ("f", "target", "已签收", opened, opened, late),
        ("g", "target", "已签收", late, None, opened),
        ("h", "target", "已签收", opened, None, "2025-07-28 14:00:00"),
        ("i", "target", "已签收", "2025-07-05 10:00:00", None, late),
        ("j", "target", "已签收", opened, "unknown", late),
    ]
    daily, summary = demand._aggregate([("F01", rows)], {"target": "L02-P01"})
    assert daily == {date(2025, 7, 1): 1, date(2025, 7, 2): 1}
    assert summary["matched_counts"] == dict(eligible=2, cancelled=1, bad_clock=2, after_load=1,
                                             before_open=1, outside_window=1, bad_open=1)
    assert sum(summary["all_counts"].values()) == summary["waybills"] == 10
    assert summary["matched_lanes"] == summary["matched_stops"] == 1
    with pytest.raises(ValueError, match="duplicate"):
        demand._aggregate([("F01", rows), ("F02", rows)], {})


def test_weekday_alignment_and_small_sample_prefixes():
    assert demand.FIRST_THURSDAY.weekday() == demand.ANCHOR.weekday() + 1 == 3
    templates = {k: dict(id=k, scans=[s], units=[{"pieces": 10+s}])
                 for k, s in zip("abcd", [0, 1, 1, 86399])}
    # Mean support is 4, so daily counts equal the sampled historical block.
    weeks = [[1, 2, 3, 4, 5, 6, 7], [4]*7, [7, 6, 5, 4, 3, 2, 1]]
    params = dict(template_digest=demand.old.canonical(templates), weekly_counts=weeks)
    path = demand.generate(templates, params, 30, 12)
    assert path == sorted(path, key=lambda r: (r["arrival_s"], r["id"]))
    assert len({r["id"] for r in path}) == len(path)
    assert [(r["id"], r["base"]) for r in path if not r["day"]] == [(k, k) for k in "abcd"]
    for r in path:
        assert divmod(r["arrival_s"], demand.DAY) == (r["day"], templates[r["base"]]["scans"][0])
        assert r.keys() == {"id", "base", "arrival_s", "day"}
    counts = Counter(r["day"] for r in path)
    assert set(counts) == set(range(30))
    for first in (1, 8, 15, 22):
        assert [counts[first+i] for i in range(7)] in weeks
    for n in (1, 7, 14, 30):
        reordered = dict(reversed(list(templates.items())))
        assert demand.generate(reordered, params, n, 12) == [r for r in path if r["day"] < n]
    assert demand.generate(templates, params, 30, 17) != path
    templates["a"]["units"][0]["pieces"] += 1
    with pytest.raises(ValueError, match="identity"):
        demand.generate(templates, params, 7, 12)


def test_invalid_or_reserved_inputs_fail_closed():
    templates = {"t": dict(id="t", scans=[0])}
    params = dict(template_digest=demand.old.canonical(templates), weekly_counts=[[1]*7]*3)
    for days, seed in ((0, 12), (31, 12), (True, 12), (7, demand.RESERVED_SEED)):
        with pytest.raises(ValueError):
            demand.generate(templates, params, days, seed)
    with pytest.raises(ValueError, match="support"):
        demand.generate(templates, dict(params, weekly_counts=[[1]*6 + [0]]*3), 2, 12)
    for key, seconds in (("t", -1), ("t", 86400), ("D01-0001", 1)):
        invalid = {key: dict(id=key, scans=[seconds])}
        with pytest.raises(ValueError, match="key"):
            demand.generate(invalid, dict(params, template_digest=demand.old.canonical(invalid)), 2, 12)
