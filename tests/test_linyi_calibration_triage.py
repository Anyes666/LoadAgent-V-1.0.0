"""Synthetic signals only. No enterprise files or simulation runs."""
from copy import deepcopy
import json

import pytest

from experiments.linyi_calibration import triage


def bill(key="demo", *, path="ORDINARY", hard=False, generic=False, hint="OTHER", form="UNKNOWN"):
    return dict(id=key, path=path, send=path in {"ORDINARY", "SPECIAL"}, hard=hard, generic=generic,
                flags=[], clues=dict(hint=hint, oldHint=form, oldSignals=[], redFlags=[]))


@pytest.mark.parametrize("value,signal", [
    ("冷藏包", "PERISHABLE"), ("草 莓", "FRUIT_TERM"), ("山楂", "FRUIT_TERM"),
    ("禽蛋", "PERISHABLE"), ("外箱装香肠", "FOOD"), ("玻璃-酒瓶", "GLASS_CONTAINER"),
    ("仿玻璃瓶配件", "FRAGILE"), ("不可堆叠", "FRAGILE"), ("液体", "LIQUID"),
    ("清洁剂", "CHEMICAL"), ("Ｕｐｓ附件", "ENERGY"), ("高压附件", "SPECIAL"),
    (None, "MISSING"), (" 、 ", "MISSING"),
])
def test_added_risk_vetoes_even_prior_fixture_or_ambiguous_words(value, signal):
    q = bill(path="SPECIAL", form="BAG", hint="AMBIGUOUS")
    private, public = triage._screen([q], {"demo": value})
    assert private["demo"]["hold"] is True
    assert signal in private["demo"]["evidence"]
    assert public["bySignal"][signal]["oldPath"]["SPECIAL"] == 1
    assert public["newHold"] == public["oldSendNowHeld"] == 1


def test_overlap_old_barrier_crosstab_and_non_disclosure(monkeypatch):
    rows = [bill("synthetic-a", path="BLOCKED", hard=True),
            bill("synthetic-b"), bill("synthetic-c", path="EXTERNAL"),
            bill("synthetic-d", path="BLOCKED", hard=True), bill("synthetic-e", path="SPECIAL", form="LONG")]
    rows[3]["flags"] = ["FRESH"]
    names = dict(zip((q["id"] for q in rows), ["保密甲", "保密乙冷冻水果玻璃瓶", "保密丙气瓶", "保密丁", "保密戊"]))
    before = deepcopy((rows, names))
    monkeypatch.setattr(triage, "_source", lambda templates, index: names)
    private, public = triage.classify(rows, {})
    assert before == (rows, names)
    assert (private, public) == triage.classify(rows[::-1], {})
    assert private["synthetic-a"]["family"] == "LEGACY_HOLD"
    assert private["synthetic-d"]["family"] == "PERISHABLE"
    assert public["n"] == 5 and public["hold"] == 4 and public["oldHard"] == public["newHold"] == 2
    assert public["oldSend"] == 2 and public["oldSendNowHeld"] == 1
    assert sum(v["n"] for v in public["byFamily"].values()) == public["n"]
    assert sum(v["n"] for v in public["bySignal"].values()) > public["n"]
    assert public["bySignal"]["GLASS_CONTAINER"]["oldSendNowHeld"] == 1
    assert public["physicalRelease"] is False and public["verifiedHandoffs"] is None
    assert "synthetic-" not in json.dumps(public)
    assert "保密" not in json.dumps((public, private), ensure_ascii=False)


@pytest.mark.parametrize("hint,form,generic,expected", [
    ("AMBIGUOUS", "BAG", True, "GENERIC"), ("AMBIGUOUS", "CASE_HINT", False, "AMBIGUOUS"),
    ("AMBIGUOUS", "BAG", False, "BAG"), ("OTHER", "ODD", False, "ODD"),
    ("SHAPE", "UNKNOWN", False, "SHAPE"), ("COMPACT", "UNKNOWN", False, "COMPACT"),
])
def test_non_veto_classes_remain_review_only(hint, form, generic, expected):
    q = bill(hint=hint, form=form, generic=generic)
    item = triage._classify_one(q, "模拟件")
    assert item["hold"] is False and item["family"] == expected
    assert item["reason"].endswith(("REQUIRED", "REVIEW"))


def test_refuse_incomplete_or_mutated_joins_before_workbook_access():
    with pytest.raises(ValueError, match="冻结"):
        triage.classify([bill()], {"demo": {"row": 3}})
    with pytest.raises(ValueError, match="一一对应"):
        triage._screen([bill(), bill()], {"demo": "样品", "extra": "样品"})
