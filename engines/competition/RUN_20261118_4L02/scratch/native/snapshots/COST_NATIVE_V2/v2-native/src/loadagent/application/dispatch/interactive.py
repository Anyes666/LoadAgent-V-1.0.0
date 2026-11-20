"""交互式动态配载模拟会话（viewer「交互模拟」模式核心，不依赖 streamlit）。

模拟口径：
- 用户逐批上传订单 CSV（每批 = 当前模拟时刻到达）、手动加车辆（车辆计划到场）；
- 决策语义与 runner 完全一致（同一 _handle_event 入口）：
  S1 满车触发（B003/B004 门槛）/ 到期强制（加急当日必发、滞留次日必发）/ 日末结转；
- 车辆池模式：默认 0 辆可用，加车后才能发车；发车即消耗（离场，回程车辆可再次加入）。

参数链：运费 = freight_pricing 计价（或每单 freight_currency 直给）；
车辆成本 = 车型×线路报价（quote）或论文 4 项成本模型（model）；回程 = g×R；
容重比参与优先级排序与池统计。
"""

from __future__ import annotations

from pathlib import Path
from copy import deepcopy
import math

from src.loadagent.domain.benefit.freight_pricing import price_order
from src.loadagent.domain.business_contract import effective_dispatch_cutoff_hour
from src.loadagent.domain.density_classification import classify_order_density
from src.loadagent.domain.operational_contracts import MoneyAmount, canonical_sha256
from src.loadagent.domain.safe_candidates import ECONOMIC_FIELDS, select_safe_top3
from src.loadagent.application.realtime.warehouse_load_adapter import (
    build_dispatch_load_event_chain,
)
from src.loadagent.application.realtime.dispatch_quality_metrics import (
    build_dispatch_quality_metrics,
)

from .cargo_pool import CargoPool, order_density_ratio, order_volume_m3, order_weight_kg
from .contracts import (
    DEFAULT_DAY_END_HOUR,
    DISPATCH_UTILIZATION,
    MIN_UTILIZATION_H,
    WHOLE_ORDER_POLICY,
)
from .dispatch_engine import DispatchEngine
from .order_source import OrderEvent, VehicleEvent


def _density_class(order: dict) -> str:
    return classify_order_density(order).label


def _priority_class(order: dict, day: int) -> str:
    if order.get("must_ship_same_day") or order.get("urgent") or order.get("fresh"):
        return "刚性必发（加急/生鲜）"
    if int(order.get("deadline_day") or day) <= day:
        return "滞留到期必发"
    return "可延时普通货"


class InteractiveSession:
    """逐步推进的动态配载模拟：加单 → 加车 / 推进时间 / 日末结算 → 快照渲染。"""

    def __init__(
        self,
        lane: dict,
        *,
        strategy: str = "S1",
        include_backhaul: bool = False,
        cost_mode: str = "quote",
        min_utilization_h: float = MIN_UTILIZATION_H,
        dispatch_utilization: float = DISPATCH_UTILIZATION,
        allocator: str = "greedy",
        deep_check: str = "capacity_only",
        time_budget_seconds: float = 30.0,
        work_dir: Path | None = None,
        day_start_hour: float = 7.0,
        day_end_hour: float = DEFAULT_DAY_END_HOUR,
        business_contract: dict | None = None,
        policy=None,
        shadow_policy=None,
        auto_commit: bool = True,
        layout_refinement_enabled: bool = False,
        order_transport_policy: str = WHOLE_ORDER_POLICY,
    ) -> None:
        if strategy not in ("S0", "S1"):
            raise ValueError("交互式模拟仅支持 S0/S1（CP-SAT 为离线整段求解，不支持逐步交互）")
        self.lane = lane
        self.engine = DispatchEngine(
            fleet=lane["vehicle_types"],
            lane=lane,
            rate_table=lane["rate_table"],
            strategy=strategy,
            include_backhaul=include_backhaul,
            cost_mode=cost_mode,
            min_utilization_h=min_utilization_h,
            dispatch_utilization=dispatch_utilization,
            allocator=allocator,
            deep_check=deep_check,
            work_dir=work_dir,
            time_budget_seconds=time_budget_seconds,
            business_contract=business_contract,
            policy=policy,
            shadow_policy=shadow_policy,
            layout_refinement_enabled=layout_refinement_enabled,
            order_transport_policy=order_transport_policy,
        )
        self.engine.add_vehicles([])  # 进入车辆池模式：0 辆可用，等待加车
        self.pool = CargoPool()
        self.decision_log: list[dict] = []
        self.dispatches: list[dict] = []
        self.day = 1
        self.hour = float(day_start_hour)
        self.day_start_hour = float(day_start_hour)
        self.day_end_hour = (
            effective_dispatch_cutoff_hour(self.engine.business_contract)
            if self.engine.business_contract is not None
            else float(day_end_hour)
        )
        self._batch_seq = 0
        self.auto_commit = bool(auto_commit)
        self._candidate_projection_cache: dict[str, dict] = {}

    # ── 时钟与事件 ─────────────────────────────────────────────

    def advance(self, hours: float) -> None:
        """Advance through working-clock events and emit day_end at cutoff."""
        remaining = max(0.0, float(hours))
        if remaining <= 1e-9:
            self._emit(OrderEvent("scan", self.day, self.hour))
            return
        while remaining > 1e-9:
            if self.hour >= self.day_end_hour - 1e-9:
                self._emit(OrderEvent("day_end", self.day, self.day_end_hour))
                self.day += 1
                self.hour = self.day_start_hour
                continue
            step = min(remaining, self.day_end_hour - self.hour)
            self.hour += step
            remaining -= step
            self._emit(OrderEvent("scan", self.day, self.hour))
            if self.hour >= self.day_end_hour - 1e-9:
                self._emit(OrderEvent("day_end", self.day, self.hour))
                self.day += 1
                self.hour = self.day_start_hour

    def advance_to(self, day: int, hour: float) -> dict:
        """Advance through business-time events and report the observable result."""
        target_day = max(1, int(day))
        target_hour = min(23.99, max(0.0, float(hour)))
        before = {"day": self.day, "hour": round(self.hour, 2)}
        dispatch_count_before = len(self.dispatches)
        if (target_day, target_hour) < (self.day, self.hour):
            self.decision_log.append(
                {
                    "day": self.day,
                    "hour": round(self.hour, 2),
                    "event": "time_change",
                    "action": "time_jump_rejected",
                    "reason_code": "backward_time_not_allowed",
                    "note": "backward_time_not_allowed",
                    "target_day": target_day,
                    "target_hour": round(target_hour, 2),
                }
            )
            return {
                "status": "REJECTED_BACKWARD",
                "before": before,
                "target": {"day": target_day, "hour": round(target_hour, 2)},
                "after": before,
                "dispatches_created": 0,
            }
        if (target_day, target_hour) == (self.day, self.hour):
            self._emit(OrderEvent("scan", self.day, self.hour))
            return {
                "status": "RESCANNED",
                "before": before,
                "target": {"day": target_day, "hour": round(target_hour, 2)},
                "after": {"day": self.day, "hour": round(self.hour, 2)},
                "dispatches_created": len(self.dispatches) - dispatch_count_before,
            }
        while self.day < target_day:
            if self.hour < self.day_end_hour - 1e-9:
                self.advance(self.day_end_hour - self.hour)
            else:
                self._emit(OrderEvent("day_end", self.day, self.day_end_hour))
                self.day += 1
                self.hour = self.day_start_hour
        if target_hour >= self.day_end_hour - 1e-9:
            if self.hour < self.day_end_hour - 1e-9:
                self.advance(self.day_end_hour - self.hour)
        elif target_hour > self.hour:
            self.advance(target_hour - self.hour)
        return {
            "status": "APPLIED",
            "before": before,
            "target": {"day": target_day, "hour": round(target_hour, 2)},
            "after": {"day": self.day, "hour": round(self.hour, 2)},
            "dispatches_created": len(self.dispatches) - dispatch_count_before,
        }

    def end_day(self) -> None:
        """日末结算：强制集发运（加急/滞留到期）+ 滞留结转，时钟进入次日。"""
        self._emit(OrderEvent("day_end", self.day))
        self.day += 1
        self.hour = self.day_start_hour

    def release_unused_vehicles(self) -> dict[str, int]:
        """日末清场：在场未使用车辆离场（另作他用），返回离场车型→辆数。

        成本口径说明：车辆成本按实际发车计（报价轨道），离场车不计成本；
        真实运营中计划车辆闲置有隐性成本（司机/机会成本），报告统计"计划未用"辆数供分析。
        """
        released: dict[str, int] = {}
        if self.engine.vehicle_availability:
            for tid, n in self.engine.vehicle_availability.items():
                if n > 0:
                    released[tid] = n
                self.engine.vehicle_availability[tid] = 0
            self.engine._refresh_options()
        return released

    def manual_dispatch(self) -> bool:
        """Commit the best current candidate while preserving hard gates."""
        if not self.engine._options:
            self.decision_log.append(
                {
                    "day": self.day,
                    "hour": round(self.hour, 2),
                    "event": "wait",
                    "action": "manual_reject",
                    "reason_code": "no_available_vehicle",
                    "note": "no_available_vehicle",
                }
            )
            return False
        candidate = self.engine._largest_triggerable(
            self.pool,
            self.day,
            hour=self.hour,
            require_trigger=False,
        )
        if candidate is None:
            self.decision_log.append(
                {
                    "day": self.day,
                    "hour": round(self.hour, 2),
                    "event": "wait",
                    "action": "manual_reject",
                    "reason_code": "no_triggerable_candidate",
                    "note": "no_triggerable_candidate",
                }
            )
            return False
        ok, reason = self.engine._passes_gate(candidate)
        if not ok:
            self.decision_log.append(
                {
                    "day": self.day,
                    "hour": round(self.hour, 2),
                    "event": "wait",
                    "action": "manual_reject",
                    "reason_code": reason,
                    "note": reason,
                    "candidate_benefit": round(candidate.get("benefit", 0.0), 2),
                }
            )
            return False
        before = len(self.dispatches)
        self.engine._dispatch(
            self.day,
            round(self.hour, 2),
            self.pool,
            candidate["orders"],
            self.decision_log,
            self.dispatches,
            forced=False,
            vehicle_option=candidate["option"],
        )
        return len(self.dispatches) > before

    def _emit(self, ev) -> None:
        self.engine._handle_event(
            ev,
            self.pool,
            self.decision_log,
            self.dispatches,
            commit_dispatches=self.auto_commit,
        )

    # ── 输入动作 ───────────────────────────────────────────────
    def add_order_batch(self, orders: list[dict], *, use_csv_time: bool = False) -> dict:
        """一批订单入场。默认按当前模拟时刻到达（覆盖 CSV 内时间）；重复订单号自动加后缀。"""
        added = 0
        for raw in orders:
            o = dict(raw)
            oid = str(o.get("order_id") or "")
            if oid in self.pool.orders:
                self._batch_seq += 1
                oid = f"{oid}-B{self._batch_seq:02d}"
                o["order_id"] = oid
            if use_csv_time:
                o["arrival_day"] = max(1, int(o.get("arrival_day") or self.day))
                o["arrival_hour"] = float(o.get("arrival_hour") or self.hour)
            else:
                o["arrival_day"] = self.day
                o["arrival_hour"] = self.hour
            if use_csv_time:
                self._emit(OrderEvent("arrival", o["arrival_day"], o["arrival_hour"], o))
            else:
                prepared = self.engine._prepare_order(o)
                self.pool.add(prepared)
                self.decision_log.append(
                    {
                        "day": o["arrival_day"],
                        "hour": o["arrival_hour"],
                        "event": "arrival",
                        "action": "arrival",
                        "order_id": prepared["order_id"],
                    }
                )
            added += 1
        if added and not use_csv_time and self.auto_commit and self.engine.strategy == "S1":
            self.engine._maybe_dispatch(
                self.day,
                round(self.hour, 2),
                self.pool,
                self.decision_log,
                self.dispatches,
            )
        return {"added": added}

    def add_random_batch(self, count: int, *, seed: int | None = None) -> dict:
        """生成一批演示订单入场（与 shunhe demo 同源品类/尺寸，种子可复现）。

        demo 订单号按天编号（O01-xxx），跨批次会撞号 → 统一加批次前缀保证唯一。
        """
        try:
            # 可选实验组件：仅演示用；缺省环境不可用时如实报错，不影响产品路径
            from experiments.shunhe_compare_v1.demo_data import make_demo_orders
        except ImportError as exc:
            raise RuntimeError("演示订单生成器不可用（实验组件 experiments 未安装）") from exc

        n = max(1, int(count))
        self._batch_seq += 1
        real_seed = seed if seed is not None else 20260816 + self._batch_seq * 7 + n
        batch = make_demo_orders(seed=real_seed, days=1, orders_per_day=n)[:n]
        for o in batch:
            o["order_id"] = f"R{self._batch_seq:02d}-{o['order_id']}"
        return self.add_order_batch(batch)

    def add_vehicles(self, vehicle_type_id: str, count: int = 1) -> dict:
        """车辆计划到场：加入可用池并触发一次匹配扫描。"""
        by_id = {v["vehicle_type_id"]: v for v in self.lane["vehicle_types"]}
        if vehicle_type_id not in by_id:
            raise ValueError(f"未知车型 {vehicle_type_id}，可用：{list(by_id)}")
        vehicles = [by_id[vehicle_type_id]] * max(1, int(count))
        self._emit(VehicleEvent("vehicle_arrival", self.day, self.hour, vehicles))
        return dict(self.engine.vehicle_availability or {})

    # ── 状态快照 ───────────────────────────────────────────────
    def _violation_counts(self) -> tuple[int, int]:
        """按天感知的违约计数（交互模式专用口径）。

        check_orders 的 B002 是"结转未发即 fail"的终局口径；交互模式在日末刚结转、
        次日尚未到时不该闪现违约——这里改为：到期日已过仍未发，或发运晚于时限才计。
        """
        urgent_viol = carried_viol = 0
        for o in self.pool.orders.values():
            disp = o.get("dispatched_day")
            if o.get("must_ship_same_day") or o.get("urgent") or o.get("fresh"):
                if disp is None:
                    if self.day > int(o.get("arrival_day") or self.day):
                        urgent_viol += 1
                elif int(disp) != int(o.get("arrival_day") or disp):
                    urgent_viol += 1
            else:
                deadline = int(o.get("deadline_day") or o.get("arrival_day") or self.day)
                limit = int(o.get("max_delay_days") or 1)
                if disp is None:
                    if self.day > deadline:
                        carried_viol += 1
                elif int(disp) - int(o.get("arrival_day") or disp) > limit:
                    carried_viol += 1
        return urgent_viol, carried_viol

    @property
    def orders_by_id(self) -> dict[str, dict]:
        return {o["order_id"]: o for o in self.pool.orders.values()}

    def pool_stats(self) -> dict:
        """待配池双维度统计：业务优先级 × 版本化公路容重分类。"""
        pending = self.pool.pending(self.day, self.hour)
        volume = sum(order_volume_m3(o) for o in pending)
        weight_t = sum(order_weight_kg(o) for o in pending) / 1000.0
        by_density = {"重货": 0, "抛货": 0, "DENSITY_UNKNOWN": 0}
        by_priority = {"刚性必发（加急/生鲜）": 0, "滞留到期必发": 0, "可延时普通货": 0}
        revenue = 0.0
        for o in pending:
            by_density[_density_class(o)] += 1
            by_priority[_priority_class(o, self.day)] += 1
            revenue += price_order(o, self.lane["rate_table"])["p"]
        return {
            "pending_orders": len(pending),
            "pending_pieces": sum(int(o.get("quantity") or 0) for o in pending),
            "pending_volume_m3": round(volume, 2),
            "pending_weight_t": round(weight_t, 3),
            "pending_density_ratio": round(volume / weight_t, 2) if weight_t > 0 else 0.0,
            "pending_revenue_yuan": round(revenue, 2),
            "urgent_pending": sum(1 for o in pending if o.get("urgent") or o.get("fresh")),
            "forced_due": len(self.pool.forced_set(self.day, self.hour)),
            "by_density": by_density,
            "by_priority": by_priority,
        }

    def project_candidate_selection(self, *, limit: int = 3) -> dict:
        """Return a verified read-only candidate selection for shadow advice.

        This deliberately does not consume vehicles/cargo or commit a dispatch.
        Callers should cache the result per source-state hash because deep checks
        may invoke BlockSpace.
        """
        cache_key = canonical_sha256(
            {
                "day": self.day,
                "hour": round(self.hour, 6),
                "orders": list(self.pool.orders.values()),
                "vehicles": dict(self.engine.vehicle_availability or {}),
                "limit": int(limit),
                "deep_check": self.engine.deep_check,
            }
        )
        cached = self._candidate_projection_cache.get(cache_key)
        if cached is not None:
            from copy import deepcopy

            return deepcopy(cached)
        candidates = self.engine.propose_candidates(
            self.pool, self.day, hour=self.hour, require_trigger=False, limit=limit
        )
        projected = []
        for candidate in candidates:
            economics = {}
            for field in ECONOMIC_FIELDS:
                if field == "revenue":
                    value = candidate.get("revenue")
                elif field == "vehicle_cost":
                    value = candidate.get("cost")
                elif field == "temporary_vehicle_cost":
                    value = candidate.get("temporary_vehicle_cost", 0.0)
                else:
                    value = candidate.get(field)
                economics[field] = (
                    MoneyAmount.known(float(value))
                    if isinstance(value, (int, float)) and not isinstance(value, bool)
                    else MoneyAmount.not_applicable()
                )
            candidate_id = str(
                candidate.get("candidate_id")
                or canonical_sha256(
                    {
                        "order_ids": sorted(
                            str(row.get("order_id") or "") for row in candidate.get("orders") or []
                        ),
                        "vehicle_ids": sorted(
                            str(value)
                            for value in (candidate.get("option") or {}).get("vehicle_ids") or []
                        ),
                        "loaded_quantities": candidate.get("loaded_quantities") or {},
                    }
                )[:24]
            )
            projected.append(
                {
                    "candidate_id": candidate_id,
                    "plan_signature": candidate.get("plan_signature") or candidate_id,
                    "post_check": candidate.get("post_check") or [],
                    "rule_results": candidate.get("rule_results") or [],
                    "economics": economics,
                    "metrics": {
                        "movement_count": candidate.get("movement_count", 0),
                        "deadline_risk_score": candidate.get("deadline_risk_score", 0),
                        "volume_utilization": candidate.get("volume_utilization", 0),
                    },
                    "result": candidate.get("result") or [],
                }
            )
        selection = select_safe_top3(projected)
        self._candidate_projection_cache[cache_key] = selection
        # Keep the cache bounded; source-state keys make stale entries harmless.
        if len(self._candidate_projection_cache) > 32:
            self._candidate_projection_cache.pop(next(iter(self._candidate_projection_cache)))
        from copy import deepcopy

        return deepcopy(selection)

    def project_dispatch_load_events(
        self, dispatch_id: str, *, scenario_id: str, simulated_at, recorded_at=None
    ):
        """Create a verified warehouse lifecycle projection for one dispatch.

        This is opt-in and read-only; it never changes dispatches or vehicle state.
        """
        dispatch = next(
            (row for row in self.dispatches if row.get("dispatch_id") == dispatch_id), None
        )
        if dispatch is None:
            raise ValueError("dispatch_id_not_found")
        if recorded_at is None:
            recorded_at = simulated_at
        return build_dispatch_load_event_chain(
            result=dispatch.get("deep_check") or {},
            scenario_id=scenario_id,
            simulated_at=simulated_at,
            recorded_at=recorded_at,
        )

    def project_vehicle_load_states(self) -> list[dict]:
        """Project immutable load facts from committed dispatch records.

        This is a compatibility projection until warehouse load events are wired;
        it never invents placements or claims an in-progress forklift action.
        """
        states = []
        for dispatch in self.dispatches:
            for vehicle_id in dispatch.get("vehicle_ids") or []:
                states.append(
                    {
                        "vehicle_id": str(vehicle_id),
                        "status": "DEPARTED",
                        "source": "DISPATCH_RECORD_DERIVED",
                        "dispatch_id": dispatch.get("dispatch_id"),
                        "cargo": [
                            {"order_id": str(order_id), "locked": True}
                            for order_id in dispatch.get("order_ids") or []
                        ],
                    }
                )
        return states

    def snapshot(self) -> dict:
        summary = self.engine._build_summary(self.pool, self.dispatches, self.day)
        # 交互口径：覆盖终局式违约计数（日末刚结转、次日未到不计违约）
        summary["urgent_violations"], summary["carried_over_violations"] = self._violation_counts()
        return {
            "clock": {"day": self.day, "hour": round(self.hour, 2)},
            "summary": summary,
            "order_transport_policy": self.engine.order_transport_policy,
            "pool": self.pool_stats(),
            "vehicles": dict(self.engine.vehicle_availability or {}),
            "vehicles_dispatched": sum(len(d.get("vehicle_ids") or []) for d in self.dispatches),
            "decision_log": self.decision_log,
            "dispatches": self.dispatches,
            "vehicle_load_states": self.project_vehicle_load_states(),
            "dispatch_quality_metrics": [
                build_dispatch_quality_metrics(row) for row in self.dispatches
            ],
            "orders": list(self.pool.orders.values()),
            "matching_status": self.matching_status(),
            "business_contract": (
                dict(self.engine.business_contract_audit)
                if self.engine.business_contract_audit is not None
                else {
                    "status": "NOT_CONFIGURED",
                    "commercial_use_allowed": False,
                }
            ),
        }

    def _blocking_diagnostics(self, last: dict) -> dict:
        """Necessary input checks, separate from recorded solver/filter rejections.

        Sorted axes allow ALL rotations, deliberately ignoring tighter orientation
        constraints. Failure is conclusive; passing is never a safety approval.
        Missing or invalid dimensions/weights never become proven incompatibility.
        """
        pending = self.pool.pending(self.day, self.hour)
        available = [
            v
            for v in self.engine.fleet
            if (self.engine.vehicle_availability or {}).get(v["vehicle_type_id"], 0) > 0
        ]

        def positive(value):
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            return (
                number
                if not isinstance(value, bool) and math.isfinite(number) and number > 0
                else None
            )

        vehicles = [
            {
                "vehicle_type_id": v["vehicle_type_id"],
                "inner_dimensions_cm": [
                    positive(v.get(k))
                    for k in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
                ],
                "max_weight_kg": positive(v.get("max_weight_kg")),
            }
            for v in available
        ]
        constraints, blocked_orders = [], set()
        whole_blocked, manual_orders = [], []
        for order in pending:
            dims = [
                positive(order.get(k)) for k in ("unit_length_m", "unit_width_m", "unit_height_m")
            ]
            dims_cm = [x * 100 if x is not None else None for x in dims]
            weight = positive(order.get("unit_weight_kg"))
            if self.engine.order_transport_policy == WHOLE_ORDER_POLICY:
                total_volume = order_volume_m3(order)
                total_weight = order_weight_kg(order)

                def necessary_capacity(v):
                    capacity = (
                        float(v.get("inner_length_cm") or 0)
                        * float(v.get("inner_width_cm") or 0)
                        * float(v.get("inner_height_cm") or 0)
                        / 1_000_000
                    )
                    return (
                        total_volume <= capacity + 1e-9
                        and total_weight <= float(v.get("max_weight_kg") or 0) + 1e-9
                    )

                configured = [v for v in self.engine.fleet if necessary_capacity(v)]
                current = [v for v in available if necessary_capacity(v)]
                known = lambda fleet: all(
                    all(
                        positive(v.get(k)) is not None
                        for k in (
                            "inner_length_cm",
                            "inner_width_cm",
                            "inner_height_cm",
                            "max_weight_kg",
                        )
                    )
                    for v in fleet
                )
                if not configured and self.engine.fleet and known(self.engine.fleet):
                    manual_orders.append(order["order_id"])
                elif configured and not current and known(available):
                    whole_blocked.append(order["order_id"])
            codes = []
            if vehicles:
                if any(x is None for x in dims_cm):
                    codes.append("ITEM_DIMENSIONS_UNKNOWN")
                elif any(any(x is None for x in v["inner_dimensions_cm"]) for v in vehicles):
                    codes.append("VEHICLE_DIMENSIONS_UNKNOWN")
                elif all(
                    any(
                        a > b + 1e-6
                        for a, b in zip(sorted(dims_cm), sorted(v["inner_dimensions_cm"]))
                    )
                    for v in vehicles
                ):
                    codes.append("ITEM_DIMENSIONS_EXCEED_AVAILABLE_VEHICLES")
                    blocked_orders.add(order["order_id"])
                if weight is None or any(v["max_weight_kg"] is None for v in vehicles):
                    codes.append("ITEM_OR_VEHICLE_WEIGHT_UNKNOWN")
                elif all(weight > v["max_weight_kg"] + 1e-6 for v in vehicles):
                    codes.append("ITEM_WEIGHT_EXCEEDS_AVAILABLE_VEHICLES")
                    blocked_orders.add(order["order_id"])
            for code in codes:
                constraints.append(
                    {
                        "reason_code": code,
                        "order_id": order["order_id"],
                        "scope": "NECESSARY_CONDITION_ONLY",
                        "item_dimensions_cm": dims_cm,
                        "item_weight_kg": weight,
                        "available_vehicle_types": deepcopy(vehicles),
                    }
                )
        return {
            "contract_version": "dispatch-blocking-diagnostics-v1",
            "input_constraints": constraints,
            "whole_order_manual_ids": manual_orders,
            "whole_order_waiting_vehicle_ids": whole_blocked,
            "candidate_rejections": deepcopy(last.get("candidate_rejections") or []),
            "all_pending_orders_incompatible": bool(pending)
            and len(blocked_orders) == len(pending),
            "due_order_ids": [
                o["order_id"]
                for o in pending
                if int(o.get("deadline_day", self.day + 1)) < self.day
                or (
                    int(o.get("deadline_day", self.day + 1)) == self.day
                    and self.hour >= self.day_end_hour
                )
            ],
            "release_allowed": False,
        }

    def matching_status(self) -> dict:
        """Project the latest matching outcome without running another solver pass."""
        pending_pieces = self.pool_stats()["pending_pieces"]
        available_vehicle_count = sum((self.engine.vehicle_availability or {}).values())
        last = next(
            (
                row
                for row in reversed(self.decision_log)
                if row.get("event") in {"dispatch", "wait", "time_change"}
            ),
            {},
        )
        if last.get("event") == "dispatch":
            reason_code = "dispatch_created"
            waiting_reason_code = "DISPATCH_CREATED"
        elif pending_pieces <= 0:
            reason_code = "no_pending_cargo"
            waiting_reason_code = "NO_PENDING_CARGO"
        elif available_vehicle_count <= 0:
            reason_code = "no_available_vehicle"
            waiting_reason_code = "WAITING_FOR_VEHICLE"
        else:
            reason_code = str(last.get("reason_code") or "no_triggerable_candidate")
            # Keep the legacy reason_code stable for existing consumers while
            # exposing a business-level explanation for the live workbench.
            waiting_reason_code = {
                "no_triggerable_candidate": "WAITING_FOR_DISPATCH_THRESHOLD",
                "no_available_vehicle": "WAITING_FOR_VEHICLE",
            }.get(reason_code, "WAITING_FOR_SAFE_PLAN")
        diagnostics = self._blocking_diagnostics(last)
        detail = str(last.get("note") or "")
        descriptions = {
            "no_order_selected_by_capacity_or_contract": "当前容量、整单或业务合同筛选没有选中可装订单；尚不能断言三维无解。",
            "planning_trigger_below_threshold": f"粗配体积/重量利用率未达到触发门槛 {self.engine.dispatch_utilization:.0%}，该候选未进入三维后检。",
            "planning_trigger_and_economic_gate": "粗配利用率和仿真收益均未达到当前候选筛选条件。",
            "evaluated_trigger_below_threshold": "经过校验的候选未达到当前触发条件，不是直接认定缺货。",
            "non_positive_benefit": "按当前仿真运费和车辆成本计算，候选效益不为正，未满足经济门槛；请核对报价和成本，不代表企业真实利润。",
            "no_placed_cargo": "三维校验没有返回可装货物；请核对尺寸、约束和校验记录，不能直接当作货量不足。",
            "deep_check_failed": "三维校验发生错误；请检查计算日志，不能把计算失败当作已证明装不下。",
            "whole_order_same_vehicle_required": "整票必须由同一辆车完整承运；当前方案会部分装载或分到多车，已保留整票待配。",
            "rule_evaluation_incomplete": "安全规则结果缺失、重复或格式异常；证据不完整，普通或到期发运均不能放行。",
            "per_vehicle_utilization_below_gate": "至少一辆启用车辆的容积与载重利用率均未达到门槛，不能用多车平均值代替逐车检查。",
            "per_vehicle_utilization_unverified": "缺少完整逐车利用率，不能凭多车平均值批准普通发运。",
            "hard_safety_rule_failed": "候选未通过硬安全后检；请处理记录中的失败规则，不能直接发车。",
            "manual_safety_review_required": "候选需要安全人工复核或缺少充分安全证据，不能自动放行。",
            "actual_3d_utilization_below_gate": "三维实际装入的体积和重量利用率均低于放行门槛。",
            "planning_utilization_below_gate": "粗配利用率低于放行门槛，尚不代表三维装车结果。",
            "dispatch_window_closed": "当前不在业务合同允许的发车窗口内；请核对合同时间，不能擅自提前或补发。",
        }
        if pending_pieces <= 0 and waiting_reason_code != "DISPATCH_CREATED":
            detail = "当前没有待配货物。"
        elif available_vehicle_count <= 0 and waiting_reason_code != "DISPATCH_CREATED":
            detail = "当前有待配货物，但没有未占用的可用车辆；已分配、在装或已发车车辆不重复使用。"
        else:
            rejection_codes = list(
                dict.fromkeys(r.get("reason_code") for r in diagnostics["candidate_rejections"])
            )
            explanations = [descriptions[c] for c in rejection_codes if c in descriptions]
            if reason_code in descriptions and descriptions[reason_code] not in explanations:
                explanations.append(descriptions[reason_code])
            if explanations:
                detail = " ".join(explanations)
            if any(
                r.get("search_status") == "TIMEOUT_INCOMPLETE"
                for r in diagnostics["candidate_rejections"]
            ):
                detail += " 本次三维搜索超时，剩余货物可行性尚未确定；不能将未找到布局解释为已证明装不下。"
            constraints = diagnostics["input_constraints"]
            for row in constraints[:5]:
                types = "、".join(v["vehicle_type_id"] for v in row["available_vehicle_types"])
                if row["reason_code"] == "ITEM_DIMENSIONS_EXCEED_AVAILABLE_VEHICLES":
                    detail += f" 订单 {row['order_id']} 单件尺寸 {row['item_dimensions_cm']} 厘米，即使允许任意轴向旋转也放不进当前车型（{types}）；请核对尺寸或调入合适车型，单纯等同类货不会解决尺寸问题。"
                elif row["reason_code"] == "ITEM_WEIGHT_EXCEEDS_AVAILABLE_VEHICLES":
                    detail += f" 订单 {row['order_id']} 单件 {row['item_weight_kg']:g} 千克超过当前车型（{types}）的单车额定载重；不能把一件货拆到多车，请核对重量或调入合适车型。"
                else:
                    detail += f" 订单 {row['order_id']} 的货物/车辆尺寸或载重证据不完整；不能据此认定适配或装不下，请补充数据。"
            if len(constraints) > 5:
                detail += f" 另有 {len(constraints) - 5} 条输入诊断，详见冻结证据。"
            if (
                diagnostics["all_pending_orders_incompatible"]
                and waiting_reason_code != "DISPATCH_CREATED"
            ):
                waiting_reason_code = "WAITING_FOR_COMPATIBLE_VEHICLE"
            elif reason_code == "non_positive_benefit":
                waiting_reason_code = "WAITING_FOR_ECONOMIC_GATE"
            elif reason_code == "dispatch_window_closed":
                waiting_reason_code = "WAITING_FOR_DISPATCH_WINDOW"
            elif reason_code in {
                "hard_safety_rule_failed",
                "manual_safety_review_required",
                "no_placed_cargo",
                "deep_check_failed",
                "rule_evaluation_incomplete",
                "per_vehicle_utilization_unverified",
            }:
                waiting_reason_code = "WAITING_FOR_SAFE_PLAN"
            elif "deep_check_failed" in rejection_codes or "no_placed_cargo" in rejection_codes:
                waiting_reason_code = "WAITING_FOR_SAFE_PLAN"
        if diagnostics["due_order_ids"]:
            detail += (
                " 存在到期未发订单，需要人工处理时效风险；到期也不能绕过尺寸、载重或安全检查。"
            )
        if diagnostics["whole_order_manual_ids"]:
            waiting_reason_code = "WHOLE_ORDER_MANUAL_HANDLING"
            detail += (
                " 订单 "
                + "、".join(diagnostics["whole_order_manual_ids"][:5])
                + " 的整票容量超过当前配置车型的必要承运能力，需要人工处理；禁止自动拆单。"
            )
        elif diagnostics["whole_order_waiting_vehicle_ids"]:
            waiting_reason_code = "WHOLE_ORDER_WAITING_FOR_VEHICLE"
            detail += (
                " 订单 "
                + "、".join(diagnostics["whole_order_waiting_vehicle_ids"][:5])
                + " 当前没有能整票承运的可用车辆；等待合适车型，不自动拆单。"
            )
        return {
            "reason_code": reason_code,
            "waiting_reason_code": waiting_reason_code,
            "waiting_reason_detail": detail,
            "blocking_diagnostics": diagnostics,
            "pending_piece_count": pending_pieces,
            "available_vehicle_count": available_vehicle_count,
            "dispatch_count": len(self.dispatches),
            "latest_dispatch_id": (self.dispatches[-1]["dispatch_id"] if self.dispatches else None),
            "last_event": dict(last),
        }
