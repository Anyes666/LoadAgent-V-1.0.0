"""The membership mapping must not award partial credit to a multi-pallet order."""
from copy import deepcopy
import pytest
from experiments.linyi_cargo_evidence.combine import CHECKS, collapse, select


def samples():
    base = dict(narrow=True, pieces=3, weight_g=7000, declared_mm3=10000,
                check=dict(mm=[400,320,260], nominal_pack=True, unit_count=2, label_ok=True, index_ok=True))
    orders = [dict(base,ticket=t) for t in ("A","B")]
    units = [dict(unit=i,ticket=t,pieces=i,article_mm=base["check"]["mm"]) for t in ("A","B") for i in (1,2)]
    records = []
    for n in (1,2):
        exams = {k:dict(status="PASS") for k in CHECKS}
        if n == 2:
            exams["grip_boxes"]["status"] = "FAIL"
        records.append(dict(article_mm=base["check"]["mm"], pieces=n, checks=exams,
                       status="FAIL" if n == 2 else "PASS",
                       native=dict(status="PASS",completed=["ISSUE","ASSEMBLE","RECYCLE","FILM"],
                                   stage_durations_s=dict(ISSUE=21, ASSEMBLE=15*n+4, RECYCLE=34, FILM=67)),
                       piece_results=[dict(piece=j+1,status="PASS") for j in range(n)]))
    return orders, units, dict(passed=1,cases=records)


def test_aggregate_requires_every_gauge_per_ticket():
    orders, units, result = samples()
    params = select(orders, units)
    assert len(params[2]) == 2
    summary, mapping = collapse(*params, result)
    assert summary["mapped"]["gauged_units_pass"] == 2
    assert summary["mapped"]["dynamic_all_units"]["tickets"] == 0
    assert summary["mapped"]["static_pass_dynamic_fail"] == 2
    assert not any(v["all_units_pass"] or v["physical_release"] for v in mapping)


def test_invalid_torn_or_cross_mapped_records_are_rejected():
    orders, units, result = samples()
    for broken in (units[1:], units+[units[0]], [dict(u,pieces=2) for u in units]):
        with pytest.raises(ValueError):
            select(orders,broken)
    for bad in (dict(result,cases=list(reversed(result["cases"]))),dict(result,passed=2)):
        with pytest.raises(ValueError):
            collapse(*select(orders,units),bad)
    missing = deepcopy(result)
    del missing["cases"][1]["checks"]["label"]
    with pytest.raises(ValueError):
        collapse(*select(orders,units),missing)


def test_no_partial_approval_for_incomplete_kinematics():
    orders, units, result = samples()
    result["cases"][0]["checks"]["label"]["status"] = "NOT_RUN"
    with pytest.raises(ValueError):
        collapse(*select(orders,units),result)
    result["cases"][0]["status"] = "FAIL"
    result["passed"] = 0
    out, _ = collapse(*select(orders,units),result)
    assert out["checks"]["label"]["NOT_RUN"] == 1
    assert out["mapped"]["gauged_units_pass"] == 0
