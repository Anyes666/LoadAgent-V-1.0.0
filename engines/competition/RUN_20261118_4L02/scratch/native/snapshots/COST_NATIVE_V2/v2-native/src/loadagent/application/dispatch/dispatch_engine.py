"""事件驱动的动态发车决策引擎。

决策模型（用户确认口径）：
- 决策用 2D 容量（容积/载重 + 单件尺寸），最终方案可跑 BlockSpace 3D + R001-R014（可选）。
- 等待成本两段式：当日靠 B003（单车效益>0）+ B004（容积或载重利用率≥h）决定发不发；
  跨日按论文"滞留次日必发"（B002），普通货最多延 1 日（B005）。
- 事件驱动：每来一单评估；强制发运集 F（加急到期 ∪ 滞留到期）非空立即发车。

策略：
- S0 日内批量（基线）：每天末一次性发运当天全部订单（论文"即时发运"口径）。
- S1 门槛发运（主策略）：到货即评估，过门槛才发，否则等待；日末结转滞留。
- CP-SAT 精确选货选车：离线多日可延时 M3（普通货可延发合并车辆、加急当日必发）。
"""

from __future__ import annotations

from copy import deepcopy
import csv
import hashlib
import shutil
import tempfile
from itertools import product
from pathlib import Path
from time import monotonic
from typing import Iterator, Mapping, Sequence

import pandas as pd

from src.loadagent.domain.benefit.dispatch_rules import check_orders, utilization_check
from src.loadagent.domain.benefit.freight_pricing import price_order
from src.loadagent.domain.benefit.operational_benefit import evaluate
from src.loadagent.domain.benefit.vehicle_economics import backhaul_expected, vehicle_cost
from src.loadagent.domain.business_contract import (
    apply_contract_to_order,
    dispatch_window_open,
    effective_dispatch_cutoff_hour,
    order_dispatch_obligation,
    pooling_compatible,
    require_operational_contract,
)
from src.loadagent.domain.density_classification import classify_order_density
from src.loadagent.domain.rules.rule_engine import run_all_checks, audit_rule_results
from src.loadagent.domain.rules.cg_repair import repair_r008

from .cargo_pool import CargoPool, order_density_ratio, order_volume_m3, order_weight_kg
from .contracts import (
    MAX_DELAY_DAYS,
    MIN_UTILIZATION_H,
    WHOLE_ORDER_POLICY,
    LEGACY_SPLIT_POLICY,
)
from .order_source import OrderEvent, OrderSource

_RULES_ALL = [
    "R001",
    "R002",
    "R003",
    "R004",
    "R005",
    "R006",
    "R007",
    "R008",
    "R009",
    "R010",
    "R011",
    "R012",
    "R013",
    "R014",
]


def _r2(value: float) -> float:
    return round(value + 0.0, 2)


def _search_timed_out(deep: dict) -> bool:
    return (
        bool((deep.get("planner_metrics") or {}).get("time_budget_exhausted"))
        or bool(deep.get("time_budget_exhausted"))
        or any(
            isinstance(row, dict) and row.get("unplaced_reason") == "time_budget_exhausted"
            for row in deep.get("unplaced_records") or []
        )
        or any(str(w).startswith("time_budget_exhausted") for w in deep.get("warnings") or [])
    )


def _records(value):
    """DataFrame / list[dict] → list[dict]（供 planner 结果与可视化共用）。"""
    if value is None:
        return []
    if hasattr(value, "to_dict"):
        return value.to_dict("records")
    if isinstance(value, list):
        return value
    return list(value)


def _order_id_for_cargo(orders: Sequence[Mapping], cargo_id: str) -> str | None:
    explicit_matches = [
        str(order["order_id"]) for order in orders if cargo_id in (order.get("cargo_ids") or ())
    ]
    if len(explicit_matches) > 1:
        raise ValueError("order_cargo_ids_duplicate")
    if explicit_matches:
        return explicit_matches[0]
    for order_id in sorted(
        (str(order["order_id"]) for order in orders),
        key=len,
        reverse=True,
    ):
        prefix = f"{order_id}-"
        if cargo_id.startswith(prefix) and cargo_id[len(prefix) :].isdigit():
            return order_id
    return None


def _repair_r008_layout(
    result: dict,
    *,
    orders: Sequence[Mapping],
    vehicles: Sequence[Mapping],
) -> tuple[list[dict], list[dict], dict] | None:
    """Apply a bounded rigid translation only for a sole R008 warning.

    The repair preserves every relative cargo position and reruns the complete
    deterministic rule set. Any other warning, review, failure, or boundary
    violation rejects the repair and leaves the planner result untouched.
    """
    post_check = result.get("post_check") or []
    blocking = [
        rule for rule in post_check if rule.get("status") in {"fail", "manual_review", "warn"}
    ]
    if len(blocking) != 1 or blocking[0].get("rule_id") != "R008":
        return None

    records = _records(result.get("result_df"))
    if not records:
        return None
    cargo_rows = []
    for order in orders:
        cargo_ids = list(
            order.get("cargo_ids")
            or (
                f"{order['order_id']}-{index}"
                for index in range(1, int(order.get("quantity") or 0) + 1)
            )
        )
        for cargo_id in cargo_ids:
            cargo_rows.append(
                {
                    "cargo_id": cargo_id,
                    "length_cm": float(order.get("unit_length_m") or 0.0) * 100.0,
                    "width_cm": float(order.get("unit_width_m") or 0.0) * 100.0,
                    "height_cm": float(order.get("unit_height_m") or 0.0) * 100.0,
                    "weight_kg": float(order.get("unit_weight_kg") or 0.0),
                    "fragile": "yes" if order.get("fragile") else "no",
                    "can_rotate": "yes" if order.get("can_rotate", True) else "no",
                    "can_stack": "yes" if order.get("can_stack", True) else "no",
                    "unload_seq": order.get("unload_seq") or 1,
                    "category": order.get("category", ""),
                    "shape": order.get("shape", ""),
                    "hazardous_status": order.get("hazardous_status", ""),
                    "packaging_status": order.get("packaging_status", ""),
                    "load_bearing_status": order.get("load_bearing_status", ""),
                    "support_status": order.get("support_status", ""),
                }
            )
    vehicle_rows = [
        {
            "vehicle_id": f"{vehicle['vehicle_type_id']}-{index + 1}",
            "inner_length_cm": vehicle.get("inner_length_cm"),
            "inner_width_cm": vehicle.get("inner_width_cm"),
            "inner_height_cm": vehicle.get("inner_height_cm"),
            "max_weight_kg": vehicle.get("max_weight_kg"),
        }
        for index, vehicle in enumerate(vehicles)
    ]
    repaired = repair_r008(
        placements=records,
        cargo=cargo_rows,
        vehicles=vehicle_rows,
        rules=_RULES_ALL,
        initial_checks=post_check,
        verify_layout=run_all_checks,
        rule_parameters={"heavy_threshold": 200.0},
    )
    if repaired is None:
        return None
    metrics = dict(result.get("metrics") or {})
    metrics["center_of_gravity_repair"] = {
        "status": "applied",
        "translations_cm": repaired.translations_cm,
        "rechecked_rule_count": len(repaired.checks),
    }
    return repaired.placements, repaired.checks, metrics


def block_space_3d(
    orders: list[dict],
    vehicles: list[dict],
    *,
    work_dir: Path | None = None,
    rules_enabled: list[str] | None = None,
    time_budget_seconds: float | None = None,
    tag: str = "dispatch",
    layout_refinement_enabled: bool = False,
) -> dict:
    """对一批订单 + 车辆组合跑 BlockSpace 3D 复核，返回**保留坐标**的完整结果。

    - orders: 已归一化订单（unit_length_m/width/height/weight_kg/quantity/…）
    - vehicles: 车辆 dict 列表（vehicle_type_id/inner_length_cm/…/max_weight_kg/fixed_cost）
    - 返回 {status, result_df, unplaced_df, post_check, work_dir}
    result_df 每行含 vehicle_id/cargo_id/x/y/z/orientation/load_seq/dim_x/dim_y/dim_z（cm）。
    供 DispatchEngine._run_block_space 与实验可视化页复用（引擎只取计数，视图页保留坐标）。
    """
    from src.loadagent.application.planner import run_planning

    work = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="dd_v1_"))
    work.mkdir(parents=True, exist_ok=True)
    cargo_path = work / f"cargo_{tag}.csv"
    vehicle_path = work / f"vehicles_{tag}.csv"

    with open(cargo_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "cargo_id",
                "order_id",
                "destination",
                "length_cm",
                "width_cm",
                "height_cm",
                "weight_kg",
                "fragile",
                "can_rotate",
                "can_stack",
                "unload_seq",
                "category",
                "shape",
                "hazardous_status",
                "packaging_status",
                "load_bearing_status",
                "support_status",
            ]
        )
        for o in orders:
            L = round(float(o["unit_length_m"]) * 100, 2)
            W = round(float(o["unit_width_m"]) * 100, 2)
            H = round(float(o["unit_height_m"]) * 100, 2)
            cargo_ids = list(
                o.get("cargo_ids")
                or (f"{o['order_id']}-{k}" for k in range(1, int(o["quantity"]) + 1))
            )
            if len(cargo_ids) != int(o["quantity"]):
                raise ValueError("order_cargo_ids_quantity_mismatch")
            for cargo_id in cargo_ids:
                w.writerow(
                    [
                        cargo_id,
                        o["order_id"],
                        o.get("destination", ""),
                        L,
                        W,
                        H,
                        o["unit_weight_kg"],
                        "yes" if o.get("fragile") else "no",
                        "yes" if o.get("can_rotate", True) else "no",
                        "yes" if o.get("can_stack", True) else "no",
                        o.get("unload_seq") or 1,
                        o.get("category", ""),
                        o.get("shape", ""),
                        o.get("hazardous_status", ""),
                        o.get("packaging_status", ""),
                        o.get("load_bearing_status", ""),
                        o.get("support_status", ""),
                    ]
                )

    with open(vehicle_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "vehicle_id",
                "inner_length_cm",
                "inner_width_cm",
                "inner_height_cm",
                "max_weight_kg",
                "fixed_cost",
            ]
        )
        for idx, v in enumerate(vehicles):
            w.writerow(
                [
                    f"{v['vehicle_type_id']}-{idx + 1}",
                    v["inner_length_cm"],
                    v["inner_width_cm"],
                    v["inner_height_cm"],
                    v["max_weight_kg"],
                    v.get("fixed_cost", v.get("paper_cost_yuan", 0)),
                ]
            )

    config = {
        "algorithm": {"mode": "block_space"},
        "vehicle_strategy": "min_feasible_first",
        # A multi-vehicle input is a fleet plan, not a list of alternatives.
        # The chain evaluates each supplied vehicle until all cargo is placed
        # or a deterministic geometric/safety reason remains.
        "greedy_multi_vehicle_chain": True,
        # New, unreleased plans only: one fully rechecked geometric candidate.
        # Zero is a geometric front-gap target, not an equipment clearance claim.
        "layout_refinement": {"enabled": layout_refinement_enabled, "front_clearance_cm": 0.0},
        "rules": {"enabled": list(rules_enabled or _RULES_ALL), "heavy_threshold_kg": 200},
    }
    if time_budget_seconds is not None:
        config["time_budget_seconds"] = float(time_budget_seconds)
    result = run_planning(str(cargo_path), str(vehicle_path), config=config)
    try:
        repaired = _repair_r008_layout(
            result,
            orders=orders,
            vehicles=vehicles,
        )
    except Exception as exc:
        result = dict(result)
        metrics = dict(result.get("metrics") or {})
        metrics["center_of_gravity_repair"] = {
            "status": "rejected",
            "reason": f"repair_exception:{type(exc).__name__}",
        }
        result["metrics"] = metrics
        repaired = None
    if repaired is not None:
        repaired_records, repaired_post_check, repaired_metrics = repaired
        result = dict(result)
        result["result_df"] = repaired_records
        result["post_check"] = repaired_post_check
        result["metrics"] = repaired_metrics
        unplaced = result.get("unplaced_df")
        has_unplaced = not unplaced.empty if isinstance(unplaced, pd.DataFrame) else bool(unplaced)
        result["status"] = "partial" if has_unplaced else "ok"
        result["warnings"] = [
            warning for warning in result.get("warnings") or [] if "R008" not in str(warning)
        ]
    return {
        "status": result.get("status", "unknown"),
        "result_df": _records(result.get("result_df")),
        "unplaced_df": _records(result.get("unplaced_df")),
        "post_check": result.get("post_check") or [],
        "errors": result.get("errors") or [],
        "warnings": result.get("warnings") or [],
        "metrics": result.get("metrics") or {},
        "candidate_audit": result.get("candidate_audit") or [],
        # This deterministic simulation adapter does not expose wall-clock
        # timing. None means unrecorded, never a fabricated zero duration.
        # Worker/resource diagnostics measure execution separately.
        "elapsed": None,
        "work_dir": work,
    }


class DispatchEngine:
    def __init__(
        self,
        *,
        fleet: list[dict],
        lane: dict,
        rate_table: dict,
        strategy: str = "S1",
        include_backhaul: bool = False,
        cost_mode: str = "quote",
        min_utilization_h: float = MIN_UTILIZATION_H,
        dispatch_utilization: float = 0.90,
        density_delta: float | None = None,
        max_delay_days: int = MAX_DELAY_DAYS,
        deep_check: str = "capacity_only",
        allocator: str = "greedy",
        ortools_time_limit_s: float = 3.0,
        time_budget_seconds: float = 30.0,
        work_dir: Path | None = None,
        policy=None,
        shadow_policy=None,
        density_decode_delta: float | None = None,
        business_contract: dict | None = None,
        layout_refinement_enabled: bool = False,
        order_transport_policy: str = WHOLE_ORDER_POLICY,
    ) -> None:
        if order_transport_policy not in {WHOLE_ORDER_POLICY, LEGACY_SPLIT_POLICY}:
            raise ValueError("unknown_order_transport_policy")
        self.order_transport_policy = order_transport_policy
        self.business_contract = deepcopy(business_contract) if business_contract else None
        self.business_contract_audit = None
        if self.business_contract is not None:
            self.business_contract_audit = require_operational_contract(self.business_contract)
            contract_lane = str(self.business_contract.get("lane_id") or "")
            runtime_lane = str(lane.get("lane_id") or "")
            if contract_lane != runtime_lane:
                raise ValueError(f"business_contract_lane_mismatch:{contract_lane}:{runtime_lane}")
            min_utilization_h = float(self.business_contract["b004"]["threshold"])
            max_delay_days = int(
                self.business_contract["fulfillment"]["default_max_carryover_days"]
            )
        self.fleet = fleet
        self.lane = lane
        self.rate_table = rate_table
        self.strategy = strategy
        self.include_backhaul = include_backhaul
        self.cost_mode = cost_mode
        self.min_utilization_h = min_utilization_h
        self.dispatch_utilization = dispatch_utilization
        self.density_delta = density_delta
        self.max_delay_days = max_delay_days
        self.deep_check = deep_check
        if not isinstance(layout_refinement_enabled, bool):
            raise ValueError("layout_refinement_enabled_must_be_boolean")
        self.layout_refinement_enabled = layout_refinement_enabled
        self.allocator = allocator  # "greedy" | "cp_sat"（默认贪心，CP-SAT 需 ortools）
        self.ortools_time_limit_s = ortools_time_limit_s
        self.time_budget_seconds = time_budget_seconds
        self.work_dir = work_dir
        self.policy = policy  # 可插拔决策策略（None=现有规则逻辑）
        self.shadow_policy = shadow_policy
        self.density_decode_delta = density_decode_delta  # 论文动态容重适配解码阈值（None=关，δ=5）
        self.vehicle_availability: dict[str, int] | None = (
            None  # None=不限量（现状）；dict=车辆池模式
        )
        self._ref_ratio = sum(v.get("density_ratio", 0.0) for v in fleet) / max(len(fleet), 1)
        self._options = self._build_vehicle_options()
        # 单车选项（按容积降序），用于 S1"货量足选大车"的满车触发决策
        self._single_options = sorted(
            [o for o in self._options if len(o["vehicles"]) == 1],
            key=lambda o: -o["total_volume_m3"],
        )
        self._dispatch_seq = 0
        self._deep_cache: dict[tuple, dict] = {}

    def _contract_hour(self, hour: float | None) -> float:
        if hour is not None:
            return float(hour)
        if self.business_contract is not None:
            return effective_dispatch_cutoff_hour(self.business_contract)
        return 24.0

    def _contract_window_open(self, hour: float | None) -> bool:
        return self.business_contract is None or dispatch_window_open(
            self.business_contract,
            self._contract_hour(hour),
        )

    def _prepare_order(self, order: dict) -> dict:
        if self.business_contract is None:
            return order
        return apply_contract_to_order(order, self.business_contract)

    def _pooling_compatible(self, selected: list[dict], candidate: dict) -> bool:
        return self.business_contract is None or pooling_compatible(
            selected,
            candidate,
            self.business_contract,
        )

    def _contract_quantity_that_fits(
        self,
        order: dict,
        rem_volume: float,
        rem_weight: float,
    ) -> int:
        quantity = self._quantity_that_fits(order, rem_volume, rem_weight)
        if self.order_transport_policy == WHOLE_ORDER_POLICY:
            return quantity if quantity == int(order.get("quantity") or 0) else 0
        if self.business_contract is None:
            return quantity
        if self.business_contract["pooling"]["allow_order_split"]:
            return quantity
        return quantity if quantity == int(order.get("quantity") or 0) else 0

    def _contract_compatible_orders(self, orders: list[dict]) -> list[dict]:
        if self.business_contract is None:
            return orders
        selected: list[dict] = []
        for order in orders:
            if self._pooling_compatible(selected, order):
                selected.append(order)
        return selected

    # ── 车辆选项 ────────────────────────────────────────────────
    def _vehicle_cost(self, vehicle: dict) -> float:
        return vehicle_cost(
            vehicle, self.lane, mode=self.cost_mode, cost_params=vehicle.get("cost_params")
        )["cost_yuan"]

    def _make_vehicle_option(self, vehicles: list[dict]) -> dict:
        """Build one deterministic option from concrete vehicle type rows."""
        ids = [v["vehicle_type_id"] for v in vehicles]
        cost = sum(self._vehicle_cost(v) for v in vehicles)
        volume = sum(float(v.get("volume_m3", 0.0)) for v in vehicles)
        weight = sum(float(v.get("max_weight_kg", 0.0)) for v in vehicles)
        ratio = volume / (weight / 1000.0) if weight else 0.0
        return {
            "vehicle_ids": ids,
            "vehicles": vehicles,
            "total_cost": cost,
            "total_volume_m3": volume,
            "total_weight_kg": weight,
            "density_ratio": ratio,
        }

    def _build_vehicle_options(self) -> list[dict]:
        """Generate combinations that reflect the currently available fleet.

        Pool mode treats availability counts as hard limits.  Batch mode keeps
        the historical three-vehicle search bound because vehicles are
        unlimited there and each dispatch is independently costed.
        """
        templates: dict[str, dict] = {}
        for vehicle in self.fleet:
            templates.setdefault(vehicle["vehicle_type_id"], vehicle)
        if not templates:
            return []
        if self.order_transport_policy == WHOLE_ORDER_POLICY:
            # Compare vehicle types; one candidate may co-load several whole orders.
            options = [
                self._make_vehicle_option([v])
                for tid, v in templates.items()
                if self.vehicle_availability is None or self.vehicle_availability.get(tid, 0) > 0
            ]
            return sorted(options, key=lambda o: (o["total_cost"], o["vehicle_ids"]))

        type_ids = list(templates)
        if self.vehicle_availability is None:
            limits = [3] * len(type_ids)
            max_total = 3
        else:
            limits = [
                min(16, max(0, int(self.vehicle_availability.get(tid, 0)))) for tid in type_ids
            ]
            max_total = min(sum(limits), 16)

        options: list[dict] = []
        seen: set[tuple[str, ...]] = set()
        for counts in product(*(range(limit + 1) for limit in limits)):
            if not any(counts) or sum(counts) > max_total:
                continue
            vehicles: list[dict] = []
            for tid, count in zip(type_ids, counts):
                vehicles.extend([templates[tid]] * count)
            ids = tuple(v["vehicle_type_id"] for v in vehicles)
            if ids in seen:
                continue
            seen.add(ids)
            options.append(self._make_vehicle_option(vehicles))

        options.sort(key=lambda o: (o["total_cost"], len(o["vehicles"]), o["vehicle_ids"]))
        return options

    # ── 车辆可用池（交互式模拟用；不调用 add_vehicles = 不限量，行为与现状一致）──
    def add_vehicles(self, vehicles: list[dict]) -> dict[str, int]:
        """车辆到场加入可用池；首次调用即进入「车辆池模式」（按可用辆数受限）。"""
        if self.vehicle_availability is None:
            self.vehicle_availability = {v["vehicle_type_id"]: 0 for v in self.fleet}
        for v in vehicles:
            tid = v["vehicle_type_id"]
            self.vehicle_availability[tid] = self.vehicle_availability.get(tid, 0) + 1
        self._refresh_options()
        return dict(self.vehicle_availability)

    def _option_available(self, option: dict) -> bool:
        if self.vehicle_availability is None:
            return True
        counts: dict[str, int] = {}
        for tid in option["vehicle_ids"]:
            counts[tid] = counts.get(tid, 0) + 1
        return all(self.vehicle_availability.get(tid, 0) >= c for tid, c in counts.items())

    def _refresh_options(self) -> None:
        if self.vehicle_availability is None:
            return
        self._options = [o for o in self._build_vehicle_options() if self._option_available(o)]
        self._single_options = sorted(
            [o for o in self._options if len(o["vehicles"]) == 1],
            key=lambda o: -o["total_volume_m3"],
        )

    def _consume_vehicles(self, option: dict) -> None:
        if self.vehicle_availability is None:
            return
        for tid in option["vehicle_ids"]:
            self.vehicle_availability[tid] = max(0, self.vehicle_availability.get(tid, 0) - 1)
        self._refresh_options()

    def _backhaul(self, option: dict) -> float:
        if not self.include_backhaul:
            return 0.0
        return sum(backhaul_expected(self.lane) for _ in option["vehicles"])

    # ── 优先级与贪心填充 ───────────────────────────────────────
    def _priority_sort(
        self,
        orders: list[dict],
        day: int | None = None,
        hour: float | None = None,
    ) -> list[dict]:
        def key(o: dict):
            urgent = 1 if (o.get("must_ship_same_day") or o.get("urgent") or o.get("fresh")) else 0
            deadline_slack = int(o.get("deadline_day") or day) - int(day) if day is not None else 0
            waited_minutes = 0.0
            if day is not None and hour is not None:
                waited_minutes = max(
                    0.0,
                    (int(day) - int(o.get("arrival_day") or day)) * 1440.0
                    + (float(hour) - float(o.get("arrival_hour") or 0.0)) * 60.0,
                )
            revenue = price_order(o, self.rate_table)["p"]
            gap = abs(order_density_ratio(o) - self._ref_ratio)
            heavy_priority = 0 if classify_order_density(o).label == "重货" else 1
            return (
                -urgent,
                heavy_priority,
                deadline_slack,
                -waited_minutes,
                -revenue,
                gap,
                str(o.get("order_id") or ""),
            )

        return sorted(orders, key=key)

    def _weighted_priority_sort(self, orders: list[dict], weights) -> list[dict]:
        """按 RL 排序权重排序：w_urgent 加急优先、w_revenue 运费、w_density 容重差惩罚。"""
        wu, wr, wd = (float(x) for x in weights)
        max_rev = max((price_order(o, self.rate_table)["p"] for o in orders), default=1.0)
        ref = self._ref_ratio or 1.0

        def key(o: dict):
            urgent = 1 if (o.get("must_ship_same_day") or o.get("urgent") or o.get("fresh")) else 0
            revenue = price_order(o, self.rate_table)["p"] / max_rev
            gap = abs(order_density_ratio(o) - self._ref_ratio) / ref
            return -(wu * urgent + wr * revenue - wd * gap)

        return sorted(orders, key=key)

    def _policy_state(
        self, day: int, hour: float | None, pool: CargoPool, candidate: dict | None
    ) -> dict:
        """构造 policy.act 的 state（纯 dict，不反向依赖策略模块）。"""
        return {
            "day": day,
            "hour": hour,
            "pending": pool.pending(day, hour),
            "candidate": candidate,
            "lane": self.lane,
            "fleet": self.fleet,
            "rate_table": self.rate_table,
        }

    @staticmethod
    def _quantity_that_fits(order: dict, rem_volume: float, rem_weight: float) -> int:
        """Return the maximum whole-piece quantity that fits both capacities."""
        quantity = max(0, int(order.get("quantity") or 0))
        if quantity <= 0:
            return 0
        unit_volume = (
            float(order.get("unit_length_m") or 0.0)
            * float(order.get("unit_width_m") or 0.0)
            * float(order.get("unit_height_m") or 0.0)
        )
        unit_weight = float(order.get("unit_weight_kg") or 0.0)
        if unit_volume > 0:
            quantity = min(quantity, int((rem_volume + 1e-9) / unit_volume))
        if unit_weight > 0:
            quantity = min(quantity, int((rem_weight + 1e-9) / unit_weight))
        return max(0, quantity)

    def _greedy_fill(
        self, orders_sorted: list[dict], option: dict, day: int
    ) -> tuple[list[dict], float, float]:
        rem_vol = option["total_volume_m3"]
        rem_wgt = option["total_weight_kg"]
        selected: list[dict] = []
        for o in orders_sorted:
            if not self._pooling_compatible(selected, o):
                continue
            take = self._contract_quantity_that_fits(o, rem_vol, rem_wgt)
            if take <= 0:
                continue
            # 可选：容重适配延迟（论文 δ 阈值，默认关闭；开启时极端容重普通货延迟至次日）
            if (
                self.density_delta is not None
                and not o.get("urgent")
                and o.get("deadline_day", day) > day
                and abs(order_density_ratio(o) - option["density_ratio"]) > self.density_delta
            ):
                continue
            selected_order = (
                o if take == int(o.get("quantity") or 0) else self._partial_order(o, take)
            )
            ov = order_volume_m3(selected_order)
            ow = order_weight_kg(selected_order)
            selected.append(selected_order)
            rem_vol -= ov
            rem_wgt -= ow
        loaded_vol = option["total_volume_m3"] - rem_vol
        loaded_wgt = option["total_weight_kg"] - rem_wgt
        return selected, loaded_vol, loaded_wgt

    def _greedy_fill_dynamic(
        self, orders: list[dict], option: dict, day: int, delta: float
    ) -> tuple[list[dict], float, float]:
        """论文原版"容重适配解码"（周传涵式 37/39/40）。

        R_j(k) = V_j(k)/W_j(k)（剩余容积/剩余载重，每装一单更新）
        D_ij   = |r_i − R_j(k)|
        装载序：加急+滞留优先 → 其余按 D_ij 升序（同 D 运费高者优先）
        延迟池：D_ij > δ 的普通货转入次日（δ 默认 5）

        orders 为候选（已按 arrival/urgency 预筛）；选中的单从池中移除，逐单更新 R_j(k)。
        """
        rem_vol = option["total_volume_m3"]
        rem_wgt = option["total_weight_kg"]
        selected: list[dict] = []
        candidates = list(orders)
        revenue_of = lambda o: price_order(o, self.rate_table)["p"]  # noqa: E731

        def pick_next():
            """从候选中选 D_ij 最小（加急/滞留强制优先；同 D 运费高优先）。"""
            best = None
            best_key = None
            for idx, o in enumerate(candidates):
                if not self._pooling_compatible(selected, o):
                    continue
                if self._contract_quantity_that_fits(o, rem_vol, rem_wgt) <= 0:
                    continue  # 装不下
                urgent = (
                    1
                    if (
                        o.get("must_ship_same_day")
                        or o.get("urgent")
                        or o.get("fresh")
                        or o.get("deadline_day", day) <= day
                    )
                    else 0
                )
                r_i = order_density_ratio(o)
                r_rem = (rem_vol / (rem_wgt / 1000.0)) if rem_wgt > 0 else 0.0
                d_ij = abs(r_i - r_rem)
                key = (-urgent, d_ij, -revenue_of(o))
                if best_key is None or key < best_key:
                    best, best_key = idx, key
            return best

        while candidates:
            idx = pick_next()
            if idx is None:
                break  # 剩余候选都装不下
            o = candidates[idx]
            # 延迟判定：普通货且可延后，且 D_ij > δ → 转次日池（本车不装）
            r_rem = (rem_vol / (rem_wgt / 1000.0)) if rem_wgt > 0 else 0.0
            if (
                delta is not None
                and not o.get("must_ship_same_day")
                and not o.get("urgent")
                and not o.get("fresh")
                and o.get("deadline_day", day) > day
                and abs(order_density_ratio(o) - r_rem) > delta
            ):
                candidates.pop(idx)
                continue
            take = self._contract_quantity_that_fits(o, rem_vol, rem_wgt)
            selected_order = (
                o if take == int(o.get("quantity") or 0) else self._partial_order(o, take)
            )
            selected.append(selected_order)
            candidates.pop(idx)
            rem_vol -= order_volume_m3(selected_order)
            rem_wgt -= order_weight_kg(selected_order)
        loaded_vol = option["total_volume_m3"] - rem_vol
        loaded_wgt = option["total_weight_kg"] - rem_wgt
        return selected, loaded_vol, loaded_wgt

    def _fill(self, orders: list[dict], option: dict, day: int) -> tuple[list[dict], float, float]:
        """统一填充入口：density_decode_delta 开启时走论文动态解码，否则走现有贪心。"""
        if self.density_decode_delta is not None:
            return self._greedy_fill_dynamic(orders, option, day, self.density_decode_delta)
        return self._greedy_fill(orders, option, day)

    def _make_candidate(self, orders: list[dict], option: dict) -> dict:
        revenue = sum(price_order(o, self.rate_table)["p"] for o in orders)
        cost = option["total_cost"]
        backhaul = self._backhaul(option)
        benefit = revenue + backhaul - cost
        loaded_vol = sum(order_volume_m3(o) for o in orders)
        loaded_wgt = sum(order_weight_kg(o) for o in orders)
        return {
            "orders": orders,
            "option": option,
            "revenue": revenue,
            "cost": cost,
            "backhaul_revenue": backhaul,
            "benefit": benefit,
            "volume_utilization": loaded_vol / option["total_volume_m3"],
            "weight_utilization": loaded_wgt / option["total_weight_kg"],
        }

    @staticmethod
    def _partial_order(order: dict, quantity: int) -> dict:
        """Copy an order with only the physically dispatched quantity."""
        result = dict(order)
        original_quantity = max(1, int(order.get("quantity") or 1))
        result["quantity"] = max(0, int(quantity))
        if order.get("cargo_ids") is not None:
            result["cargo_ids"] = list(order["cargo_ids"])[: result["quantity"]]
        if order.get("_unit_freight_currency") is not None:
            result["freight_currency"] = float(order["_unit_freight_currency"]) * result["quantity"]
        elif order.get("freight_currency") not in (None, ""):
            result["freight_currency"] = float(order["freight_currency"]) * (
                result["quantity"] / original_quantity
            )
        result.pop("total_weight_kg", None)
        result.pop("total_volume_m3", None)
        return result

    def _revenue_for_quantities(self, orders: list[dict], quantities: dict[str, int]) -> float:
        return sum(
            price_order(self._partial_order(o, quantities.get(o["order_id"], 0)), self.rate_table)[
                "p"
            ]
            for o in orders
            if quantities.get(o["order_id"], 0) > 0
        )

    @staticmethod
    def _placed_order_quantities(orders: list[dict], deep: dict) -> dict[str, int]:
        """Map BlockSpace cargo ids back to root order ids and piece counts."""
        records = deep.get("result_records") or []
        if deep.get("status") == "capacity_only":
            return {o["order_id"]: int(o.get("quantity") or 0) for o in orders}
        if not records:
            return {}
        quantities: dict[str, int] = {}
        seen: set[str] = set()
        for record in records:
            cargo_id = str(record.get("cargo_id") or "")
            if not cargo_id or cargo_id in seen:
                continue
            order_id = _order_id_for_cargo(orders, cargo_id)
            if order_id is not None:
                quantities[order_id] = quantities.get(order_id, 0) + 1
                seen.add(cargo_id)
        return quantities

    def _whole_order_errors(self, orders, quantities, deep, option):
        errors = []
        for order in orders:
            oid = str(order["order_id"])
            loaded = int(quantities.get(oid, 0))
            if not loaded:
                continue
            if loaded != int(order["quantity"]):
                errors.append(oid)
                continue
            if deep.get("status") == "capacity_only":
                if len(option["vehicles"]) != 1:
                    errors.append(oid)
            else:
                ids = {
                    str(r.get("vehicle_id") or "")
                    for r in deep.get("result_records") or []
                    if _order_id_for_cargo([order], str(r.get("cargo_id") or "")) == oid
                }
                if len(ids) != 1 or "" in ids:
                    errors.append(oid)
        return errors

    def _evaluate_option(
        self, orders: list[dict], option: dict, day: int, *, _whole_retry=True
    ) -> dict:
        """Evaluate one option using the same facts used by dispatch records."""
        candidate = self._make_candidate(orders, option)
        candidate["planning_volume_utilization"] = candidate["volume_utilization"]
        candidate["planning_weight_utilization"] = candidate["weight_utilization"]
        deep = self._deep_check(orders, option, day)
        requested_vehicle_ids = list(option.get("vehicle_ids") or [])
        effective_option = option
        selected_vehicle_ids = set(deep.get("selected_vehicle_ids") or [])
        if self.deep_check == "block_space" and selected_vehicle_ids:
            used_vehicles = [
                vehicle
                for index, vehicle in enumerate(option.get("vehicles") or [])
                if f"{vehicle.get('vehicle_type_id', '')}-{index + 1}" in selected_vehicle_ids
            ]
            if used_vehicles:
                effective_option = self._make_vehicle_option(used_vehicles)
        quantities = self._placed_order_quantities(orders, deep)
        whole_errors = self._whole_order_errors(orders, quantities, deep, effective_option)
        if self.order_transport_policy == WHOLE_ORDER_POLICY and whole_errors and _whole_retry:
            retained = [
                o
                for o in orders
                if o["order_id"] not in whole_errors and quantities.get(o["order_id"], 0)
            ]
            if retained:
                # One bounded retry, with a fresh complete safety check. Never trim
                # pieces from the returned layout and call the remainder approved.
                retry = self._evaluate_option(retained, option, day, _whole_retry=False)
                retry["whole_order_excluded_ids"] = list(whole_errors)
                return retry
        loaded_orders = [o for o in orders if quantities.get(o["order_id"], 0) > 0]
        selected_pieces = sum(int(o.get("quantity") or 0) for o in orders)
        loaded_pieces = sum(quantities.values())

        if deep.get("status") == "capacity_only":
            loaded_volume = sum(order_volume_m3(o) for o in loaded_orders)
            loaded_weight = sum(order_weight_kg(o) for o in loaded_orders)
        else:
            loaded_volume = float(deep.get("placed_volume_m3", 0.0))
            loaded_weight = sum(
                float(o.get("unit_weight_kg") or 0.0) * quantities.get(o["order_id"], 0)
                for o in orders
            )

        deep_status = str(deep.get("status") or "unknown")
        proof = audit_rule_results(deep.get("post_check"), _RULES_ALL)
        hard_failed = (
            deep_status in {"blocked", "deep_check_failed"}
            or bool(deep.get("rule_fail_count", 0))
            or bool(proof["failed_rules"])
        )
        review_required = (
            deep_status == "needs_review"
            or bool(deep.get("rule_review_count", 0))
            or bool(proof["review_rules"])
        )
        all_placed = loaded_pieces == selected_pieces and not deep.get("unplaced_3d", 0)
        safety_verified = self.deep_check != "block_space" or (
            proof["complete"]
            and deep_status in {"ok", "partial"}
            and not hard_failed
            and not review_required
        )
        # Fleet-chain aggregation may retain only per-cargo reasons or warnings.
        timed_out = _search_timed_out(deep)

        candidate.update(
            {
                "deep_check": deep,
                "loaded_quantities": quantities,
                "loaded_orders": loaded_orders,
                "selected_piece_count": selected_pieces,
                "loaded_piece_count": loaded_pieces,
                "revenue": self._revenue_for_quantities(orders, quantities),
                "option": effective_option,
                "requested_vehicle_ids": requested_vehicle_ids,
                "cost": effective_option["total_cost"],
                "backhaul_revenue": self._backhaul(effective_option),
                "volume_utilization": loaded_volume / effective_option["total_volume_m3"]
                if effective_option["total_volume_m3"]
                else 0.0,
                "weight_utilization": loaded_weight / effective_option["total_weight_kg"]
                if effective_option["total_weight_kg"]
                else 0.0,
                "complete_3d": bool(all_placed and safety_verified),
                "safety_verified": bool(safety_verified),
                "hard_safety_failed": bool(hard_failed),
                "review_required": bool(review_required),
                "whole_order_valid": not whole_errors,
                "whole_order_rejected_ids": whole_errors,
                "order_transport_policy": self.order_transport_policy,
                "rule_evaluation": proof,
                "search_status": (
                    "TIMEOUT_INCOMPLETE"
                    if timed_out
                    else "NOT_EVALUATED"
                    if deep_status in {"capacity_only", "deep_check_failed"}
                    else "SEARCH_FINISHED"
                ),
                "unplaced_feasibility": "NOT_PROVEN_INFEASIBLE",
                "actual_piece_fulfillment": loaded_pieces / selected_pieces
                if selected_pieces
                else 0.0,
            }
        )
        candidate["benefit"] = (
            candidate["revenue"] + candidate["backhaul_revenue"] - candidate["cost"]
        )
        candidate["trigger_volume_utilization"] = candidate["planning_volume_utilization"]
        candidate["trigger_weight_utilization"] = candidate["planning_weight_utilization"]
        return candidate

    def _candidate_rank(self, candidate: dict, required_ids: set[str] | None = None) -> tuple:
        required_ids = required_ids or set()
        loaded_ids = {
            oid
            for oid, quantity in (candidate.get("loaded_quantities") or {}).items()
            if quantity > 0
        }
        forced_coverage = len(required_ids & loaded_ids)
        deep = candidate.get("deep_check") or {}
        hard_safe = not candidate.get("hard_safety_failed", False) and deep.get("status") not in {
            "blocked",
            "deep_check_failed",
        }
        if self.order_transport_policy == WHOLE_ORDER_POLICY:
            hard_safe = hard_safe and candidate.get("whole_order_valid", False)
        gate_ok = self._passes_gate(candidate)[0]
        return (
            1 if hard_safe else 0,
            1 if candidate.get("safety_verified", False) else 0,
            1 if gate_ok else 0,
            forced_coverage,
            1 if candidate.get("benefit", 0.0) > 0 else 0,
            float(candidate.get("benefit", 0.0)),
            int(candidate.get("loaded_piece_count", 0)),
            max(
                float(candidate.get("trigger_volume_utilization", 0.0)),
                float(candidate.get("trigger_weight_utilization", 0.0)),
            ),
            -float(candidate.get("cost", 0.0)),
            -len(candidate.get("option", {}).get("vehicles", [])),
        )

    def _safe_single_vehicle_subcandidates(self, candidate: dict) -> list[dict]:
        """Expose independently safe vehicles hidden by a low aggregate utilization."""
        if self.order_transport_policy == WHOLE_ORDER_POLICY:
            return []  # A per-vehicle slice could silently split an order.
        option = candidate.get("option") or {}
        vehicles = list(option.get("vehicles") or [])
        deep = candidate.get("deep_check") or {}
        if (
            self.deep_check != "block_space"
            or len(vehicles) <= 1
            or candidate.get("hard_safety_failed")
            or candidate.get("review_required")
            or not candidate.get("safety_verified")
        ):
            return []

        records = list(deep.get("result_records") or [])
        vehicle_by_id = {
            f"{vehicle.get('vehicle_type_id', '')}-{index}": vehicle
            for index, vehicle in enumerate(vehicles, 1)
        }
        source_orders = list(candidate.get("orders") or [])
        results: list[dict] = []
        for utilization in deep.get("vehicle_utilization") or []:
            vehicle_id = str(utilization.get("vehicle_id") or "")
            vehicle = vehicle_by_id.get(vehicle_id)
            if vehicle is None:
                continue
            volume_utilization = float(utilization.get("volume_utilization") or 0.0)
            weight_utilization = float(utilization.get("weight_utilization") or 0.0)
            if max(volume_utilization, weight_utilization) + 1e-12 < self.min_utilization_h:
                continue
            vehicle_records = [
                deepcopy(row) for row in records if str(row.get("vehicle_id") or "") == vehicle_id
            ]
            if not vehicle_records:
                continue
            sub_deep = deepcopy(deep)
            sub_deep.update(
                {
                    "placed_3d": len(vehicle_records),
                    "unplaced_3d": 0,
                    "placed_volume_m3": float(utilization.get("placed_volume_m3") or 0.0),
                    "placed_weight_kg": float(utilization.get("placed_weight_kg") or 0.0),
                    "result_records": vehicle_records,
                    "unplaced_records": [],
                    "selected_vehicle_ids": [vehicle_id],
                    "vehicle_utilization": [deepcopy(utilization)],
                }
            )
            quantities = self._placed_order_quantities(source_orders, sub_deep)
            loaded_orders = [
                self._partial_order(order, quantities[str(order["order_id"])])
                for order in source_orders
                if quantities.get(str(order["order_id"]), 0) > 0
            ]
            loaded_pieces = sum(quantities.values())
            if not loaded_orders or loaded_pieces != len(vehicle_records):
                continue
            sub_option = self._make_vehicle_option([vehicle])
            subcandidate = self._make_candidate(loaded_orders, sub_option)
            subcandidate.update(
                {
                    "planning_volume_utilization": volume_utilization,
                    "planning_weight_utilization": weight_utilization,
                    "trigger_volume_utilization": volume_utilization,
                    "trigger_weight_utilization": weight_utilization,
                    "deep_check": sub_deep,
                    "loaded_quantities": quantities,
                    "loaded_orders": loaded_orders,
                    "selected_piece_count": loaded_pieces,
                    "loaded_piece_count": loaded_pieces,
                    "requested_vehicle_ids": list(sub_option["vehicle_ids"]),
                    "volume_utilization": volume_utilization,
                    "weight_utilization": weight_utilization,
                    "complete_3d": True,
                    "safety_verified": True,
                    "hard_safety_failed": False,
                    "review_required": False,
                    "actual_piece_fulfillment": 1.0,
                    "operator_confirmation_required": (
                        max(volume_utilization, weight_utilization) < self.dispatch_utilization
                    ),
                }
            )
            subcandidate["revenue"] = self._revenue_for_quantities(source_orders, quantities)
            subcandidate["benefit"] = (
                subcandidate["revenue"] + subcandidate["backhaul_revenue"] - subcandidate["cost"]
            )
            if self._passes_gate(subcandidate)[0]:
                results.append(subcandidate)
        return results

    def _cheapest_covering(self, orders: list[dict]) -> dict | None:
        total_v = sum(order_volume_m3(o) for o in orders)
        total_w = sum(order_weight_kg(o) for o in orders)
        for opt in self._options:
            if (
                opt["total_volume_m3"] >= total_v - 1e-9
                and opt["total_weight_kg"] >= total_w - 1e-9
            ):
                return opt
        return None

    def _vehicle_option_from_type_ids(self, type_ids: list) -> dict:
        """按车型 id 列表重建车辆组合 option（CP-SAT 结果 → 引擎 option 结构）。"""
        from collections import Counter

        counts = Counter(type_ids)
        vehicles: list[dict] = []
        for tid, c in counts.items():
            base = next(v for v in self.fleet if v["vehicle_type_id"] == tid)
            vehicles.extend([base] * c)
        ids = [v["vehicle_type_id"] for v in vehicles]
        cost = sum(self._vehicle_cost(v) for v in vehicles)
        vol = sum(v["volume_m3"] for v in vehicles)
        wgt = sum(v["max_weight_kg"] for v in vehicles)
        ratio = vol / (wgt / 1000.0) if wgt else 0.0
        return {
            "vehicle_ids": ids,
            "vehicles": vehicles,
            "total_cost": cost,
            "total_volume_m3": vol,
            "total_weight_kg": wgt,
            "density_ratio": ratio,
        }

    def _cp_sat_forced(self, day: int, pool: CargoPool, required_orders: list[dict]):
        """CP-SAT 精确选货+选车：必装 required_orders，其余可选（可延时）。失败返回 None（回退贪心）。"""
        if not required_orders:
            return None
        try:
            from .cp_sat_allocator import solve_allocation
        except Exception:
            return None
        pending = pool.pending(day)
        if not pending:
            return None
        orders = [
            {
                "order_id": o["order_id"],
                "freight_currency": o.get("freight_currency", 0.0),
                "total_volume_m3": order_volume_m3(o),
                "total_weight_kg": order_weight_kg(o),
                "urgent": o.get("urgent", False),
            }
            for o in pending
        ]
        required = [o["order_id"] for o in required_orders]
        res = solve_allocation(
            orders,
            self.fleet,
            ship_all=False,
            required_order_ids=required,
            time_limit_s=self.ortools_time_limit_s,
        )
        if not res.get("benefit") or not res.get("selected_order_ids"):
            return None
        sel = set(res["selected_order_ids"])
        selected = [o for o in pending if o["order_id"] in sel]
        option = self._vehicle_option_from_type_ids(res.get("used_vehicle_type_ids", []))
        if not option["vehicles"]:
            return None
        return selected, option

    def _largest_triggerable(
        self,
        pool: CargoPool,
        day: int,
        *,
        hour: float | None = None,
        require_trigger: bool = True,
        diagnostics: list[dict] | None = None,
    ) -> dict | None:
        """Evaluate every available combination before selecting a dispatch.

        The trigger is still a utilization gate, but the winner is chosen by
        hard-safety status, verified net benefit, and actual pieces placed.
        This prevents the first qualifying single vehicle from masking a more
        profitable multi-vehicle plan.
        """
        candidates = self.propose_candidates(
            pool,
            day,
            hour=hour,
            require_trigger=require_trigger,
            limit=None,
            diagnostics=diagnostics,
        )
        return candidates[0] if candidates else None

    def evaluate_allocation(
        self,
        pool: CargoPool,
        day: int,
        *,
        order_quantities: Mapping[str, int],
        vehicle_type_ids: Sequence[str],
        hour: float | None = None,
    ) -> dict:
        """Run the existing deep evaluation for one exact cargo/vehicle choice."""
        if not isinstance(order_quantities, Mapping) or not order_quantities:
            raise ValueError("allocation_order_quantities_required")
        normalized_quantities: dict[str, int] = {}
        for raw_order_id, raw_quantity in order_quantities.items():
            order_id = str(raw_order_id or "").strip()
            if not order_id or order_id in normalized_quantities:
                raise ValueError("allocation_order_id_invalid")
            if (
                isinstance(raw_quantity, bool)
                or not isinstance(raw_quantity, int)
                or raw_quantity <= 0
            ):
                raise ValueError(f"allocation_order_quantity_positive_integer_required:{order_id}")
            normalized_quantities[order_id] = raw_quantity
        if isinstance(vehicle_type_ids, (str, bytes)):
            raise ValueError("allocation_vehicle_type_ids_sequence_required")
        try:
            normalized_vehicle_ids = tuple(str(value or "").strip() for value in vehicle_type_ids)
        except TypeError as exc:
            raise ValueError("allocation_vehicle_type_ids_sequence_required") from exc
        if not normalized_vehicle_ids or any(not value for value in normalized_vehicle_ids):
            raise ValueError("allocation_vehicle_type_ids_required")

        pending = {str(order["order_id"]): order for order in pool.pending(day, hour)}
        selected = []
        for order_id, quantity in sorted(normalized_quantities.items()):
            order = pending.get(order_id)
            if order is None:
                raise ValueError(f"allocation_order_unknown:{order_id}")
            available = int(order.get("quantity") or 0)
            if quantity > available:
                raise ValueError(f"allocation_order_quantity_exceeds_pending:{order_id}")
            if self.order_transport_policy == WHOLE_ORDER_POLICY and quantity != available:
                raise ValueError(f"whole_order_quantity_required:{order_id}")
            selected.append(
                dict(order) if quantity == available else self._partial_order(order, quantity)
            )

        templates = {str(vehicle["vehicle_type_id"]): vehicle for vehicle in self.fleet}
        unknown = sorted(set(normalized_vehicle_ids) - set(templates))
        if unknown:
            raise ValueError("allocation_vehicle_type_unknown:" + ",".join(unknown))
        if self.vehicle_availability is not None:
            from collections import Counter

            requested = Counter(normalized_vehicle_ids)
            unavailable = sorted(
                vehicle_type_id
                for vehicle_type_id, count in requested.items()
                if int(self.vehicle_availability.get(vehicle_type_id, 0)) < count
            )
            if unavailable:
                raise ValueError("allocation_vehicle_unavailable:" + ",".join(unavailable))
        option = self._make_vehicle_option(
            [templates[vehicle_type_id] for vehicle_type_id in normalized_vehicle_ids]
        )
        return self._evaluate_option(selected, option, int(day))

    def _whole_order_fallback(self, pending, selected, option, day, reject):
        """Try bounded exclusions after a single-vehicle primary plan fails.

        Refill through the existing selector so pooling, density preferences and
        whole-order capacity checks still apply. No pool or vehicle is consumed.
        """
        stack = [frozenset([o["order_id"]]) for o in reversed(selected)]
        seen_exclusions = set()
        seen_batches = {frozenset(o["order_id"] for o in selected)}
        for _ in range(8):
            if (
                not stack
                or monotonic() >= self._candidate_search_deadline
                or self._candidate_search_calls_left <= 0
            ):
                break
            excluded = stack.pop()
            if excluded in seen_exclusions:
                continue
            seen_exclusions.add(excluded)
            batch, _, _ = self._fill(
                [o for o in pending if o["order_id"] not in excluded], option, day
            )
            signature = frozenset(o["order_id"] for o in batch)
            if not batch or signature in seen_batches:
                continue
            seen_batches.add(signature)
            if len(excluded) < 2:
                stack.extend(excluded | {o["order_id"]} for o in reversed(batch))
            planning = self._make_candidate(batch, option)
            if (
                max(planning["volume_utilization"], planning["weight_utilization"])
                < self.dispatch_utilization
            ):
                reject(option, "planning_trigger_below_threshold", planning)
                continue
            if planning["benefit"] <= 0:
                reject(option, "planning_trigger_and_economic_gate", planning)
                continue
            candidate = self._evaluate_option(batch, option, day)
            passed, reason = self._passes_gate(candidate)
            if passed and max(
                candidate["trigger_volume_utilization"], candidate["trigger_weight_utilization"]
            ) >= self.dispatch_utilization:
                return candidate
            reject(option, reason or "evaluated_trigger_below_threshold", candidate)
        return None

    def propose_candidates(
        self,
        pool: CargoPool,
        day: int,
        *,
        hour: float | None = None,
        require_trigger: bool = True,
        limit: int | None = 3,
        diagnostics: list[dict] | None = None,
    ) -> list[dict]:
        """Return ranked candidates; optional rejection facts never alter selection."""

        def reject(option, reason, candidate=None):
            if diagnostics is None:
                return
            candidate = candidate or {}
            deep = candidate.get("deep_check") or {}
            diagnostics.append(
                {
                    "reason_code": reason,
                    "vehicle_type_ids": list(option.get("vehicle_ids") or []),
                    "scope": "CANDIDATE_FILTER",
                    "deep_check_ran": bool(deep) and deep.get("status") != "capacity_only",
                    "deep_status": deep.get("status"),
                    "search_status": candidate.get("search_status"),
                    "unplaced_feasibility": candidate.get("unplaced_feasibility"),
                    "volume_utilization": candidate.get("volume_utilization"),
                    "weight_utilization": candidate.get("weight_utilization"),
                    "trigger_threshold": self.dispatch_utilization,
                    "blocking_rules": [
                        {"rule_id": r.get("rule_id"), "status": r.get("status")}
                        for r in deep.get("post_check") or []
                        if r.get("status") in {"fail", "manual_review"}
                    ],
                }
            )

        search_deadline = monotonic() + self.time_budget_seconds
        pending = self._priority_sort(pool.pending(day, hour), day, hour)
        if not pending or not self._options:
            return []
        candidates: list[dict] = []
        primary_batches = []
        for option in self._options:
            if not self._option_available(option):
                continue
            selected, _loaded_volume, _loaded_weight = self._fill(pending, option, day)
            primary_batches.append((option, selected))
            if not selected:
                reject(option, "no_order_selected_by_capacity_or_contract")
                continue
            planning_candidate = self._make_candidate(selected, option)
            planning_trigger = max(
                planning_candidate["volume_utilization"],
                planning_candidate["weight_utilization"],
            )
            if require_trigger and (
                planning_trigger < self.dispatch_utilization
                and len(option.get("vehicles") or []) <= 1
            ):
                reject(option, "planning_trigger_below_threshold", planning_candidate)
                continue
            if require_trigger and (
                planning_trigger < self.dispatch_utilization and planning_candidate["benefit"] <= 0
            ):
                reject(option, "planning_trigger_and_economic_gate", planning_candidate)
                continue
            candidate = self._evaluate_option(selected, option, day)
            if candidate.get("loaded_piece_count", 0) > 0:
                candidates.append(candidate)
                candidates.extend(self._safe_single_vehicle_subcandidates(candidate))
            else:
                reject(
                    option,
                    "deep_check_failed"
                    if candidate.get("deep_check", {}).get("status") == "deep_check_failed"
                    else "no_placed_cargo",
                    candidate,
                )
        if (
            require_trigger
            and self.strategy == "S1"
            and self.order_transport_policy == WHOLE_ORDER_POLICY
            and self.deep_check == "block_space"
        ):
            self._candidate_search_deadline = search_deadline
            self._candidate_search_calls_left = 3
            try:
                for option, selected in primary_batches:
                    if len(option["vehicles"]) != 1 or any(
                        c["option"]["vehicle_ids"] == option["vehicle_ids"]
                        and self._passes_gate(c)[0]
                        and max(c["trigger_volume_utilization"], c["trigger_weight_utilization"])
                        >= self.dispatch_utilization
                        for c in candidates
                    ):
                        continue
                    alternative = self._whole_order_fallback(pending, selected, option, day, reject)
                    if alternative is not None:
                        candidates.append(alternative)
            finally:
                del self._candidate_search_deadline
                del self._candidate_search_calls_left
        if not candidates:
            return []

        if require_trigger:
            eligible = []
            for candidate in candidates:
                if (
                    max(
                        candidate.get("trigger_volume_utilization", 0.0),
                        candidate.get("trigger_weight_utilization", 0.0),
                    )
                    >= self.dispatch_utilization
                    or bool(candidate.get("operator_confirmation_required"))
                    or (
                        len(candidate.get("option", {}).get("vehicles", [])) > 1
                        and candidate.get("benefit", 0.0) > 0
                    )
                ):
                    eligible.append(candidate)
                else:
                    reject(candidate["option"], "evaluated_trigger_below_threshold", candidate)
            candidates = eligible
        unique: dict[tuple, dict] = {}
        for candidate in candidates:
            signature = (
                tuple(candidate.get("option", {}).get("vehicle_ids") or []),
                tuple(sorted((candidate.get("loaded_quantities") or {}).items())),
            )
            current = unique.get(signature)
            if current is None or self._candidate_rank(candidate) > self._candidate_rank(current):
                unique[signature] = candidate
        ranked = sorted(unique.values(), key=self._candidate_rank, reverse=True)
        if limit is None:
            return ranked
        return ranked[: max(0, int(limit))]

    def _loaded_due_order_ids(self, pool, candidate, day, hour):
        """Determine exception eligibility from original orders actually carried."""
        if self.business_contract is None:
            due_ids = {o["order_id"] for o in pool.forced_set(day, hour)}
        else:
            due_ids = {
                o["order_id"]
                for o in pool.pending(day, hour)
                if order_dispatch_obligation(o, day=day, hour=self._contract_hour(hour))["due"]
            }
        return {
            oid
            for oid, quantity in (candidate.get("loaded_quantities") or {}).items()
            if quantity > 0 and oid in due_ids
        }

    def _expand_forced(
        self,
        day: int,
        pool: CargoPool,
        forced: list[dict],
        hour: float | None = None,
    ) -> dict | None:
        """Build due candidates under the active whole-order or legacy contract."""
        forced_ids = {o["order_id"] for o in forced}
        others = self._priority_sort(
            [o for o in pool.pending(day, hour) if o["order_id"] not in forced_ids],
            day,
            hour,
        )
        candidates: list[dict] = []
        for option in self._options:
            rem_volume = float(option["total_volume_m3"])
            rem_weight = float(option["total_weight_kg"])
            selected: list[dict] = []
            for order in list(forced) + others:
                if not self._pooling_compatible(selected, order):
                    continue
                take = self._contract_quantity_that_fits(order, rem_volume, rem_weight)
                if take <= 0:
                    continue
                selected_order = (
                    order
                    if take == int(order.get("quantity") or 0)
                    else self._partial_order(order, take)
                )
                selected.append(selected_order)
                rem_volume -= order_volume_m3(selected_order)
                rem_weight -= order_weight_kg(selected_order)
            if not selected:
                continue
            candidate = self._evaluate_option(selected, option, day)
            if candidate.get("loaded_piece_count", 0) > 0 and self._loaded_due_order_ids(
                pool, candidate, day, hour
            ):
                candidates.append(candidate)
        if not candidates:
            return None
        return max(candidates, key=lambda c: self._candidate_rank(c, forced_ids))

    # ── 发运 ───────────────────────────────────────────────────

    def _passes_gate(self, cand: dict) -> tuple[bool, str]:
        """Apply hard safety, economic, and truthful utilization gates."""
        deep = cand.get("deep_check") or {}
        if cand.get("loaded_piece_count", 0) <= 0:
            return False, "no_placed_cargo"
        if (
            self.order_transport_policy == WHOLE_ORDER_POLICY
            and cand.get("whole_order_valid") is False
        ):
            return False, "whole_order_same_vehicle_required"
        if self.deep_check == "block_space":
            proof = audit_rule_results(deep.get("post_check"), _RULES_ALL)
            if not proof["complete"]:
                return False, "rule_evaluation_incomplete"
            if proof["failed_rules"]:
                return False, "hard_safety_rule_failed"
            if proof["review_rules"]:
                return False, "manual_safety_review_required"
        if (
            cand.get("hard_safety_failed")
            or deep.get("status") in {"blocked", "deep_check_failed"}
            or deep.get("rule_fail_count", 0)
        ):
            return False, "hard_safety_rule_failed"
        if self.deep_check == "block_space":
            if (
                cand.get("review_required")
                or deep.get("rule_review_count", 0)
                or not cand.get("safety_verified", False)
            ):
                return False, "manual_safety_review_required"
            gate_volume = float(cand.get("volume_utilization", 0.0))
            gate_weight = float(cand.get("weight_utilization", 0.0))
        else:
            gate_volume = float(
                cand.get("trigger_volume_utilization", cand.get("volume_utilization", 0.0))
            )
            gate_weight = float(
                cand.get("trigger_weight_utilization", cand.get("weight_utilization", 0.0))
            )
        if cand.get("benefit", 0.0) <= 0:
            return False, "non_positive_benefit"
        utilization = utilization_check(
            {
                "vehicle_utilization": deep.get("vehicle_utilization"),
                "volume_utilization": gate_volume,
                "weight_utilization": gate_weight,
            },
            threshold=self.min_utilization_h,
            vehicle_count=len(cand.get("option", {}).get("vehicles") or []) or 1,
        )
        if not utilization["passed"]:
            return False, utilization["reason"]
        return True, ""

    def _deep_check(self, orders: list[dict], opt: dict, day: int) -> dict:
        key = (
            day,
            tuple(
                (
                    str(o["order_id"]),
                    int(o.get("quantity") or 0),
                    float(o.get("unit_length_m") or 0.0),
                    float(o.get("unit_width_m") or 0.0),
                    float(o.get("unit_height_m") or 0.0),
                    float(o.get("unit_weight_kg") or 0.0),
                    str(o.get("category") or ""),
                    str(o.get("shape") or ""),
                    tuple(str(value) for value in o.get("cargo_ids") or ()),
                )
                for o in orders
            ),
            tuple(opt.get("vehicle_ids") or []),
        )
        cached = self._deep_cache.get(key)
        if cached is not None:
            return cached
        if self.deep_check != "block_space":
            result = {"status": "capacity_only"}
            self._deep_cache[key] = result
            return result
        search_deadline = getattr(self, "_candidate_search_deadline", None)
        if search_deadline is not None:
            if monotonic() >= search_deadline:
                return {"status": "partial", "time_budget_exhausted": True}
            if self._candidate_search_calls_left <= 0:
                return {
                    "status": "deep_check_failed",
                    "error": "candidate_search_call_budget_exhausted",
                }
            self._candidate_search_calls_left -= 1
        try:
            result = self._run_block_space(orders, opt, day)
        except Exception as exc:  # noqa: BLE001
            result = {"status": "deep_check_failed", "error": str(exc)}
        # A shortened fallback deadline must not poison the normal solver cache.
        if search_deadline is None or not _search_timed_out(result):
            self._deep_cache[key] = result
        return result

    def _run_block_space(self, orders: list[dict], opt: dict, day: int) -> dict:
        temporary_work_dir = self.work_dir is None
        work = (
            Path(tempfile.mkdtemp(prefix="dd_v1_")) if temporary_work_dir else Path(self.work_dir)
        )
        work.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(
            repr(
                (
                    day,
                    [
                        (
                            o["order_id"],
                            int(o.get("quantity") or 0),
                            tuple(str(value) for value in o.get("cargo_ids") or ()),
                        )
                        for o in orders
                    ],
                    opt.get("vehicle_ids"),
                )
            ).encode("utf-8")
        ).hexdigest()[:10]
        try:
            budget = self.time_budget_seconds
            search_deadline = getattr(self, "_candidate_search_deadline", None)
            if search_deadline is not None:
                budget = max(1e-6, min(budget, search_deadline - monotonic()))
            result = block_space_3d(
                orders,
                opt["vehicles"],
                work_dir=work,
                time_budget_seconds=budget,
                tag=f"day{day:02d}_{digest}",
                **({"layout_refinement_enabled": True} if self.layout_refinement_enabled else {}),
            )
        finally:
            if temporary_work_dir:
                shutil.rmtree(work)
        records = self._as_records(result.get("result_df"))
        from src.loadagent.domain.cargo_geometry import validate_cylinder_records

        validate_cylinder_records(orders, records)
        unplaced = self._as_records(result.get("unplaced_df"))
        post_check = result.get("post_check") or []
        proof = audit_rule_results(post_check, _RULES_ALL)
        fail_count = len(proof["failed_rules"])
        review_count = sum(
            1
            for rule in post_check
            if isinstance(rule, dict) and rule.get("status") == "manual_review"
        )
        warning_count = sum(
            1
            for rule in post_check
            if isinstance(rule, dict) and rule.get("status") in {"warn", "info", "report_only"}
        )
        placed_volume_cm3 = sum(
            float(row.get("dim_x") or 0.0)
            * float(row.get("dim_y") or 0.0)
            * float(row.get("dim_z") or 0.0)
            for row in records
        )
        order_by_id = {str(o["order_id"]): o for o in orders}
        placed_weight = 0.0
        for row in records:
            cargo_id = str(row.get("cargo_id") or "")
            order_id = _order_id_for_cargo(orders, cargo_id)
            if order_id is not None:
                placed_weight += float(order_by_id[order_id].get("unit_weight_kg") or 0.0)
        metrics = result.get("metrics") or {}
        selected_ids = str(metrics.get("selected_vehicle_id") or "")
        selected_vehicle_ids = [item for item in selected_ids.split(",") if item]
        if not selected_vehicle_ids:
            selected_vehicle_ids = list(opt.get("vehicle_ids") or [])
        vehicle_utilization = []
        selected_vehicle_set = set(selected_vehicle_ids)
        for index, vehicle in enumerate(opt.get("vehicles") or []):
            vehicle_id = f"{vehicle.get('vehicle_type_id', '')}-{index + 1}"
            if selected_vehicle_set and vehicle_id not in selected_vehicle_set:
                continue
            vehicle_records = [
                row for row in records if str(row.get("vehicle_id") or "") == vehicle_id
            ]
            used_volume = (
                sum(
                    float(row.get("dim_x") or 0.0)
                    * float(row.get("dim_y") or 0.0)
                    * float(row.get("dim_z") or 0.0)
                    for row in vehicle_records
                )
                / 1_000_000.0
            )
            used_weight = 0.0
            for row in vehicle_records:
                cargo_id = str(row.get("cargo_id") or "")
                order_id = _order_id_for_cargo(orders, cargo_id)
                if order_id is not None:
                    used_weight += float(order_by_id[order_id].get("unit_weight_kg") or 0.0)
            capacity_volume = (
                float(vehicle.get("inner_length_cm") or 0.0)
                * float(vehicle.get("inner_width_cm") or 0.0)
                * float(vehicle.get("inner_height_cm") or 0.0)
                / 1_000_000.0
            )
            capacity_weight = float(vehicle.get("max_weight_kg") or 0.0)
            vehicle_utilization.append(
                {
                    "vehicle_id": vehicle_id,
                    "vehicle_type_id": vehicle.get("vehicle_type_id"),
                    "placed_piece_count": len(vehicle_records),
                    "placed_volume_m3": round(used_volume, 6),
                    "placed_weight_kg": round(used_weight, 3),
                    "volume_utilization": round(used_volume / capacity_volume, 6)
                    if capacity_volume
                    else 0.0,
                    "weight_utilization": round(used_weight / capacity_weight, 6)
                    if capacity_weight
                    else 0.0,
                }
            )
        return {
            "status": result.get("status", "unknown"),
            "placed_3d": len(records),
            "unplaced_3d": len(unplaced),
            "rule_fail_count": fail_count,
            "rule_review_count": review_count,
            "rule_warning_count": warning_count,
            "placed_volume_m3": placed_volume_cm3 / 1_000_000.0,
            "placed_weight_kg": placed_weight,
            "result_records": records,
            "unplaced_records": unplaced,
            "post_check": post_check,
            "selected_vehicle_ids": selected_vehicle_ids,
            "vehicle_utilization": vehicle_utilization,
            "planner_metrics": metrics,
            "planner_evidence": {
                "contract_version": "loadagent-source-planner-evidence-v1",
                "status": result.get("status", "unknown"),
                "elapsed": result.get("elapsed"),
                "metrics": deepcopy(metrics),
                "candidate_audit": deepcopy(result.get("candidate_audit") or []),
            },
            "errors": result.get("errors") or [],
            "warnings": result.get("warnings") or [],
        }

    def _dispatch(
        self,
        day: int,
        hour: float | None,
        pool: CargoPool,
        orders: list[dict],
        decision_log: list[dict],
        dispatches: list[dict],
        *,
        forced: bool,
        vehicle_option: dict | None = None,
    ) -> None:
        """Commit only physically placed pieces and retain explicit status."""
        if not orders:
            return
        if not self._contract_window_open(hour):
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "contract_block",
                    "reason_code": "dispatch_window_closed",
                    "note": "dispatch_window_closed",
                }
            )
            return
        orders = self._contract_compatible_orders(orders)
        if not orders:
            return
        if not self._options:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "reason_code": "no_available_vehicle",
                    "note": "no_available_vehicle",
                }
            )
            return

        option = vehicle_option or self._cheapest_covering(orders)
        if option is not None and not self._option_available(option):
            option = None
        fallback_partial = option is None
        if option is None:
            option = max(self._options, key=lambda item: item["total_volume_m3"])
            orders, _loaded_volume, _loaded_weight = self._fill(
                self._priority_sort(orders, day, hour), option, day
            )
        if not orders:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "contract_block" if self.business_contract else "wait",
                    "note": (
                        "order_split_forbidden_or_no_whole_order_fits"
                        if self.business_contract is not None
                        and not self.business_contract["pooling"]["allow_order_split"]
                        else "no_cargo_fits_available_vehicle"
                    ),
                }
            )
            return

        candidate = self._evaluate_option(orders, option, day)
        option = candidate.get("option") or option
        if self.order_transport_policy == WHOLE_ORDER_POLICY:
            original = [
                pool.orders[oid]
                for oid in candidate.get("loaded_quantities", {})
                if oid in pool.orders
            ]
            errors = self._whole_order_errors(
                original,
                candidate.get("loaded_quantities") or {},
                candidate.get("deep_check") or {},
                option,
            )
            if errors or not candidate.get("whole_order_valid", False):
                decision_log.append(
                    {
                        "day": day,
                        "hour": hour,
                        "event": "wait",
                        "action": "whole_order_block",
                        "reason_code": "whole_order_same_vehicle_required",
                        "note": "whole_order_same_vehicle_required",
                        "order_ids": errors or candidate.get("whole_order_rejected_ids", []),
                    }
                )
                return
        if self.deep_check == "block_space" and not candidate["rule_evaluation"]["complete"]:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "review_block",
                    "note": "rule_evaluation_incomplete",
                    "reason_code": "rule_evaluation_incomplete",
                    "deep_check": candidate.get("deep_check") or {},
                    "rule_evaluation": candidate["rule_evaluation"],
                }
            )
            return
        if candidate.get("hard_safety_failed"):
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "safety_block",
                    "note": "hard_safety_rule_failed",
                    "deep_check": candidate.get("deep_check") or {},
                }
            )
            return
        if self.deep_check == "block_space" and (
            candidate.get("review_required") or not candidate.get("safety_verified", False)
        ):
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "review_block",
                    "note": "manual_safety_review_required",
                    "deep_check": candidate.get("deep_check") or {},
                }
            )
            return
        loaded_quantities = candidate.get("loaded_quantities") or {}
        if (
            forced
            and self.strategy == "S1"
            and loaded_quantities
            and not self._loaded_due_order_ids(pool, candidate, day, hour)
        ):
            # A bounded geometry retry may have excluded every due order. The
            # regular dispatch loop must then apply its original trigger/gates.
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "reason_code": "forced_deadline_order_missing",
                    "note": "最终承运票不含到期订单，未使用到期例外；按普通发运门槛评估",
                    "order_ids": sorted(loaded_quantities),
                }
            )
            return
        if not forced:
            allowed, reason = self._passes_gate(candidate)
            if not allowed:
                decision_log.append(
                    {
                        "day": day,
                        "hour": hour,
                        "event": "wait",
                        "action": "wait",
                        "reason_code": reason,
                        "note": reason,
                    }
                )
                return
        if not loaded_quantities:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "note": "no_placed_cargo",
                    "deep_check": candidate.get("deep_check") or {},
                }
            )
            return
        if (
            self.business_contract is not None
            and not self.business_contract["pooling"]["allow_order_split"]
        ):
            split_order_ids = [
                order["order_id"]
                for order in orders
                if 0
                < int(loaded_quantities.get(order["order_id"], 0))
                < int(order.get("quantity") or 0)
            ]
            if split_order_ids:
                decision_log.append(
                    {
                        "day": day,
                        "hour": hour,
                        "event": "wait",
                        "action": "contract_block",
                        "note": "order_split_forbidden",
                        "order_ids": split_order_ids,
                    }
                )
                return

        snapshots = pool.apply_dispatch_quantities(loaded_quantities, day)
        if not snapshots:
            return
        self._dispatch_seq += 1
        dispatch_id = f"D{day:02d}-{self._dispatch_seq:03d}"
        selected_pieces = sum(int(o.get("quantity") or 0) for o in orders)
        loaded_pieces = sum(int(o.get("quantity") or 0) for o in snapshots)
        partial = bool(fallback_partial or loaded_pieces < selected_pieces)
        if self.deep_check != "block_space":
            status = "CAPACITY_ONLY"
        elif candidate.get("review_required"):
            status = "NEEDS_REVIEW"
        elif candidate.get("complete_3d") and not partial:
            status = "COMPLETE_FEASIBLE"
        else:
            status = "PARTIAL_FEASIBLE"

        loaded_orders = [
            o
            for o in orders
            if (candidate.get("loaded_quantities") or {}).get(o["order_id"], 0) > 0
        ]
        density_gap = 0.0
        if loaded_orders:
            density_gap = sum(
                abs(order_density_ratio(o) - option["density_ratio"])
                * int((candidate.get("loaded_quantities") or {}).get(o["order_id"], 0))
                for o in loaded_orders
            ) / max(loaded_pieces, 1)
        deep = candidate.get("deep_check") or {}
        dispatch_hour = self._contract_hour(hour)
        obligations = (
            [
                order_dispatch_obligation(snapshot, day=day, hour=dispatch_hour)
                for snapshot in snapshots
            ]
            if self.business_contract is not None
            else []
        )
        contract_due_ids = {item["order_id"] for item in obligations if item["due"]}
        if forced and contract_due_ids:
            dispatch_reason = "CONTRACT_DEADLINE"
        elif forced:
            dispatch_reason = "FORCED_DEADLINE"
        else:
            dispatch_reason = "ECONOMIC_THRESHOLD"
        breach_cost_avoided = sum(
            float(snapshot.get("breach_cost_yuan") or 0.0)
            for snapshot in snapshots
            if snapshot["order_id"] in contract_due_ids
        )
        waiting_cost = sum(float(item["waiting_cost_yuan"]) for item in obligations)
        utilization = utilization_check(
            {
                "vehicle_utilization": deep.get("vehicle_utilization"),
                "volume_utilization": candidate["volume_utilization"],
                "weight_utilization": candidate["weight_utilization"],
            },
            threshold=self.min_utilization_h,
            vehicle_count=len(option["vehicles"]),
        )
        exception_flags = []
        if forced:
            exception_flags.append("DEADLINE_EXCEPTION")
        if candidate["benefit"] <= 0:
            exception_flags.append("NON_POSITIVE_BENEFIT")
        if not utilization["passed"]:
            exception_flags.append(
                "LOW_VEHICLE_UTILIZATION"
                if utilization["reason"] == "per_vehicle_utilization_below_gate"
                else "VEHICLE_UTILIZATION_UNVERIFIED"
            )
        dispatch = {
            "dispatch_id": dispatch_id,
            "day": day,
            "forced": forced,
            "order_transport_policy": self.order_transport_policy,
            "exception_flags": exception_flags,
            "search_status": candidate["search_status"],
            "unplaced_feasibility": candidate["unplaced_feasibility"],
            "dispatch_reason": dispatch_reason,
            "dispatch_hour": _r2(dispatch_hour),
            "partial": partial,
            "status": status,
            "complete": status == "COMPLETE_FEASIBLE",
            "review_required": status == "NEEDS_REVIEW",
            "vehicle_ids": option["vehicle_ids"],
            "requested_vehicle_ids": candidate.get("requested_vehicle_ids", option["vehicle_ids"]),
            "order_count": len(snapshots),
            "piece_count": loaded_pieces,
            "selected_piece_count": selected_pieces,
            "unplaced_piece_count": max(0, selected_pieces - loaded_pieces),
            "revenue": _r2(candidate["revenue"]),
            "cost": _r2(candidate["cost"]),
            "backhaul_revenue": _r2(candidate["backhaul_revenue"]),
            "benefit": _r2(candidate["benefit"]),
            "waiting_cost_yuan": _r2(waiting_cost),
            "breach_cost_avoided_yuan": _r2(breach_cost_avoided),
            "volume_utilization": _r2(candidate["volume_utilization"]),
            "weight_utilization": _r2(candidate["weight_utilization"]),
            "planning_volume_utilization": _r2(candidate.get("planning_volume_utilization", 0.0)),
            "planning_weight_utilization": _r2(candidate.get("planning_weight_utilization", 0.0)),
            "actual_piece_fulfillment": _r2(candidate.get("actual_piece_fulfillment", 0.0)),
            "avg_density_gap": _r2(density_gap),
            "density_gap": _r2(density_gap),
            "deep_check": deep,
            "safety_verified": bool(candidate.get("safety_verified")),
            "order_ids": [s["order_id"] for s in snapshots],
            "orders_snapshot": snapshots,
            "vehicle_utilization": deep.get("vehicle_utilization") or [],
            "business_contract_id": (
                self.business_contract_audit["contract_id"]
                if self.business_contract_audit is not None
                else None
            ),
            "business_contract_revision": (
                self.business_contract_audit["revision"]
                if self.business_contract_audit is not None
                else None
            ),
            "business_contract_sha256": (
                self.business_contract_audit["contract_sha256"]
                if self.business_contract_audit is not None
                else None
            ),
        }
        dispatches.append(dispatch)
        self._consume_vehicles(option)
        decision_log.append(
            {
                "day": day,
                "hour": hour,
                "event": "dispatch",
                "action": "forced_dispatch" if forced else "dispatch",
                "dispatch_id": dispatch_id,
                "order_count": dispatch["order_count"],
                "piece_count": loaded_pieces,
                "vehicle_ids": option["vehicle_ids"],
                "revenue": dispatch["revenue"],
                "cost": dispatch["cost"],
                "benefit": dispatch["benefit"],
                "dispatch_reason": dispatch_reason,
                "waiting_cost_yuan": dispatch["waiting_cost_yuan"],
                "breach_cost_avoided_yuan": dispatch["breach_cost_avoided_yuan"],
                "volume_utilization": dispatch["volume_utilization"],
                "weight_utilization": dispatch["weight_utilization"],
                "planning_volume_utilization": dispatch["planning_volume_utilization"],
                "planning_weight_utilization": dispatch["planning_weight_utilization"],
                "partial": partial,
                "status": status,
                "note": deep.get("status", ""),
            }
        )

    @staticmethod
    def _as_records(df):
        return _records(df)

    @staticmethod
    def _as_records(df):
        if df is None:
            return []
        if hasattr(df, "to_dict"):
            return df.to_dict("records")
        if isinstance(df, list):
            return df
        return list(df)

    # ── 决策循环 ───────────────────────────────────────────────

    def _maybe_dispatch(
        self,
        day: int,
        hour: float | None,
        pool: CargoPool,
        decision_log: list[dict],
        dispatches: list[dict],
        *,
        forced_check: bool = False,
    ) -> None:
        """Run due-order and normal dispatch evaluation at one clock tick."""
        if not self._contract_window_open(hour):
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "contract_block",
                    "reason_code": "dispatch_window_closed",
                    "note": "dispatch_window_closed",
                }
            )
            return
        if forced_check:
            for _ in range(100):
                forced = pool.forced_set(day, hour)
                if not forced:
                    break
                before = pool.piece_conservation()["pending"]
                candidate = self._expand_forced(day, pool, forced, hour)
                if candidate is not None:
                    self._dispatch(
                        day,
                        hour,
                        pool,
                        candidate["orders"],
                        decision_log,
                        dispatches,
                        forced=True,
                        vehicle_option=candidate["option"],
                    )
                else:
                    self._dispatch(day, hour, pool, forced, decision_log, dispatches, forced=True)
                after = pool.piece_conservation()["pending"]
                if after >= before:
                    # An infeasible due ticket must neither lend its exception
                    # to ordinary cargo nor mask an otherwise normal full load.
                    # This view only selects candidates; commit uses the real pool.
                    due_ids = {o["order_id"] for o in forced}
                    ordinary = CargoPool()
                    ordinary.orders = {
                        o["order_id"]: o
                        for o in pool.pending(day, hour)
                        if o["order_id"] not in due_ids
                    }
                    normal = self._largest_triggerable(ordinary, day, hour=hour)
                    if normal is not None and self._passes_gate(normal)[0]:
                        self._dispatch(
                            day,
                            hour,
                            pool,
                            normal["orders"],
                            decision_log,
                            dispatches,
                            forced=False,
                            vehicle_option=normal["option"],
                        )
                    if pool.piece_conservation()["pending"] >= before:
                        break
            return

        if not self._options:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "reason_code": "no_available_vehicle",
                    "note": "无可用车辆（车辆池为空）",
                }
            )
            return
        rejections: list[dict] = []
        candidate = self._largest_triggerable(pool, day, hour=hour, diagnostics=rejections)
        if self.shadow_policy is not None:
            # Do not run a second full BlockSpace search on every event. The
            # primary S1 call already produced the authoritative candidate;
            # duplicate enumeration caused severe latency in block_space mode.
            shadow_candidates = [candidate] if candidate is not None else []
            checked_candidates = []
            for shadow_candidate in shadow_candidates:
                checked = dict(shadow_candidate)
                gate_passed, gate_reason = self._passes_gate(checked)
                checked["dispatch_gate_passed"] = gate_passed
                checked["dispatch_gate_reason"] = gate_reason
                checked_candidates.append(checked)
            shadow_state = self._policy_state(day, hour, pool, candidate)
            shadow_state["pending"] = deepcopy(shadow_state.get("pending") or [])
            shadow_state["candidates"] = deepcopy(checked_candidates)
            try:
                shadow_action = self.shadow_policy.act(deepcopy(shadow_state))
                if not isinstance(shadow_action, dict):
                    raise TypeError("shadow_policy_result_must_be_dict")
                shadow_error = None
            except Exception as exc:
                shadow_action = {"dispatch": False, "reason_code": "shadow_policy_error"}
                shadow_error = type(exc).__name__
            selected_shadow = shadow_action.get("candidate") or {}
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "shadow_decision",
                    "strategy": "SMART_V1",
                    "action": "dispatch" if shadow_action.get("dispatch") is True else "wait",
                    "reason_code": shadow_action.get("reason_code", "unknown"),
                    "candidate_volume_utilization": shadow_action.get(
                        "candidate_volume_utilization",
                        selected_shadow.get("volume_utilization", 0.0),
                    ),
                    "candidate_vehicle_type": (
                        (selected_shadow.get("option") or {}).get("vehicle_type_id")
                    ),
                    "selected_candidate_id": shadow_action.get(
                        "selected_candidate_id", selected_shadow.get("candidate_id")
                    ),
                    "shadow_error_type": shadow_error,
                    "actual_dispatch_ids": [d.get("dispatch_id") for d in dispatches],
                    "actual_action": "wait",
                }
            )
        if self.policy is not None:
            action = self.policy.act(self._policy_state(day, hour, pool, candidate))
            if not action.get("dispatch") or candidate is None:
                decision_log.append(
                    {
                        "day": day,
                        "hour": hour,
                        "event": "wait",
                        "action": "wait",
                        "note": "策略选择等待",
                    }
                )
                if hasattr(self.policy, "note_dispatch"):
                    self.policy.note_dispatch(None)
                return
        if candidate is None:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "reason_code": "no_triggerable_candidate",
                    "note": "暂无达到门槛的安全候选",
                    "candidate_rejections": rejections,
                }
            )
            return
        ok, reason = self._passes_gate(candidate)
        if ok:
            dispatch_count_before = len(dispatches)
            self._dispatch(
                day,
                hour,
                pool,
                candidate["orders"],
                decision_log,
                dispatches,
                forced=False,
                vehicle_option=candidate["option"],
            )
            if self.shadow_policy is not None:
                for record in reversed(decision_log):
                    if (
                        record.get("event") == "shadow_decision"
                        and record.get("day") == day
                        and record.get("hour") == hour
                    ):
                        record["actual_dispatch_ids"] = [d.get("dispatch_id") for d in dispatches]
                        record["actual_action"] = (
                            "dispatch" if len(dispatches) > dispatch_count_before else "wait"
                        )
                        break
            if self.policy is not None and hasattr(self.policy, "note_dispatch"):
                self.policy.note_dispatch(
                    candidate["benefit"],
                    volume_utilization=candidate["volume_utilization"],
                    weight_utilization=candidate["weight_utilization"],
                )
        else:
            decision_log.append(
                {
                    "day": day,
                    "hour": hour,
                    "event": "wait",
                    "action": "wait",
                    "reason_code": reason,
                    "note": reason,
                    "candidate_rejections": rejections
                    + [
                        {
                            "reason_code": reason,
                            "scope": "DISPATCH_GATE",
                            "vehicle_type_ids": list(candidate["option"].get("vehicle_ids") or []),
                            "deep_check_ran": self.deep_check == "block_space",
                            "deep_status": (candidate.get("deep_check") or {}).get("status"),
                            "blocking_rules": [
                                {"rule_id": r.get("rule_id"), "status": r.get("status")}
                                for r in (candidate.get("deep_check") or {}).get("post_check") or []
                                if r.get("status") in {"fail", "manual_review"}
                            ],
                        }
                    ],
                    "candidate_benefit": _r2(candidate["benefit"]),
                    "candidate_volume_utilization": _r2(candidate["volume_utilization"]),
                    "candidate_planning_volume_utilization": _r2(
                        candidate.get("planning_volume_utilization", 0.0)
                    ),
                }
            )
            if self.policy is not None and hasattr(self.policy, "note_dispatch"):
                self.policy.note_dispatch(None)

    def _handle_event(
        self,
        ev,
        pool: CargoPool,
        decision_log: list[dict],
        dispatches: list[dict],
        *,
        commit_dispatches: bool = True,
    ) -> None:
        if ev.type == "arrival":
            order = self._prepare_order(ev.order)
            pool.add(order)
            decision_log.append(
                {
                    "day": ev.day,
                    "hour": ev.hour,
                    "event": "arrival",
                    "action": "arrival",
                    "order_id": order["order_id"],
                }
            )
            if commit_dispatches and self.strategy == "S1":
                self._maybe_dispatch(ev.day, ev.hour, pool, decision_log, dispatches)
            return
        if ev.type == "vehicle_arrival":
            vehicles = list(ev.vehicles or [])
            self.add_vehicles(vehicles)
            decision_log.append(
                {
                    "day": ev.day,
                    "hour": ev.hour,
                    "event": "vehicle_arrival",
                    "action": "vehicle_arrival",
                    "vehicle_ids": [v["vehicle_type_id"] for v in vehicles],
                    "order_count": 0,
                    "piece_count": 0,
                    "note": f"计划到场 {len(vehicles)} 辆",
                }
            )
            if commit_dispatches and self.strategy == "S1":
                self._maybe_dispatch(ev.day, ev.hour, pool, decision_log, dispatches)
            return
        if ev.type == "scan":
            decision_log.append(
                {
                    "day": ev.day,
                    "hour": ev.hour,
                    "event": "scan",
                    "action": "scan",
                    "note": "定时/手动扫描",
                }
            )
            if commit_dispatches and self.strategy == "S1":
                self._maybe_dispatch(ev.day, ev.hour, pool, decision_log, dispatches)
            return
        if ev.type != "day_end":
            return

        if not commit_dispatches:
            pass
        elif self.strategy == "S0":
            for _ in range(100):
                pending = pool.pending(ev.day, ev.hour)
                if not pending:
                    break
                before = pool.piece_conservation()["pending"]
                self._dispatch(
                    ev.day, ev.hour, pool, pending, decision_log, dispatches, forced=True
                )
                if pool.piece_conservation()["pending"] >= before:
                    break
        else:
            self._maybe_dispatch(ev.day, ev.hour, pool, decision_log, dispatches, forced_check=True)
            # At the business-day boundary, use profitable safe capacity for
            # normal cargo too; otherwise a vehicle can leave while today's
            # pool remains idle merely because the trigger was not rescanned.
            for _ in range(100):
                candidate = self._largest_triggerable(pool, ev.day, hour=ev.hour)
                if candidate is None:
                    break
                ok, _reason = self._passes_gate(candidate)
                if not ok:
                    break
                before = pool.piece_conservation()["pending"]
                self._dispatch(
                    ev.day,
                    ev.hour,
                    pool,
                    candidate["orders"],
                    decision_log,
                    dispatches,
                    forced=False,
                    vehicle_option=candidate["option"],
                )
                if pool.piece_conservation()["pending"] >= before:
                    break
        roll = pool.rollover(ev.day)
        decision_log.append(
            {
                "day": ev.day,
                "event": "day_end",
                "action": "day_end",
                "note": f"结转滞留 {roll['carried_over']} 单",
            }
        )

    def _run_cp_sat_multiday(self, source: OrderSource) -> dict:
        """CP-SAT 精确选货选车（离线多日可延时 M3，deferrable=True）。

        与 S0/S1 的逐日决策不同：把整个视野的订单一次性建模——普通货可在
        max_delay_days 内延发以合并车辆、降低车辆成本；加急当日必发；全部订单
        必发（与顺和实际方案同口径守恒）。求解失败回退 S0 逐日批量。
        """
        from .cp_sat_multiday import solve_multiday

        pool = CargoPool()
        decision_log: list[dict] = []
        dispatches: list[dict] = []
        last_day = 0
        for ev in source.events():
            last_day = max(last_day, ev.day)
            if ev.type == "arrival":
                pool.add(ev.order)
                decision_log.append(
                    {
                        "day": ev.day,
                        "hour": ev.hour,
                        "event": "arrival",
                        "action": "arrival",
                        "order_id": ev.order["order_id"],
                    }
                )

        items = [
            {
                "order_id": o["order_id"],
                "freight_currency": o.get("freight_currency", 0.0),
                "arrival_day": int(o["arrival_day"]),
                "max_delay_days": int(o.get("max_delay_days", 1)),
                "urgent": bool(o.get("urgent")),
                "total_volume_m3": order_volume_m3(o),
                "total_weight_kg": order_weight_kg(o),
            }
            for o in pool.orders.values()
        ]

        res = solve_multiday(
            items,
            self.fleet,
            days=last_day,
            deferrable=True,
            include_backhaul=self.include_backhaul,
            lane=self.lane,
            time_limit_s=self.ortools_time_limit_s,
        )
        ok = res.get("benefit") is not None and res.get("plan")

        if ok:
            for d in range(1, last_day + 1):
                p = res["plan"].get(d)
                if not p or not p.get("order_ids"):
                    continue
                type_ids = p.get("vehicle_type_ids") or []
                if not type_ids:
                    continue
                option = self._vehicle_option_from_type_ids(type_ids)
                if not option["vehicles"]:
                    continue
                orders = [pool.orders[oid] for oid in p["order_ids"] if oid in pool.orders]
                if orders:
                    self._dispatch(
                        d,
                        None,
                        pool,
                        orders,
                        decision_log,
                        dispatches,
                        forced=True,
                        vehicle_option=option,
                    )
        else:
            # 回退：S0 日内批量（逐日发运当天全部，保证守恒与时效不违规）
            for d in range(1, last_day + 1):
                pending = pool.pending(d)
                if pending:
                    self._dispatch(d, None, pool, pending, decision_log, dispatches, forced=True)

        # 末端守恒兜底（CP-SAT 视野内应已全部覆盖；异常时强制清空）
        leftover = pool.pending()
        if leftover:
            self._dispatch(
                last_day + 1, None, pool, leftover, decision_log, dispatches, forced=True
            )

        summary = self._build_summary(pool, dispatches, last_day)
        return {
            "summary": summary,
            "decision_log": decision_log,
            "dispatches": dispatches,
            "orders": list(pool.orders.values()),
        }

    def run(self, source: OrderSource) -> dict:
        if self.strategy == "CP-SAT":
            return self._run_cp_sat_multiday(source)
        pool = CargoPool()
        decision_log: list[dict] = []
        dispatches: list[dict] = []
        last_day = 0
        for ev in source.events():
            last_day = max(last_day, ev.day)
            self._handle_event(ev, pool, decision_log, dispatches)

        # 视野末端清算：剩余订单强制发运（满足 B002/B005，保证守恒与对照公平）
        final_day = last_day + 1
        if self.allocator == "cp_sat":
            r = self._cp_sat_forced(final_day, pool, pool.pending())
            if r is not None:
                self._dispatch(
                    final_day,
                    None,
                    pool,
                    r[0],
                    decision_log,
                    dispatches,
                    forced=True,
                    vehicle_option=r[1],
                )
        else:
            for _ in range(100):
                forced = pool.forced_set(final_day)
                if not forced:
                    break
                self._dispatch(final_day, None, pool, forced, decision_log, dispatches, forced=True)
            leftover = pool.pending()
            if leftover:
                self._dispatch(
                    final_day, None, pool, leftover, decision_log, dispatches, forced=True
                )

        summary = self._build_summary(pool, dispatches, last_day)
        return {
            "summary": summary,
            "decision_log": decision_log,
            "dispatches": dispatches,
            "orders": list(pool.orders.values()),
        }

    def _build_summary(self, pool: CargoPool, dispatches: list[dict], days: int) -> dict:
        orders_list = list(pool.orders.values())
        rules = check_orders(orders_list, max_delay_days=self.max_delay_days)
        urgent_viol = sum(1 for r in rules if r["rule_id"] == "B001" and r["status"] == "fail")
        carried_viol = sum(1 for r in rules if r["rule_id"] == "B002" and r["status"] == "fail")
        ev = evaluate(dispatches, include_backhaul=self.include_backhaul)
        cons = pool.conservation()
        piece_cons = pool.piece_conservation()
        unplaced_total = sum(d.get("deep_check", {}).get("unplaced_3d", 0) for d in dispatches)
        rule_fail_total = sum(d.get("deep_check", {}).get("rule_fail_count", 0) for d in dispatches)
        partial_dispatch_count = sum(1 for d in dispatches if d.get("partial"))
        complete_dispatch_count = sum(
            1 for d in dispatches if d.get("status") == "COMPLETE_FEASIBLE"
        )
        unverified_dispatch_count = sum(
            1
            for d in dispatches
            if d.get("status") in {"CAPACITY_ONLY", "NEEDS_REVIEW"}
            or not d.get("safety_verified", False)
        )
        intra_day = [d for d in dispatches if not d["forced"]]
        return {
            "strategy": self.strategy,
            "days": days,
            "orders_arrived": cons["arrived"],
            "orders_dispatched": cons["dispatched"],
            "orders_remaining": cons["pending"],
            "urgent_violations": urgent_viol,
            "carried_over_violations": carried_viol,
            "dispatch_count": ev["dispatch_count"],
            "intra_day_dispatch_count": len(intra_day),
            "intra_day_order_count": sum(d["order_count"] for d in intra_day),
            "revenue": ev["revenue"],
            "vehicle_cost": ev["vehicle_cost"],
            "backhaul_revenue": ev["backhaul_revenue"],
            "benefit": ev["benefit"],
            "forced_dispatch_count": ev["forced_dispatch_count"],
            "negative_benefit_dispatch_count": ev["negative_benefit_dispatch_count"],
            "forced_negative_benefit_total": ev["forced_negative_benefit_total"],
            "avg_volume_utilization": ev["avg_volume_utilization"],
            "avg_weight_utilization": ev["avg_weight_utilization"],
            "avg_density_gap": ev["avg_density_gap"],
            "unplaced_3d_total": unplaced_total,
            "rule_fail_total": rule_fail_total,
            "pieces_arrived": piece_cons["arrived"],
            "pieces_dispatched": piece_cons["dispatched"],
            "pieces_remaining": piece_cons["pending"],
            "partial_dispatch_count": partial_dispatch_count,
            "complete_dispatch_count": complete_dispatch_count,
            "unverified_dispatch_count": unverified_dispatch_count,
        }
