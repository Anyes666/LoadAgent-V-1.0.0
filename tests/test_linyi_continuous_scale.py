"""静态量级仅用合成输入，不触及企业数据或真实历史参照。"""
from copy import deepcopy
from hashlib import sha256
import json
from math import prod

import pytest

from experiments.linyi_continuous import scale


@pytest.fixture(autouse=True)
def fake_reference(monkeypatch):
    medians = dict(tickets=2, pieces=2, kg=1, m3=0.05, 运费=600, 总运费=900, 车费合计=400, 单车毛利=180)
    same = dict(n=9, triple=4, size=7, scalePass=dict(n=3, typical=medians), documentedSameLength=0)
    prior = dict(n=30, priced=dict(n=25), unique=dict(n=18), uniqueMatched=same)
    raw = json.dumps(dict(windows=dict(all=dict(n=40), prior=prior), targetFen=150,
                          cutoff="synthetic", dimensions={}, scope="")).encode()
    monkeypatch.setattr(scale, "REFERENCE", type("Synthetic", (), {"read_bytes": lambda: raw}))
    monkeypatch.setattr(scale, "REFERENCE_SHA256", sha256(raw).hexdigest())


def fleet():
    full = dict(source="CONTRACT", model="synthetic", mm=[1300, 1200, 1100], door_mm=[1100, 1000],
                quantity=2, cost_fen=1000, slot_cost_fen=None, payload_g=3000, limit_mm3=10**9)
    return [full, dict(full, source="HIRED", cost_fen=1100),
            dict(full, source="SLOT", mm=[650, 1200, 1100], quantity=1,
                 slot_cost_fen=600, payload_g=1500, limit_mm3=5*10**8)]


def ticket(i, stop="hidden-stop", mm=(250, 1000, 100), fit=(1, 1, 1), net=300):
    return dict(id=f"hidden-ticket-{i}", stop=stop, pieces=1, weightG=500, declaredMm3=25000000,
                path="ORDINARY", send=any(fit), fit=list(fit), netFreightFen=net, freightFen=net+150,
                mass=600, area=prod(mm[:2]), cube=prod(mm),
                units=[dict(mm=list(mm), grossG=600, liftMm=50)])


def test_cohort_denominators_and_no_identifiers():
    held = dict(ticket(4, fit=(0, 0, 0)), path="BLOCKED", units=[], area=0, cube=0, mass=0)
    refused = dict(ticket(3, fit=(0, 0, 0)), originalPath="ORDINARY", path="EXTERNAL")
    rows = [ticket(1), ticket(2), refused, held]
    original = deepcopy(rows)
    d = scale.diagnose(rows, fleet())
    assert "hidden" not in json.dumps(d) and original == rows
    assert d["reference"]["unique_matched"] == 9 and d["reference"]["intersection"] == 3
    c = d["cohorts"]
    assert [c[k]["tickets"] for k in ("all", "equipped", "admitted", "unfit", "held")] == [4, 3, 2, 1, 1]
    assert c["admitted"]["weight_g"] == 1000 and c["admitted"]["mass_g"] == 1200
    assert c["unfit"]["original_paths"] == {"ORDINARY": 1} and c["unfit"]["paths"] == {"EXTERNAL": 1}
    assert set(c["admitted"]["stops_at_reference"].values()) == {1}
    v = d["by_model"]["synthetic"]
    assert v["CONTRACT"]["single_pass"] == 2 and v["CONTRACT"]["necessary_only_or_pass"] == 3
    assert d["unfit_failing_all_necessary_screens"] == 0
    assert v["SLOT"]["gross_target_fen"] is None and v["SLOT"]["stops_not_ruled_out"] == 0


def test_station_separation_and_slot_buyer_fee():
    d = scale.diagnose([ticket(1, net=601), ticket(2, stop="other", net=600)], fleet())
    assert not d["cohorts"]["admitted"]["stops_at_reference"]["tickets"]
    assert d["by_model"]["synthetic"]["SLOT"]["stops_not_ruled_out"] == 1
    full, slot, mixed = (d["closure"][k] for k in ("full", "slot", "mixed"))
    assert full["fee_lower_fen"] == 2000 and full["stops_net_below_fee_lower"] == 2
    assert slot["fee_lower_fen"] == mixed["fee_lower_fen"] == 1200
    assert slot["net_balance_upper_fen"] == 1 and slot["total_balance_upper_fen"] == 301
    assert slot["net_after_all_targets_upper_fen"] is mixed["net_after_all_targets_upper_fen"] is None
    assert full["net_after_all_targets_upper_fen"] == 1201 - 2000 - 2*scale.GROSS_TARGET_FEN


def test_expanded_floor_ceil_and_no_slot_access():
    # 原面积刚好一厢。两件并排时还需间距，因此至少两次。
    rows = [ticket(i, mm=(500, 1000, 100), fit=(1, 1, 0)) for i in (1, 2)]
    d = scale.diagnose(rows, fleet())
    full = d["closure"]["full"]
    bounds = full["separate_resource_fee_lower_fen"]
    assert bounds["area"] == 1000 and bounds["padded"] == 1048
    assert full["trips_lower"] == 2 and full["fee_lower_fen"] == 2000
    assert d["closure"]["slot"]["stops_with_excluded_ticket"] == 1
    assert d["by_model"]["synthetic"]["SLOT"]["single_trip_net_upper_fen"] is None


def test_exact_target_and_impossible_single_ticket():
    equal = ticket(1, net=scale.GROSS_TARGET_FEN+1000)
    over = ticket(2, mm=(250, 1000, 951), fit=(0, 0, 0))
    d = scale.diagnose([equal, over], fleet())
    assert d["unfit_failing_all_necessary_screens"] == 1
    assert d["by_model"]["synthetic"]["CONTRACT"]["stops_not_ruled_out"] == 1
    assert d["by_model"]["synthetic"]["HIRED"]["stops_not_ruled_out"] == 0
    with pytest.raises(ValueError, match="必要条件"):
        scale.diagnose([dict(over, fit=[1, 1, 1], send=True)], fleet())
    with pytest.raises(ValueError, match="汇总"):
        scale.diagnose([dict(equal, mass=500)], fleet())


def test_reference_guard_and_no_forced_dispatch(monkeypatch):
    d = scale.diagnose([ticket(1, fit=(0, 0, 0))], fleet())
    assert d["closure"]["mixed"]["trips_lower"] == d["closure"]["mixed"]["fee_lower_fen"] == 0
    monkeypatch.setattr(scale, "REFERENCE_SHA256", "wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        scale.diagnose([], fleet())


def test_five_lengths_in_fleet_order_and_mass_bound():
    trucks = [dict(v, model=str(i), mm=[v["mm"][0]+200*i, 1200, 1100])
              for i in range(5) for v in fleet()]
    marks = [0, 0, 0, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 0]
    rows = [ticket(i, mm=(1100, 100, 100), fit=marks) for i in range(6)]
    d = scale.diagnose(rows, trucks)
    assert [m["CONTRACT"]["single_pass"] for m in d["by_model"].values()] == [0, 6, 6, 6, 6]
    assert d["closure"]["mixed"]["tokens"] == 25
    assert d["closure"]["full"]["separate_resource_fee_lower_fen"]["mass"] == 1200
    assert d["closure"]["full"]["trips_lower"] == 2
    with pytest.raises(ValueError, match="筛选"):
        scale.diagnose(rows, trucks[:-1])
