"""In-memory examples only. No enterprise file access or simulation."""
from datetime import timedelta
from decimal import Decimal
import json

import pytest

from experiments.linyi_service import history as h


def _ticket():
    return dict.fromkeys(h.TICKET_MONEY, "") | dict(
        发货部门="sensitive-origin", 目的网点="sensitive-stop", 开单时间=h.PRIOR_CUTOFF,
        件数=3, 重量=50, 体积="0.50", 合计运费="50.35", 净运费=43, 结算干线费=45,
        送货费="2.35", 结算外转费=5, 后端支出="7.35")


def _batch(**updates):
    return dict.fromkeys(h.CAR_MONEY, "") | dict(
        发车部门="sensitive-origin", 到达部门="sensitive-stop", 发车时间=h.PRIOR_CUTOFF,
        到达时间=None, 任务号="sensitive-task", 车牌号="sensitive-plate", 司机="sensitive-driver",
        车辆来源="合同", 备注="合同车 sensitive-contact", 车长="13.0", 总单数=1, 装车件数=3,
        装车重量=50, 装车体积="0.50", 车费合计=100) | updates


def _run(monkeypatch, tickets, batches):
    cohort = [dict(id=f"C{i:04d}", stop="L01-P01", pieces=3, weightG=50000, declaredMm3=500000000)
              for i in range(1, len(tickets) + 1)]
    refs = {i: {"ticket": r["id"]} for i, r in enumerate(cohort, 2)}
    tables = {"F11": tickets, "F09": [], "F10": batches}
    inventory = {k: {"valid": len(v)} for k, v in tables.items()}
    monkeypatch.setattr(h, "_identity", lambda *args: (inventory, {}, refs, {"sensitive-stop": "L01-P01"}))
    aliases = []

    def synthetic(pin, inventory, hashes, source, key, fields):
        pin("inc_" + source, None)
        return [(i, f"sensitive-key-{i}", {k: r[k] for k in fields})
                for i, r in enumerate(tables[source], 2)]

    monkeypatch.setattr(h, "_rows", synthetic)
    result = h.audit(lambda alias, *args: aliases.append(alias), cohort)
    assert aliases == ["hist_F11", "hist_F09", "hist_F10"]
    assert "sensitive" not in json.dumps(result, allow_nan=False, ensure_ascii=False)
    return result


def test_closed_windows_and_unstable_candidates_do_not_become_links(monkeypatch):
    batches = [_batch(发车时间=h.PRIOR_CUTOFF + timedelta(hours=n)) for n in (-1, 24, 48, 49)]
    batches.append(_batch(发车时间=None))
    rows = [_ticket(), _ticket(), dict(_ticket(), 发货部门="sensitive-other")]
    result, ledger = _run(monkeypatch, rows, batches)
    summary = result["windows"]
    assert summary["24h"]["single"] == 2 and summary["24h"]["none"] == 1
    assert summary["24h"]["excess_batches"] == 1
    assert summary["24h"]["tickets_in_excess_batches"] == 2
    assert summary["24h"]["single_ticket_exceeds"]["pieces"] == 0
    assert summary["48h"]["multiple"] == summary["single_to_multiple"] == 2
    assert result["scope"]["verified_ticket_batch_links"] == 0
    assert result["origins"]["same"]["n"] == 2 and result["origins"]["other"]["n"] == 1
    assert result["origins"]["both_same_and_other_stops"] == 1
    assert ledger["tickets"]["C0001"]["candidates_24h"] == ["B002"]
    assert ledger["tickets"]["C0001"]["candidates_48h"] == ["B002", "B003"]
    assert not ledger["tickets"]["C0003"]["same_origin"]
    pairs = {(r["origin_alias"], r["stop"]) for r in ledger["batches"].values()}
    assert all(r["same_origin"] == ((r["origin_alias"], r["stop"]) in pairs)
               for r in ledger["tickets"].values())


@pytest.mark.parametrize(("pieces", "balanced", "exceeds"), [(3, 1, 0), (2, 0, 1)])
def test_single_ticket_total_is_a_consistency_check(monkeypatch, pieces, balanced, exceeds):
    report, _ = _run(monkeypatch, [_ticket()], [_batch(装车件数=pieces)])
    window = report["windows"]["24h"]
    assert window["balanced_batches"] == balanced
    assert window["single_ticket_exceeds"]["pieces"] == exceeds
    assert report["scope"]["verified_ticket_batch_links"] == 0


def test_missing_cost_is_not_free_and_cutoff_does_not_establish_a_quote(monkeypatch):
    before = h.PRIOR_CUTOFF - timedelta(seconds=2)
    batches = [_batch(发车时间=before, 到达时间=h.PRIOR_CUTOFF, 车费合计="100.01", 总单数=3),
               _batch(发车时间=before, 到达时间=before + timedelta(seconds=1), 车费合计=None, 车长=""),
               _batch(发车时间=h.PRIOR_CUTOFF, 车费合计=0)]
    result, _ = _run(monkeypatch, [_ticket()], batches)
    vehicles = result["vehicles"]
    prior = vehicles["prior"]
    assert prior["n"] == 2 and prior["priced"] == prior["paired_before_cutoff"] == 1
    assert prior["fee_fen"] == {"n": 1, "min": 10001, "median": 10001, "max": 10001}
    assert prior["fee_fen_per_t"]["median"] == 200020
    assert prior["fee_fen_per_m3"]["median"] == 20002
    assert prior["fee_fen_per_ticket"]["median"] == 3333.67
    assert vehicles["all"]["fee_fen"]["median"] == 5000.5
    assert vehicles["by_stop"]["L01-P01"]["prior"] == prior
    assert vehicles["by_length_m"]["unknown"]["fee_fen"]["min"] is None
    assert result["scope"]["quote_observed"] is None
    assert h._stats([Decimal("0.005")])["median"] == 0.01


def test_task_and_plate_contradictions_and_contract_substring(monkeypatch):
    batches = [_batch(), _batch(车牌号="sensitive-other", 到达部门="sensitive-other-stop", 车费合计=""),
               _batch(任务号="sensitive-another", 备注="外调车"), _batch(任务号=None, 车牌号=None, 车费合计=None)]
    public, private = _run(monkeypatch, [_ticket()], batches)
    tasks = public["tasks"]
    assert tasks["multi_tasks"] == tasks["multi_one_price"] == tasks["missing_with_priced_sibling"] == 1
    assert tasks["missing_without_task"] == tasks["same_driver_different_plates"] == 1
    assert tasks["same_plate_different_task_pairs"] == 1
    assert tasks["same_car_text"] == tasks["contract_note"] == 3
    assert tasks["outside_note"] == 1 and tasks["same_car_other"] == 0
    assert private["batches"]["B004"]["task_alias"] is None
    assert public["vehicles"]["matched"]["n"] == 3


def test_expense_comparisons_preserve_blank_sides_and_disagreements(monkeypatch):
    tickets = [_ticket(), dict(_ticket(), 后端支出=None), dict(_ticket(), 后端支出=6)]
    batches = [_batch(总运费=80, 运费=71, 前端支出=6, 后端支出=5, 接货费支出=2,
                      配载送货费支出=4, 转货费收入=1), _batch(总运费=80, 运费=71)]
    report, _ = _run(monkeypatch, tickets, batches)
    e = report["expenses"]
    assert e["ticket_rear"]["parts_only"] == e["ticket_rear"]["total_lower"] == 1
    assert e["ticket_rear"]["all_filled"] == 2 and e["ticket_rear"]["all_filled_equal"] == 1
    assert e["ticket_front"]["both_blank"] == 3
    assert e["ticket_net"] == {"n": 3, "equal": 3}
    assert e["batch_freight"] == {"n": 1, "equal": 1}
    assert e["batch_rear"]["equal"] == e["batch_rear"]["both_blank"] == 1


def test_reject_changed_load_clock_and_subfen(monkeypatch):
    with pytest.raises(ValueError, match="history ticket mismatch"):
        _run(monkeypatch, [dict(_ticket(), 件数=7)], [_batch()])
    with pytest.raises(ValueError, match="timestamp"):
        _run(monkeypatch, [_ticket()], [_batch(发车时间="2026-03-31")])
    with pytest.raises(ValueError, match="精确"):
        _run(monkeypatch, [_ticket()], [_batch(车费合计="0.001")])
    with pytest.raises(ValueError, match="historical load"):
        _run(monkeypatch, [_ticket()], [_batch(装车体积=0)])
