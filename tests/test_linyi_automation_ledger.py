"""Business counterexamples against actual LY-AUTO-2 native teaching ledgers."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from experiments.linyi_automation import fixture

from experiments.linyi_automation.accounting import margin, overdue, waits_for_trip
from experiments.linyi_automation.ledger_review import review, cases_match


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def native():
    selected = ROOT / "acceptance/临沂自动化仓_20261214_010500/原生运行选择.json"
    explicit = os.environ.get("LY_AUTOMATION_NATIVE")
    if explicit:
        folder = Path(explicit)
    elif selected.is_file():
        pointer = json.loads(selected.read_text("utf8"))["Audit"]
        batch = ROOT / "artifacts/linyi_automation" / pointer
        meta = json.loads((batch / "manifest.json").read_text("utf8"))
        if meta["status"] != "SUCCESS":
            pytest.fail("selected native run did not complete")
        folder = batch / meta["native"]
    else:
        pytest.skip("set LY_AUTOMATION_NATIVE to an actual PLE audit result directory")
    scene = json.loads((folder / "parameters.json").read_text("utf8"))
    ledgers = {case["id"]: json.loads((folder / (case["id"] + ".json")).read_text("utf8"))
               for case in scene["cases"]}
    # Historical native ledgers must use the archived labels and their pinned source.
    # Keep this mapping local to the test. Never relabel or rewrite a native result.
    with pytest.MonkeyPatch.context() as original:
        scope = os.environ.get("LY_RESEARCH_ARCHIVE")
        if scope is not None:
            root = Path(scope).resolve(strict=True)
            base = root / "experiments/linyi_foundation/scene.json"
            audit_scene = root / "experiments/linyi_automation/scene.json"
            assert fixture.digest(base) == fixture.UPSTREAM
            assert fixture.digest(audit_scene) == "d1e0ed9c0ac97f913b73453c177e6328a71eca8946452dfea90d38429e37e22f"
            assert scene == fixture.read(audit_scene)
            original.setattr(fixture, "PRIOR", base)
        yield scene, ledgers


@pytest.fixture
def copied(native):
    scene, ledgers = native
    return scene, deepcopy(ledgers["NORMAL"])


def test_scan_clock_is_strictly_greater_than_48_hours():
    assert overdue(17, 172817, 28800) is False
    assert overdue(17, 172818, 28800) is True
    assert overdue(-144000, -1, 28800) is False
    assert overdue(-144001, -1, 28800) is True


def test_three_waiting_clocks_reconcile_and_preserve_censoring():
    assert waits_for_trip(5, 10, 17, 100) == {
        "vehicle_for_goods_s": 5, "goods_for_vehicle_s": 0, "joint_queue_s": 7,
        "arrival_to_reverse_s": 12, "censored": False}
    assert waits_for_trip(10, 5, 17, 100)["goods_for_vehicle_s"] == 5
    missing = waits_for_trip(-1, 5, -1, 100)
    assert missing["vehicle_for_goods_s"] is None
    assert missing["goods_for_vehicle_s"] == 95 and missing["joint_queue_s"] is None
    assert missing["censored"] is True
    with pytest.raises(Exception, match="未齐备"):
        waits_for_trip(10, 5, 7, 100)


def test_two_margin_bases_cannot_fill_unknown_deductions_or_authorize():
    sample = margin(300200, 263000, 300000)
    assert sample["difference_meets"] is True and sample["reported_meets"] is False
    assert sample["authority"] is False
    assert all(sample[k] is None for k in ("deductions", "penalty_fen", "profit_fen"))
    unknown = margin(None, None, 300000)
    assert unknown["difference_meets"] is None and unknown["reported_meets"] is None


def test_all_nine_real_native_ledgers_and_accounting_remain_unchanged(native):
    scene, records = native
    before = json.dumps([scene, records], ensure_ascii=False)
    stats = {key: review(scene, value) for key, value in records.items()}
    assert cases_match(records, stats) == {"status": "PASS", "cases": 9, "tickets": 360}
    assert before == json.dumps([scene, records], ensure_ascii=False)
    normal = stats["NORMAL"]
    assert normal["handed"] == normal["exited"] == 8
    assert normal["people_s"] == normal["active_s"]["P1"] == 2768
    assert normal["late"] == 0
    assert stats["MAINT"]["late"] == 5
    assert [t["handoff_s"] - t["deadline_s"] for t in stats["MAINT"]["trips"] if t["late"]] == [399]
    assert all(stats[k][v] is None for k in stats for v in ("fee_fen", "penalty_fen", "profit_fen"))


def test_rejects_resource_double_booking(copied):
    scene, ledger = copied
    ledger["holds"].append(ledger["holds"][0][:])
    with pytest.raises(ValueError, match="资源重复占用"):
        review(scene, ledger)


def test_rejects_missing_long_lived_fork_resource(copied):
    scene, ledger = copied
    ledger["holds"] = [v for v in ledger["holds"] if not (v[0] == "F1" and v[1] == "T01" and v[2] == 2328)]
    with pytest.raises(ValueError, match="资源保留缺失"):
        review(scene, ledger)


def test_rejects_cross_trip_whole_order_reassignment(copied):
    scene, ledger = copied
    row = next(v for v in ledger["ops"] if v[0] == "T01" and v[1] == "LOAD")
    row[7] = "S006.1"
    with pytest.raises(ValueError, match="车单"):
        review(scene, ledger)


def test_rejects_partial_loading_presented_as_complete(copied):
    scene, ledger = copied
    ledger["trips"][0][7] -= 1
    with pytest.raises(ValueError, match="部分发运"):
        review(scene, ledger)


def test_rejects_missing_fork_preposition(copied):
    scene, ledger = copied
    row = next(v for v in ledger["ops"] if v[0] == "T01" and v[1] == "POSITION")
    ledger["ops"].remove(row)
    with pytest.raises(ValueError):
        review(scene, ledger)


def test_rejects_fabricated_occupancy_wait(copied):
    scene, ledger = copied
    ledger["waits"][0][4] = "DWS"
    with pytest.raises(ValueError, match="等待原因"):
        review(scene, ledger)


def test_rejects_false_capacity_wait(copied):
    scene, ledger = copied
    ledger["waits"][0][4] = "INLET_FULL"
    with pytest.raises(ValueError, match="容量未满"):
        review(scene, ledger)


def test_rejects_unconfigured_maintenance_wait(copied):
    scene, ledger = copied
    ledger["waits"][0][4] = "MAINTENANCE"
    with pytest.raises(ValueError, match="检修等待"):
        review(scene, ledger)


def test_rejects_stock_creation(copied):
    scene, ledger = copied
    ledger["stock"][1][1] += 1
    with pytest.raises(ValueError, match="库存不守恒"):
        review(scene, ledger)


def test_rejects_unexplained_actor_time(copied):
    scene, ledger = copied
    ledger["waits"].pop(0)
    with pytest.raises(ValueError, match="未解释等待"):
        review(scene, ledger)


def test_rejects_transport_clock_shortcut(copied):
    scene, ledger = copied
    ledger["trips"][0][5] -= 1
    with pytest.raises(ValueError, match="运输与到站签收时钟"):
        review(scene, ledger)


def test_rejects_unknown_cost_filled_with_zero(copied):
    scene, ledger = copied
    ledger["trips"][0][9] = 0
    with pytest.raises(ValueError, match="未知费用"):
        review(scene, ledger)


def test_rejects_new_cost_field_or_release_flag(copied):
    scene, ledger = copied
    ledger["feeFen"] = 0
    with pytest.raises(ValueError, match="账本字段"):
        review(scene, ledger)
    del ledger["feeFen"]
    ledger["release"] = True
    with pytest.raises(ValueError, match="放行标志"):
        review(scene, ledger)


def test_rejects_duplicated_state_event(copied):
    scene, ledger = copied
    ledger["events"].append(ledger["events"][0][:])
    with pytest.raises(ValueError, match="事件漏记"):
        review(scene, ledger)


def test_optimized_python_keeps_business_checks_active(native):
    source = """
import json,sys
from pathlib import Path
from experiments.linyi_automation import fixture
from experiments.linyi_automation.ledger_review import review
scene,ledger,base=json.loads(sys.stdin.read())
fixture.PRIOR=Path(base)
if fixture.digest(fixture.PRIOR) not in {fixture.UPSTREAM,fixture.HANDOVER}: raise SystemExit('base mismatch')
review(scene,ledger)
ledger['release']=True
try:review(scene,ledger)
except ValueError as e:
    if '放行标志' in str(e):raise SystemExit(0)
    raise
raise SystemExit('business checks disappeared under -O')
"""
    scene, records = native
    process = subprocess.run([sys.executable, "-O", "-B", "-X", "utf8", "-c", source], cwd=ROOT,
                             input=json.dumps([scene, records["NORMAL"], str(fixture.PRIOR)]), encoding="utf8",
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    assert process.returncode == 0, process.stdout
