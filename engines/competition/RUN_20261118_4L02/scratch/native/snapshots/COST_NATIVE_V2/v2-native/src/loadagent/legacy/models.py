# -*- coding: utf-8 -*-
"""
数据模型层 (Data Models)
========================
定义系统核心数据模型：货物、车辆、装载规则、放置位置、风险项、装载方案等。
"""

import copy
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from enum import Enum


class CargoCategory(Enum):
    """货物类别"""
    GENERAL = "普通货物"
    FRAGILE = "易碎品"
    HEAVY = "重型货物"
    LIQUID = "液体"
    HAZARDOUS = "危险品"


class CargoShape(Enum):
    """非标准货物形状类型"""
    RECTANGULAR = "标准长方体"
    CYLINDER = "圆柱体"
    SPHERE = "球体"
    BAG_SOFT = "软袋"
    IRREGULAR = "不规则形状"
    PALLET = "托盘货物"
    LONG_STRIP = "长条状"
    CONICAL = "锥形"


class LoadingPriority(Enum):
    """装载优先级"""
    HIGH = 3
    MEDIUM = 2
    LOW = 1


class RiskLevel(Enum):
    """风险等级"""
    SAFE = "安全"
    WARNING = "警告"
    DANGER = "危险"


@dataclass
class CargoItem:
    """货物数据模型"""
    id: str
    name: str
    length: float
    width: float
    height: float
    weight: float
    quantity: int = 1
    destination: str = "默认目的地"
    destination_seq: int = 0
    category: str = "普通货物"
    is_stackable: bool = True
    max_stack_weight: float = 9999.0
    is_rotatable: bool = True
    priority: int = 2
    shape: str = "标准长方体"
    remark: str = ""

    @property
    def volume(self) -> float:
        return self.length * self.width * self.height

    def __hash__(self):
        return hash(self.id)


@dataclass
class Vehicle:
    """车辆数据模型"""
    id: str
    plate: str = ""
    vehicle_type: str = "厢式货车"
    length: float = 960.0
    width: float = 240.0
    height: float = 260.0
    max_weight: float = 18000.0
    max_volume: float = 0.0
    axle_weight_limit: float = 10000.0
    floor_height: float = 120.0

    def __post_init__(self):
        if self.max_volume == 0:
            self.max_volume = self.length * self.width * self.height


class VehicleLibrary:
    """社会车辆库 - 预置常见物流车型，支持快速选车和自定义车辆"""

    PRESET_VEHICLES = {
        "微面": Vehicle(
            id="VL_MINI", plate="", vehicle_type="微型面包车",
            length=220, width=140, height=130, max_weight=800,
            floor_height=60,
        ),
        "4.2米货车": Vehicle(
            id="VL_4M2", plate="", vehicle_type="4.2米厢式货车",
            length=420, width=200, height=200, max_weight=2000,
            floor_height=90,
        ),
        "6.8米货车": Vehicle(
            id="VL_6M8", plate="", vehicle_type="6.8米厢式货车",
            length=680, width=240, height=240, max_weight=8000,
            floor_height=110,
        ),
        "7.6米货车": Vehicle(
            id="VL_7M6", plate="", vehicle_type="7.6米厢式货车",
            length=760, width=240, height=250, max_weight=12000,
            floor_height=115,
        ),
        "9.6米货车": Vehicle(
            id="VL_9M6", plate="", vehicle_type="9.6米厢式货车",
            length=960, width=240, height=260, max_weight=18000,
            floor_height=120,
        ),
        "13米半挂": Vehicle(
            id="VL_13M", plate="", vehicle_type="13米半挂车",
            length=1300, width=245, height=270, max_weight=32000,
            floor_height=130,
        ),
        "17.5米半挂": Vehicle(
            id="VL_17M5", plate="", vehicle_type="17.5米半挂车",
            length=1750, width=250, height=280, max_weight=35000,
            floor_height=135,
        ),
        "9.6米高栏": Vehicle(
            id="VL_9M6_OPEN", plate="", vehicle_type="9.6米高栏车",
            length=960, width=240, height=280, max_weight=18000,
            floor_height=120,
        ),
    }

    @classmethod
    def get_all(cls) -> List[Dict]:
        """获取所有预置车型"""
        return [
            {
                "key": k,
                "id": v.id,
                "vehicle_type": v.vehicle_type,
                "length": v.length,
                "width": v.width,
                "height": v.height,
                "max_weight": v.max_weight,
                "max_volume_m3": round(v.max_volume / 1e6, 2),
                "floor_height": v.floor_height,
            }
            for k, v in cls.PRESET_VEHICLES.items()
        ]

    @classmethod
    def get_vehicle(cls, key: str) -> Optional[Vehicle]:
        """获取指定车型"""
        return copy.deepcopy(cls.PRESET_VEHICLES.get(key))

    @classmethod
    def match_vehicle(cls, required_volume: float, required_weight: float) -> List[Dict]:
        """根据货物总体积和总重量推荐合适车型"""
        recommendations = []
        for name, v in cls.PRESET_VEHICLES.items():
            if v.max_volume >= required_volume and v.max_weight >= required_weight:
                vol_match = min(required_volume / v.max_volume * 100, 100) if v.max_volume > 0 else 0
                weight_match = min(required_weight / v.max_weight * 100, 100) if v.max_weight > 0 else 0
                recommendations.append({
                    "key": name,
                    "vehicle_type": v.vehicle_type,
                    "volume_loading_rate": round(vol_match, 1),
                    "weight_loading_rate": round(weight_match, 1),
                    "score": round((vol_match + weight_match) / 2, 1),
                })
        recommendations.sort(key=lambda r: r["score"], reverse=True)
        return recommendations


@dataclass
class LoadingRule:
    """装载规则模型"""
    id: str
    name: str
    rule_type: str
    description: str = ""
    enabled: bool = True
    priority: int = 1
    params: Dict[str, Any] = field(default_factory=dict)

    def execute(self, context: Dict) -> tuple:
        """执行规则, 返回 (是否通过, 提示信息)"""
        return True, ""


@dataclass
class Placement:
    """单件货物的放置位置"""
    cargo_id: str
    cargo_name: str
    x: float
    y: float
    z: float
    length: float
    width: float
    height: float
    weight: float
    destination: str
    category: str
    sequence_order: int = 0


@dataclass
class RiskItem:
    """风险项"""
    level: str
    code: str
    message: str
    suggestion: str
    related_items: List[str] = field(default_factory=list)


@dataclass
class LoadingPlan:
    """装载方案"""
    plan_id: str
    vehicle: Vehicle
    placed_items: List[Placement] = field(default_factory=list)
    unplaced_items: List[CargoItem] = field(default_factory=list)
    risks: List[RiskItem] = field(default_factory=list)
    total_weight: float = 0.0
    total_volume: float = 0.0
    volume_utilization: float = 0.0
    weight_utilization: float = 0.0
    load_sequence: List[Placement] = field(default_factory=list)
    create_time: str = ""

    def __post_init__(self):
        if not self.create_time:
            self.create_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
