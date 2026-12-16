"""Purely synthetic paired shape tests. No enterprise input is acquired."""
from copy import deepcopy
from fractions import Fraction
from itertools import product
import json

import pytest

from experiments.linyi_cargo_fit.inputs import OLD, read
from experiments.linyi_cargo_fit.physics import assess
from experiments.linyi_cargo_fit.sensitivity import analyze, _grid
from experiments.linyi_cargo_fit.study import measures


def fixture():
    truck = dict(mm=[6800, 2450, 3000], door_mm=[2400, 2900], payload_g=10_000_000,
                 limit_mm3=49_980_000_000)
    inputs = dict(generic_ratio=[1, 1, 1], max_volume_rounding_pct=1, equipment=read(OLD / "settings.json")["unit"],
                  vehicles={"demo": truck}, scene={"geom": {"slotLimit": 7}}, alias={}, shapes={"base": {}})
    rows = []
    for i, edge in enumerate((401, 205, 201, 100, 450), 1):
        key, ticket = f"source-{i}", f"alias-{i}"
        qty = dict(pieces=i, weight_g=i*10000 + 1, declared_mm3=i*edge**3)
        item = dict(**qty, mm=[edge]*3, mass_groups=[dict(grams=10001, count=1), dict(grams=10000, count=i-1)],
                    basis="generic_list", review_rounding=False, stop="L01-P01", outer_mm3=qty["declared_mm3"])
        inputs["alias"][key] = ticket
        inputs["shapes"]["base"][key] = item
        checks, _ = assess(item, inputs["equipment"], inputs["vehicles"], 7)
        rows.append(dict(ticket=ticket, narrow=i!=5, check=checks, **qty))
    return inputs, rows


def test_paired_membership_and_nominal_only():
    inputs, rows = fixture()
    snapshot = deepcopy((inputs, rows))
    result = analyze(inputs, rows)
    assert (inputs, rows) == snapshot
    assert "alias-" not in json.dumps(result) and "source-" not in json.dumps(result)
    assert result["pool"] == measures(rows[:4])
    assert all(not r["check"]["strict_pack"] for r in rows[:2])
    assert result["baseline"] == measures(rows[:2])
    assert result["intersection"] == measures(rows[:1])
    assert result["union"] == measures(rows[:3])
    assert result["flips"] == measures(rows[1:3])
    assert result["always_fail"] == result["review_rounding_any"] == measures(rows[3:4])
    cells = {(c["depth_pct"], c["width_pct"]): c for c in result["grid"]}
    assert len(result["grid"]) == 9 and set(cells) == set(product((90, 100, 110), repeat=2))
    assert cells[100, 100]["flips"] == measures([])
    assert cells[100, 90]["gained"] == measures(rows[2:3])
    assert cells[90, 100]["lost"] == measures(rows[1:2])
    for c in cells.values():
        for k, v in result["baseline"].items():
            assert c["nominal"][k] == v + c["gained"][k] - c["lost"][k]
            assert c["flips"][k] == c["gained"][k] + c["lost"][k]


def test_fractional_ratios_and_flagged_tickets_stay_in_pool():
    assert next(_grid([1.001, 1.003, 1])) == (90, 90, (Fraction(9009, 10), Fraction(9027, 10), 1000))
    inputs, rows = fixture()
    inputs["max_volume_rounding_pct"] = 0
    result = analyze(inputs, rows)
    assert result["intersection"] == measures(rows[:1])
    assert result["grid"][0]["nominal_review_rounding"] == measures(rows[:1])


def test_same_count_baseline_substitution_rejected():
    inputs, rows = fixture()
    rows[1]["check"]["nominal_pack"], rows[2]["check"]["nominal_pack"] = False, True
    with pytest.raises(ValueError, match="baseline membership"):
        analyze(inputs, rows)
