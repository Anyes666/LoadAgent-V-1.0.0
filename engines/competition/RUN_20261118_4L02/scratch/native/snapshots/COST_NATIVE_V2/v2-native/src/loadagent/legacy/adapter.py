# -*- coding: utf-8 -*-
"""
agent_system → 主项目 src/ 适配层
===================================
将 agent_system 的 dataclass 数据模型与主项目 src/ 的 pandas DataFrame 模型
进行双向转换，使 agent_system/streamlit_app.py 可以透明调用主项目的核心算法。

用法：
    from .adapter import Adapter

    # 将 CargoItem 列表转为 DataFrame，调用主 src 的装箱算法
    adapter = Adapter()
    cargo_df, vehicle_df = adapter.cargo_items_to_df(items), adapter.vehicle_to_df(vehicle)
    result_df, unplaced_df = pack_cargo(cargo_df, vehicle_df.iloc[0])

    # 将结果转回 agent_system 的 Placement 列表
    placements = adapter.result_df_to_placements(result_df, items)

设计原则：
- 零侵入：不修改 agent_system 和主 src/ 的任何现有代码
- 双向转换：dataclass ↔ DataFrame 完全可逆
- 按需加载：只在调用时才 import 主 src 模块，避免循环依赖
"""

import sys
import os
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any
import pandas as pd
import copy

# 确保能导入主项目的 src 模块
# adapter.py 位于 <repo>/src/loadagent/legacy/adapter.py；仓库根是 parents[3]。
_PROJECT_ROOT = Path(__file__).resolve().parents[3]  # 仓库根
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from .models import CargoItem, Vehicle, Placement, RiskItem, LoadingPlan


class Adapter:
    """
    数据适配器：agent_system dataclass ↔ 主项目 src DataFrame
    """

    # ─── CargoItem → DataFrame ────────────────────────────

    @staticmethod
    def cargo_item_to_dict(item: CargoItem, quantity: int = 1) -> Dict:
        """单个 CargoItem 转字典"""
        return {
            "cargo_id": item.id,
            "name": item.name,
            "length_cm": item.length,
            "width_cm": item.width,
            "height_cm": item.height,
            "weight_kg": item.weight,
            "quantity": quantity,
            "destination": item.destination,
            "destination_seq": item.destination_seq,
            "category": item.category,
            "fragile": "yes" if item.category == "易碎品" else "no",
            "can_rotate": "yes" if item.is_rotatable else "no",
            "can_stack": "yes" if item.is_stackable else "no",
            "unload_seq": item.destination_seq,
            "shape": item.shape,
            "priority": item.priority,
            "remark": item.remark,
        }

    @classmethod
    def cargo_items_to_df(cls, items: List[CargoItem],
                           expand_quantity: bool = True) -> pd.DataFrame:
        """
        将 CargoItem 列表转为标准 cargo_df。
        expand_quantity=True 时，quantity > 1 的货物展开为多行。
        """
        if not items:
            return pd.DataFrame(columns=[
                "cargo_id", "name", "length_cm", "width_cm", "height_cm",
                "weight_kg", "quantity", "destination", "destination_seq",
                "category", "fragile", "can_rotate", "can_stack",
                "unload_seq", "shape", "priority", "remark",
            ])

        rows = []
        for item in items:
            qty = item.quantity if expand_quantity else 1
            for i in range(qty):
                row = cls.cargo_item_to_dict(item)
                if expand_quantity and item.quantity > 1:
                    row["cargo_id"] = f"{item.id}_{i + 1}"
                    row["quantity"] = 1
                rows.append(row)

        return pd.DataFrame(rows)

    # ─── Vehicle → DataFrame ──────────────────────────────

    @staticmethod
    def vehicle_to_dict(vehicle: Vehicle) -> Dict:
        """Vehicle 转字典"""
        return {
            "vehicle_id": vehicle.id,
            "vehicle_type": vehicle.vehicle_type,
            "plate": vehicle.plate,
            "inner_length_cm": vehicle.length,
            "inner_width_cm": vehicle.width,
            "inner_height_cm": vehicle.height,
            "max_weight_kg": vehicle.max_weight,
            "axle_weight_limit": vehicle.axle_weight_limit,
            "floor_height": vehicle.floor_height,
            "max_volume_cm3": vehicle.max_volume,
        }

    @classmethod
    def vehicle_to_df(cls, vehicle: Vehicle) -> pd.DataFrame:
        """Vehicle 转单行 DataFrame"""
        return pd.DataFrame([cls.vehicle_to_dict(vehicle)])

    @classmethod
    def vehicles_to_df(cls, vehicles: List[Vehicle]) -> pd.DataFrame:
        """多 Vehicle 转 DataFrame"""
        if not vehicles:
            return pd.DataFrame(columns=[
                "vehicle_id", "vehicle_type", "plate",
                "inner_length_cm", "inner_width_cm", "inner_height_cm",
                "max_weight_kg", "axle_weight_limit", "floor_height", "max_volume_cm3",
            ])
        return pd.DataFrame([cls.vehicle_to_dict(v) for v in vehicles])

    # ─── 装箱结果 → Placement ─────────────────────────────

    @staticmethod
    def result_df_to_placements(result_df: pd.DataFrame,
                                 cargo_items: List[CargoItem]) -> List[Placement]:
        """
        将主 src 装箱算法返回的 result_df 转回 agent_system 的 Placement 列表。
        """
        # 建立 cargo_id → CargoItem 索引
        id_map = {}
        for item in cargo_items:
            base_id = item.id
            id_map[base_id] = item
            # 也匹配展开后的 id（如 C001_1）
            for i in range(item.quantity):
                id_map[f"{base_id}_{i + 1}"] = item

        placements = []
        for _, row in result_df.iterrows():
            cid = row.get("cargo_id", "")
            item = id_map.get(cid)
            if item is None:
                # 尝试去掉 _N 后缀匹配
                base = cid.rsplit("_", 1)[0] if "_" in cid else cid
                item = id_map.get(base)

            name = item.name if item else cid
            dest = item.destination if item else ""
            cat = item.category if item else ""
            weight = item.weight if item else 0

            placements.append(Placement(
                cargo_id=cid,
                cargo_name=name,
                x=row.get("x", 0),
                y=row.get("y", 0),
                z=row.get("z", 0),
                length=row.get("dim_x", 0),
                width=row.get("dim_y", 0),
                height=row.get("dim_z", 0),
                weight=weight,
                destination=dest,
                category=cat,
                sequence_order=int(row.get("load_seq", 0)),
            ))

        return placements

    @staticmethod
    def unplaced_df_to_cargoitems(unplaced_df: pd.DataFrame,
                                   cargo_items: List[CargoItem]) -> List[CargoItem]:
        """将未装货物转回 CargoItem 列表"""
        id_map = {item.id: item for item in cargo_items}
        for item in cargo_items:
            for i in range(item.quantity):
                id_map[f"{item.id}_{i + 1}"] = item

        unplaced = []
        seen = set()
        for _, row in unplaced_df.iterrows():
            cid = row.get("cargo_id", "")
            base = cid.rsplit("_", 1)[0] if "_" in cid else cid
            if base in seen:
                continue
            seen.add(base)
            item = id_map.get(base)
            if item:
                unplaced.append(item)
        return unplaced

    # ─── 规则检查结果转换 ──────────────────────────────────

    @staticmethod
    def rule_results_to_risks(rule_results: List[Dict]) -> List[RiskItem]:
        """将主 src 规则引擎的结果转为 RiskItem 列表"""
        risks = []
        level_map = {
            "fail": "DANGER",
            "warn": "WARNING",
            "info": "SAFE",
            "report_only": "SAFE",
            "manual_review": "WARNING",
        }
        for r in rule_results:
            if r["status"] == "pass":
                continue
            for v in r.get("violations", []):
                risks.append(RiskItem(
                    level=level_map.get(r["status"], "WARNING"),
                    code=r["rule_id"],
                    message=v.get("problem", ""),
                    suggestion=v.get("suggestion", ""),
                    related_items=[v.get("cargo_id", "")],
                ))
        return risks


# ─── 高层封装：一键调用主项目算法 ───────────────────────────

def call_main_packing(items: List[CargoItem], vehicle: Vehicle,
                      strategy: str = "bldf") -> Tuple[List[Placement], List[CargoItem]]:
    """
    一键调用主项目 src/packing.py 的 pack_cargo 算法。

    参数:
        items: agent_system 的货物列表
        vehicle: agent_system 的车辆
        strategy: "bldf" (推荐) 或 "shelf"

    返回:
        (placed_items, unplaced_items)
    """
    from .packing import pack_cargo
    from .sorting import sort_cargo

    adapter = Adapter()
    cargo_df = adapter.cargo_items_to_df(items, expand_quantity=True)
    vehicle_df = adapter.vehicle_to_df(vehicle)

    # 使用主项目的排序
    sorted_df = sort_cargo(cargo_df, "default")

    # 调用装箱
    result_df, unplaced_df = pack_cargo(sorted_df, vehicle_df.iloc[0], strategy=strategy)

    placed = adapter.result_df_to_placements(result_df, items)
    unplaced = adapter.unplaced_df_to_cargoitems(unplaced_df, items)

    return placed, unplaced


def call_main_rule_check(items: List[CargoItem], vehicle: Vehicle,
                         placements: List[Placement]) -> List[RiskItem]:
    """
    一键调用主项目 src/rule_engine.py 的规则检查。

    参数:
        items: agent_system 的货物列表
        vehicle: agent_system 的车辆
        placements: agent_system 的放置列表

    返回:
        RiskItem 列表
    """
    from .rule_engine import run_all_checks

    adapter = Adapter()
    cargo_df = adapter.cargo_items_to_df(items, expand_quantity=False)
    vehicle_df = adapter.vehicle_to_df(vehicle)

    # 将 placements 转为 result_df 格式
    if placements:
        rows = []
        for p in placements:
            rows.append({
                "vehicle_id": vehicle.id,
                "cargo_id": p.cargo_id,
                "x": p.x, "y": p.y, "z": p.z,
                "orientation": 0,
                "load_seq": p.sequence_order,
                "dim_x": p.length, "dim_y": p.width, "dim_z": p.height,
            })
        result_df = pd.DataFrame(rows)
    else:
        result_df = pd.DataFrame(columns=[
            "vehicle_id", "cargo_id", "x", "y", "z",
            "orientation", "load_seq", "dim_x", "dim_y", "dim_z",
        ])

    rule_results = run_all_checks(cargo_df, vehicle_df, result_df)
    return adapter.rule_results_to_risks(rule_results)


def build_loading_plan_from_main(items: List[CargoItem], vehicle: Vehicle,
                                  strategy: str = "bldf") -> LoadingPlan:
    """
    使用主项目算法构建完整的 LoadingPlan（一键整合版）。

    完全替换 agent_system 的 LoadingOptimizer.optimize()，
    使用主项目 src/packing.py 的装箱 + src/rule_engine.py 的规则检查。
    """
    import uuid
    from datetime import datetime

    placed, unplaced = call_main_packing(items, vehicle, strategy)
    risks = call_main_rule_check(items, vehicle, placed)

    total_weight = sum(p.weight for p in placed)
    total_volume = sum(p.length * p.width * p.height for p in placed)
    vol_util = (total_volume / vehicle.max_volume * 100) if vehicle.max_volume > 0 else 0
    wgt_util = (total_weight / vehicle.max_weight * 100) if vehicle.max_weight > 0 else 0

    plan_id = f"PLAN_{uuid.uuid4().hex[:8].upper()}_{datetime.now().strftime('%Y%m%d%H%M%S')}"

    return LoadingPlan(
        plan_id=plan_id,
        vehicle=vehicle,
        placed_items=placed,
        unplaced_items=unplaced,
        risks=risks,
        total_weight=total_weight,
        total_volume=total_volume,
        volume_utilization=round(vol_util, 2),
        weight_utilization=round(wgt_util, 2),
        load_sequence=sorted(placed, key=lambda p: p.sequence_order),
    )


# ─── 自测 ────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("  Adapter 适配层 - 自测")
    print("=" * 60)

    # 构造测试数据
    items = [
        CargoItem(id="T01", name="测试冰箱", length=80, width=65, height=180,
                  weight=75, quantity=2, destination="北京", category="重型货物"),
        CargoItem(id="T02", name="测试电视", length=130, width=15, height=80,
                  weight=18, quantity=1, destination="北京", category="易碎品"),
    ]
    vehicle = Vehicle(id="V_TEST", vehicle_type="9.6米厢式货车",
                      length=960, width=240, height=260, max_weight=18000)

    adapter = Adapter()

    # 测试 1: cargo_items → DataFrame
    df = adapter.cargo_items_to_df(items, expand_quantity=True)
    print(f"\n[1] cargo_items → DataFrame: {len(df)} 行")
    print(df[["cargo_id", "length_cm", "weight_kg"]].to_string())

    # 测试 2: vehicle → DataFrame
    vdf = adapter.vehicle_to_df(vehicle)
    print(f"\n[2] vehicle → DataFrame: {len(vdf)} 行")

    # 测试 3: 调用主项目装箱算法
    print(f"\n[3] 调用主项目 pack_cargo...")
    try:
        placed, unplaced = call_main_packing(items, vehicle, strategy="bldf")
        print(f"    已装: {len(placed)} 件")
        print(f"    未装: {len(unplaced)} 件")
        if placed:
            p0 = placed[0]
            print(f"    第一件: {p0.cargo_name} @ ({p0.x:.0f}, {p0.y:.0f}, {p0.z:.0f})")
    except Exception as e:
        print(f"    错误: {e}")

    # 测试 4: 调用主项目规则检查
    if placed:
        print(f"\n[4] 调用主项目 rule_engine...")
        try:
            risks = call_main_rule_check(items, vehicle, placed)
            print(f"    风险项: {len(risks)}")
            for r in risks:
                print(f"    [{r.level}] {r.message[:60]}...")
        except Exception as e:
            print(f"    错误: {e}")

    # 测试 5: 一键生成 LoadingPlan
    print(f"\n[5] 一键生成 LoadingPlan...")
    try:
        plan = build_loading_plan_from_main(items, vehicle, strategy="bldf")
        print(f"    plan_id: {plan.plan_id}")
        print(f"    已装: {len(plan.placed_items)} / 未装: {len(plan.unplaced_items)}")
        print(f"    容积利用率: {plan.volume_utilization}%")
        print(f"    风险数: {len(plan.risks)}")
    except Exception as e:
        print(f"    错误: {e}")

    print(f"\n{'=' * 60}")
    print("  自测完成")
    print(f"{'=' * 60}")
