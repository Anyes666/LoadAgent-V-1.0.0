"""LY-VIA 时刻与金额核对仅使用手工构造的 LY-OWN 测试账目。"""
import hashlib
import json
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.linyi_own.verify_cash import verify_case as legacy_verify
from experiments.linyi_viability.cash import verify_case
from test_linyi_own_verify_cash import _example


def _finance(summary, trips, days):
    signatures = [[t[k] for k in ("ref", "call", "baseNet", "baseTickets", "fee")] for t in trips]
    finance = summary["finance"]
    finance["base"] = {k: sum(t[k] for t in trips) for k in finance["base"]}
    base, local, costs = finance["base"], finance["local"], finance["costs"]
    last = max(trips[-1]["exit"], days * 86400)
    shifts = -(-last // 28800)
    salary = shifts * 835200
    labor = local["paidS"] + base["dockLabor"]
    for key in costs.keys() & (base.keys() | local.keys()):
        costs[key] = base[key] if key in base else local[key]
    costs["salary"] = salary
    cost = sum(costs.values())
    revenue = local["net"] + base["baseNet"]
    profit = revenue - cost
    finance.update(lastLocal=last, shifts=shifts, directLabor=labor, revenue=revenue, cost=cost,
                   profit=profit, grossUpper=base["baseGross"] + local["gross"] - cost,
                   directOnly=profit + salary - labor, ifZeroPrior=profit - 300000)
    summary.update(trips=len(trips), passes=len(trips), baseTickets=base["baseTickets"],
                   allService=summary["n"] + base["baseTickets"], minB=min(t["ownB"] for t in trips),
                   baseBatchHash=hashlib.sha256(json.dumps(signatures, separators=(",", ":")).encode()).hexdigest())


def _case(arm, days=1, mixed=None):
    if mixed is None:
        mixed = not arm.endswith("0")
    summary, rows, buses, trips, rate, _ = _example("mixed" if mixed else "base")
    offset = -43200 if arm.startswith("D") else 0
    for trip in trips:
        trip.update(ref="H09", baseScanProxy=0, baseLimitProxy=172800)
        for key in ("call", "arrival", "gate", "dock", "exit"):
            trip[key] += offset
    if mixed:
        for key in ("ready", "call", "exit", "loadStart", "loadEnd"):
            rows[1][key] += offset
    assert not mixed or days == 1
    for day in range(7, days, 7):
        clone = dict(trips[0], day=day)
        for key in ("call", "arrival", "gate", "dock", "exit", "baseScanProxy", "baseLimitProxy"):
            clone[key] += day * 86400
        trips.append(clone)
    _finance(summary, trips, days)
    return summary, rows, buses, trips, rate, days, arm


@pytest.mark.parametrize("arm", ["N0", "N1", "N2", "D0", "D1", "D2"])
def test_verify_six_arms_and_keep_legacy_result_fields(arm):
    args = _case(arm)
    before = deepcopy(args)
    mixed = not arm.endswith("0")
    expected = legacy_verify(*_example("mixed" if mixed else "base"))
    if arm.startswith("D"):
        expected["salary"] -= 835200
        expected["cost"] -= 835200
        expected["profit"] += 835200
    assert verify_case(*args) == expected
    assert args == before


@pytest.mark.parametrize("arm", ["N1", "D2"])
def test_optional_attachment_may_be_empty(arm):
    assert verify_case(*_case(arm, mixed=False))["own"] == 0


@pytest.mark.parametrize("arm", ["N0", "D0"])
def test_solo_arm_rejects_valid_mixed_cash(arm):
    with pytest.raises(ValueError, match=r"trip 0\.ids"):
        verify_case(*_case(arm, mixed=True))


def test_mixed_arm_rejects_more_than_one_distinct_attached_ticket():
    args = _case("D2")
    rows, trips = args[1], args[3]
    rows.append(dict(rows[1], i=2, order="Z"))
    trips[0]["ids"].append(2)
    with pytest.raises(ValueError, match=r"trip 0\.ids"):
        verify_case(*args)


def test_weekly_original_lots_with_missing_and_duplicate_cases():
    args = _case("D0", 30)
    trips = args[3]
    assert [t["day"] for t in trips] == [0, 7, 14, 21, 28]
    assert verify_case(*args)["trips"] == 5
    last = trips.pop()
    with pytest.raises(ValueError, match="机会次数"):
        verify_case(*args)
    trips.append(dict(trips[3]))
    with pytest.raises(ValueError, match="机会日重复"):
        verify_case(*args)
    trips[-1] = dict(last, day=29)
    with pytest.raises(ValueError, match="trip 4"):
        verify_case(*args)


@pytest.mark.parametrize("arm, mutation, reason", [
    ("D1", lambda a: a[3][0].update(ref="H08"), r"trip 0\.ref"),
    ("D1", lambda a: a[3][0].update(baseScanProxy=57600), r"trip 0\.baseScanProxy"),
    ("N1", lambda a: a[3][0].update(baseLimitProxy=172801), r"trip 0\.baseLimitProxy"),
    ("N1", lambda a: a[1][1].update(limit=172901), r"ticket 1\.limit"),
    ("D1", lambda a: a[2][0].update(topup=12126), r"carrier 0\.topup"),
    ("N1", lambda a: a[3][0].update(ownB=328656), r"trip 0\.ownB"),
    ("D1", lambda a: a[0]["finance"].update(profit=0), r"finance\.profit"),
])
def test_reject_single_field_tampering(arm, mutation, reason):
    args = _case(arm)
    mutation(args)
    with pytest.raises(ValueError, match=reason):
        verify_case(*args)


def test_wrong_clock_arm_is_rejected():
    args = _case("N0")
    with pytest.raises(ValueError, match=r"trip 0\.call"):
        verify_case(*args[:-1], "D0")
    with pytest.raises(ValueError, match="arm"):
        verify_case(*args[:-1], "D3")


@pytest.mark.parametrize("extra_second", [0, 1])
def test_original_48_hour_limit_is_inclusive(extra_second):
    args = _case("D1")
    summary, rows, _, trips, _, days, _ = args
    row, trip = rows[1], trips[0]
    finish = 172800 + extra_second
    service = finish - trip["dock"]
    post = -(-(finish - trip["call"]) // 18)
    summary["finance"]["local"]["postWait"] += post - row["postWait"]
    row.update(exit=finish, loadEnd=finish, postWait=post)
    goods = 200 + post
    stop_wait = -(-service * 5 // 3)
    extra = goods + 75 + 2 * post + stop_wait + 4 * service
    # Increase synthetic base revenue and stated margin equally. The designed
    # long load then fails solely if it exceeds the original lot's deadline.
    trip.update(exit=finish, load=service - 415, baseNet=2200000, baseGross=2300000,
                originalMargin=1340000, A=1381952, B=1331952, grossUpper=1483452,
                localDirect=goods, baseWait=2 * post, stopWait=stop_wait,
                dockLabor=2 * service, unloadLabor=2 * service, extra=extra, ownB=1331952 - extra)
    _finance(summary, trips, days)
    if extra_second:
        with pytest.raises(ValueError, match=r"trip 0\.baseLimitProxy"):
            verify_case(*args)
    else:
        assert verify_case(*args)["cashResidual"] == 0


def test_offline_import_with_only_two_source_files(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    shutil.copyfile(repo / "experiments/linyi_viability/cash.py", tmp_path / "cash.py")
    shutil.copyfile(repo / "experiments/linyi_own/verify_cash.py", tmp_path / "verify_cash.py")
    program = """
import importlib.util
import json
import sys
spec = importlib.util.spec_from_file_location('cash', 'cash.py')
cash = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cash)
print(json.dumps(cash.verify_case(*json.load(sys.stdin))))
"""
    args = _case("D2")
    result = subprocess.run([sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c", program],
                            cwd=tmp_path, input=json.dumps(args), capture_output=True,
                            text=True, encoding="utf-8", timeout=15, check=True)
    assert json.loads(result.stdout) == verify_case(*args)
