"""发运/商业规则（B 系列，独立于安全规则 R001-R014）。

定位：B 系列判定的是"该不该发车、延期是否越界、单车是否亏本/低利用率"，
是商业与时效规则；安全规则 R001-R014（rule_engine.py）仍由确定性规则引擎单独复核，
二者不混用、不互相替代。

规则：
- B001 加急当日必发：加急订单必须在到达日完成发运。
- B002 滞留次日必发：前一日未发运的普通订单，次日必须发运。
- B003 单车效益门槛：每辆启用车辆 运费收入 − 车辆成本 > 0（不亏本）。
- B004 配载平衡门槛：每辆启用车辆 容积利用率 ≥ h 或 载重利用率 ≥ h（h 默认 0.80）。
- B005 普通货延期上限：普通订单延期天数 ≤ max_delay_days（默认 1 日）。
"""

from __future__ import annotations

import math

DISPATCH_RULES = ("B001", "B002", "B003", "B004", "B005")


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _rule(rule_id: str, status: str, detail: str = "") -> dict:
    return {"rule_id": rule_id, "status": status, "detail": detail}


def utilization_check(plan: dict, *, threshold: float = 0.80, vehicle_count=None) -> dict:
    """B004 applies to every used vehicle, never to a fleet average."""
    rows = plan.get("vehicle_utilization")
    count = (
        vehicle_count
        or len(plan.get("option", {}).get("vehicles") or [])
        or len(plan.get("vehicle_ids") or [])
        or (len(rows) if isinstance(rows, list) else 0)
        or 1
    )
    unverified = {
        "passed": False,
        "reason": "per_vehicle_utilization_unverified",
        "failed_vehicle_ids": [],
    }
    if rows is None and count == 1:
        rows = [
            {
                "vehicle_id": "single",
                "volume_utilization": plan.get("volume_utilization"),
                "weight_utilization": plan.get("weight_utilization"),
            }
        ]
    if not isinstance(rows, list) or len(rows) != count:
        return unverified
    seen, failed = set(), []
    for row in rows:
        if not isinstance(row, dict):
            return unverified
        vid = row.get("vehicle_id")
        ratios = [row.get(k) for k in ("volume_utilization", "weight_utilization")]
        if (
            not isinstance(vid, str)
            or not vid
            or vid in seen
            or any(
                isinstance(v, bool)
                or not isinstance(v, (int, float))
                or not math.isfinite(v)
                or not 0 <= v <= 1 + 1e-6
                for v in ratios
            )
        ):
            return unverified
        seen.add(vid)
        if max(ratios) + 1e-12 < threshold:
            failed.append(vid)
    return {
        "passed": not failed,
        "reason": "per_vehicle_utilization_below_gate" if failed else "",
        "failed_vehicle_ids": failed,
    }


def check_orders(orders: list[dict], *, max_delay_days: int = 1) -> list[dict]:
    """按订单检查 B001/B002/B005。

    order 字段：order_id, arrival_day, urgent(bool), dispatched_day(int|None),
    carried_over(bool), delay_days(int|None)。
    """
    results: list[dict] = []
    for o in orders:
        urgent = bool(o.get("urgent"))
        dispatched = o.get("dispatched_day")
        carried = bool(o.get("carried_over"))
        delay = _f(o.get("delay_days"), 0) if o.get("delay_days") is not None else None

        if urgent:
            if dispatched is None:
                results.append(_rule("B001", "fail", f"{o['order_id']} 加急未发运"))
            elif dispatched != o.get("arrival_day"):
                results.append(
                    _rule(
                        "B001",
                        "fail",
                        f"{o['order_id']} 加急未当日发运（arrival {o.get('arrival_day')}，发运 {dispatched}）",
                    )
                )
            else:
                results.append(_rule("B001", "pass", o["order_id"]))
        else:
            results.append(_rule("B001", "pass", o["order_id"]))

        if carried:
            if dispatched is None:
                results.append(_rule("B002", "fail", f"{o['order_id']} 滞留未发运"))
            else:
                results.append(_rule("B002", "pass", o["order_id"]))
        else:
            results.append(_rule("B002", "pass", o["order_id"]))

        if not urgent:
            if delay is not None and delay > max_delay_days:
                results.append(
                    _rule("B005", "fail", f"{o['order_id']} 延期 {delay} 日超上限 {max_delay_days}")
                )
            else:
                results.append(_rule("B005", "pass", o["order_id"]))
        else:
            results.append(_rule("B005", "pass", o["order_id"]))
    return results


def check_dispatch_plan(
    plan: dict, *, min_utilization_h: float = 0.80, min_benefit: float = 0.0
) -> list[dict]:
    """按发运方案检查 B003/B004。

    plan 字段：dispatch_id, revenue, vehicle_cost, benefit, volume_utilization,
    weight_utilization。
    """
    results: list[dict] = []
    benefit = _f(plan.get("benefit"))
    if benefit <= min_benefit:
        results.append(
            _rule("B003", "fail", f"{plan.get('dispatch_id')} 效益 {benefit:.2f} ≤ 0（不亏本门槛）")
        )
    else:
        results.append(_rule("B003", "pass", plan.get("dispatch_id", "")))

    vu = _f(plan.get("volume_utilization"))
    wu = _f(plan.get("weight_utilization"))
    utilization = utilization_check(plan, threshold=min_utilization_h)
    if utilization["passed"]:
        results.append(
            _rule("B004", "pass", f"{plan.get('dispatch_id')} 容积 {vu:.2%} / 载重 {wu:.2%}")
        )
    else:
        results.append(
            _rule(
                "B004",
                "fail",
                f"{plan.get('dispatch_id')} 逐车利用率未通过 {min_utilization_h:.0%} 门槛："
                + utilization["reason"]
                + " "
                + ",".join(utilization["failed_vehicle_ids"]),
            )
        )
    return results


def check_dispatch(
    orders: list[dict],
    plans: list[dict],
    *,
    max_delay_days: int = 1,
    min_utilization_h: float = 0.80,
) -> dict:
    """汇总 B001-B005 检查结果。"""
    rules: list[dict] = check_orders(orders, max_delay_days=max_delay_days)
    for plan in plans:
        rules.extend(check_dispatch_plan(plan, min_utilization_h=min_utilization_h))
    violations = [r for r in rules if r["status"] == "fail"]
    return {"rules": rules, "violations": violations, "violation_count": len(violations)}
