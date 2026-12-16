"""Synthetic cargo names only. No raw enterprise files are needed."""
from copy import deepcopy
import json

import pytest

from experiments.linyi_service.clues import inspect_names


def ticket(key="demo", **updates):
    return dict(dict(id=key, reason="UNRESOLVED", hard=False, generic=False, signals=[],
                     hint="UNKNOWN", pieces=1, weightG=1000, declaredMm3=30), **updates)


def test_priority_and_scope_preserve_inputs_and_confidentiality():
    labels = ["宽泛占位词", "专门占位词", "吨包托盘", "托盘箱", "工具箱", "背包", "私有占位词", "托盘"]
    cohort = [ticket(f"synthetic-{i}") for i in range(len(labels))]
    cohort[0].update(generic=True, signals=["CABLE_OR_REEL"])
    cohort[1].update(signals=["CABLE_OR_REEL"])
    cohort[-1].update(reason="PACKAGING")
    names = {b["id"]: n for b, n in zip(cohort, labels)}
    before = deepcopy((names, cohort))
    pub, by = inspect_names(names, cohort)
    assert (names, cohort) == before
    assert (pub["n"], pub["unresolved"]) == (8, 7)
    assert [by[k]["group"] for k in names] == [
        "GENERIC", "SPECIAL", "BULK_BAG", "PALLET_WORD", "CASE_WORD", "OTHER_BAG", "REMAINDER", "OUTSIDE",
    ]
    assert all(row == dict(n=1, pieces=1, weightG=1000, declaredMm3=30, singlePiece=1)
               for row in pub["groups"].values())
    assert pub["physicalRelease"] is False and pub["actualCargoVerification"] is None
    assert "synthetic-" not in json.dumps(pub)
    assert "占位词" not in json.dumps([pub, by], ensure_ascii=False)
    assert inspect_names(names, list(reversed(cohort))) == (pub, by)


@pytest.mark.parametrize("name,hint", [
    ("五 金", "COMPACT"), ("工具箱", "AMBIGUOUS"), ("塑料袋", "AMBIGUOUS"),
    ("衣服", "TEXTILE"), ("书籍", "CASE"), ("货架", "SHAPE"), ("未知商品类别", "OTHER"),
    ("五金、衣服", "AMBIGUOUS"), ("纸箱", "AMBIGUOUS"), ("托盘车", "AMBIGUOUS"),
])
def test_work_queue_is_not_a_release(name, hint):
    pub, by = inspect_names({"demo": name}, [ticket()])
    assert by["demo"]["hint"] == hint
    assert pub["physicalRelease"] is False


@pytest.mark.parametrize("name,flag", [
    ("太阳能真空管", "FRAGILE"), ("喷雾器", "CHEMICAL"), ("冷冻食品", "FOOD_COLD"),
    ("机油壶", "LIQUID"), ("Ｕ Ｐ Ｓ", "POWER"), ("吨包", "BULK_BAG"), (None, "MISSING"),
])
def test_risk_flags_also_cover_resolved_rows(name, flag):
    pub, by = inspect_names({"demo": name}, [ticket(reason=None)])
    assert flag in by["demo"]["redFlags"]
    assert pub["risk"]["newOnly"] == 1 and pub["unresolvedRisk"]["n"] == 0


def test_unions_count_each_ticket_once_and_use_strict_mass_threshold():
    cohort = [ticket("a", hard=True, generic=True), ticket("b", generic=True),
              ticket("c", hint="BAG", weightG=160000, pieces=2),
              ticket("d", hint="BAG", weightG=160001, pieces=2)]
    pub, by = inspect_names({"a": "电池喷雾", "b": "玻璃", "c": "纸袋", "d": "布袋"}, cohort)
    assert {"POWER", "CHEMICAL"}.issubset(by["a"]["redFlags"])
    assert not by["c"]["redFlags"] and by["d"]["redFlags"] == ["BULK_BAG"]
    assert [pub["risk"][k] for k in ("hard", "generic", "hardAndGeneric", "anyRed", "newOnly", "union")] == [
        1, 2, 1, 3, 1, 3,
    ]


def test_ambiguity_uses_exact_ratios_and_counts_tickets_not_pairs():
    cohort = [ticket("a"), ticket("b", pieces=2, declaredMm3=60), ticket("c"), ticket("d"),
              ticket("e", declaredMm3=31), ticket("f", pieces=3, declaredMm3=90)]
    names = {"a": "五金", "b": "五 金", "c": "书籍", "d": "衣服", "e": "五金", "f": "书籍"}
    pub, _ = inspect_names(names, cohort)
    a = pub["ambiguity"]
    assert [a[k] for k in ("distinctNames", "repeatedNames", "repeatedTickets", "variedVolumeNames",
                           "variedVolumeTickets", "variedSinglePieceNames", "sameQuantitiesDifferentNames",
                           "sameQuantitiesDifferentFamilies")] == [3, 2, 5, 1, 3, 1, 3, 3]


@pytest.mark.parametrize("names,cohort", [
    ({"demo": "商品", "extra": "货物"}, [ticket(), ticket()]), ({}, [ticket()]),
    ({"demo": "货物"}, [ticket(pieces=False)]), ({"demo": "货物"}, [ticket(weightG=0)]),
])
def test_bad_join_or_invalid_quantity_fails_without_exposing_source(names, cohort):
    with pytest.raises(ValueError):
        inspect_names(names, cohort)
