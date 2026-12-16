"""Reconcile the 12 published lane aggregates with the 30-day DEV accounts.

No row-level data, supplier replay, placement search or new statistical samples.
All cash inputs are integer fen. --extra-fen is one uniform sensitivity at a time.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from .__main__ import TARGET, yuan

SOURCE = Path(__file__).with_name("aggregate.json")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def snapshot():
    data = SOURCE.read_bytes()
    require(sha256(data).hexdigest() == "0b146226c3024a7b9e2c1c13b711b4093b2c5a2da8d66cea216a4a130ce1a4ab", "分支汇总快照校验失败")
    return json.loads(data)


def reconcile(data, extra_fen=0):
    d, account, rows = data["detached"], data["accounts"], data["lanes"]
    require(type(extra_fen) is int and extra_fen >= 0, "额外费用应为非负整数分")
    require(d["business"] == "NO_GO" and d["technical"] == "PASS"
            and d["release"] is False and d["optimization"] is False
            and d["heldout"] is False and account["actualProfitFen"] is None
            and account["verifiedSupply"] is None, "研究结论或证据边界不符")
    require(sorted(r["id"] for r in rows) == [f"L{k:02}" for k in range(1, 13)], "线路重复或不全")
    for r in rows:
        require(all(type(r[k]) is int for k in ("strictDailyFirst", "beforePayrollFen", "marginCapFen"))
                and r["strictDailyFirst"] >= 0, "专线计数或金额无效")
    require(all(type(v) is int and v >= 0 for k, v in account.items()
                if k not in ("actualProfitFen", "verifiedSupply")), "账目必须为非负整数")
    require(0 < d["strict"] <= d["flow"] and 0 < d["conditional"] <= d["flow"]
            and sum(r["strictDailyFirst"] for r in rows) == d["strict"], "货量不守恒")
    require(account["fixedWindowShort"] + account["fixedDayShort"] == d["fixedShort"],
            "配额缺口不一致")
    best = max(rows, key=lambda r: r["marginCapFen"])
    require(best["marginCapFen"] == d["strictMarginCapFen"] < TARGET, "单车界不一致")
    before = sum(r["beforePayrollFen"] for r in rows)
    fees = sum(account[k] for k in ("slotFen", "topupFen", "transferFen", "waitingFen"))
    require(before == account["revenueFen"] - fees, "逐线贡献与总账不一致")
    balance = before - account["salaryFen"]
    require(balance == d["accountingFen"], "扣工资后余额不一致")
    return dict(lane=best["id"], ceiling=best["marginCapFen"], gap=TARGET - best["marginCapFen"],
                before=before, balance=balance, extra_per_ticket=extra_fen,
                after=balance - extra_fen * d["flow"], break_floor=balance // d["flow"])


def main():
    parser = argparse.ArgumentParser(description="核对 12 条线的汇总，并试算每票统一额外费用")
    parser.add_argument("--extra-fen", type=int, default=0, help="每票额外支出，整数分")
    args = parser.parse_args()
    data = snapshot()
    try:
        result = reconcile(data, args.extra_fen)
    except ValueError as exc:
        parser.error(str(exc))
    d = data["detached"]
    print("临沂开发情景 · 只复核归集与阈值，未重跑逐票仿真")
    print(f"严格模板每日首份 {d['strict']:,} 票。最高单车毛利上界 {result['lane']} "
          f"{yuan(result['ceiling'])}，距目标差 {yuan(result['gap'])}。")
    print(f"委托全量 {d['flow']:,} 票，工资前合计 {yuan(result['before'])}，"
          f"工资后条件结余 {yuan(result['balance'])}。")
    print(f"每票再付 {yuan(args.extra_fen)} 时，结余 {yuan(result['after'])}。"
          f"按整分试算，每票最多再付 {yuan(result['break_floor'])} 仍不亏。")
    print(f"固定配额缺 {d['fixedShort']} 班、涉及 {d['conditional']} 票。"
          "可兑现供应与企业实际利润未知，经营验收 NO_GO。")


if __name__ == "__main__":
    main()
