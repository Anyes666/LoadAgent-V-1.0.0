"""订单流端口与模拟实现。

OrderSource 是将来接真实订单接口的抽象端口（如 HTTP/Kafka/仓储推送），
本轮用 SimulatedOrderSource 提供种子固定的模拟到达流。

模拟口径：单线路 LY-BJ 点到点；品类/尺寸取自企业货物表样例（ceshiE39.6.xlsx）的
11 个品类；加急≈10%、生鲜归入加急（当日必发）、易碎≈15%。
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator

from src.loadagent.domain.benefit.freight_pricing import DEFAULT_RATE_TABLE, price_order

from .contracts import (
    DEFAULT_DAY_END_HOUR,
    DEFAULT_DAY_START_HOUR,
    DEFAULT_DAYS,
    DEFAULT_FRAGILE_RATIO,
    DEFAULT_FRESH_RATIO,
    DEFAULT_ORDERS_PER_DAY,
    DEFAULT_SEED,
    DEFAULT_URGENT_RATIO,
)


@dataclass
class OrderEvent:
    type: str  # "arrival" | "day_end" | "scan"
    day: int
    hour: float | None = None
    order: dict | None = None


@dataclass
class VehicleEvent:
    """车辆计划到场事件（交互式模拟 / 车辆计划时刻表用）。"""

    type: str  # "vehicle_arrival"
    day: int
    hour: float | None = None
    vehicles: list[dict] | None = None  # 到场车辆（车型 dict 列表，按辆计）


class OrderSource(ABC):
    """订单事件流抽象端口。真实接口实现只需产出相同的事件序列。"""

    @abstractmethod
    def events(self) -> Iterator[OrderEvent]:
        raise NotImplementedError


# 品类目录：单位尺寸(米)、单位重量(kg)、包装 —— 对齐企业货物表样例（模拟参数）
CATALOG = [
    {
        "cargo_name": "化妆品",
        "length": 1.2,
        "width": 1.0,
        "height": 1.67,
        "weight": 228.0,
        "package": "托",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "电饭锅",
        "length": 1.2,
        "width": 1.0,
        "height": 1.47,
        "weight": 120.0,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "热水器",
        "length": 1.2,
        "width": 1.0,
        "height": 1.5,
        "weight": 112.0,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "调料",
        "length": 1.2,
        "width": 1.0,
        "height": 1.5,
        "weight": 360.0,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "毛刷",
        "length": 1.2,
        "width": 1.0,
        "height": 1.47,
        "weight": 489.6,
        "package": "托",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "模具",
        "length": 1.2,
        "width": 1.0,
        "height": 1.5,
        "weight": 107.2,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "海绵",
        "length": 1.2,
        "width": 1.0,
        "height": 1.4,
        "weight": 82.8,
        "package": "托",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "滤材",
        "length": 1.2,
        "width": 1.0,
        "height": 1.5,
        "weight": 107.2,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "罐头",
        "length": 1.2,
        "width": 1.0,
        "height": 1.5,
        "weight": 480.0,
        "package": "箱",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "线",
        "length": 1.2,
        "width": 1.0,
        "height": 1.0,
        "weight": 150.0,
        "package": "袋",
        "category": "普通货物",
        "shape": "长方体",
    },
    {
        "cargo_name": "原料",
        "length": 1.2,
        "width": 1.0,
        "height": 1.0,
        "weight": 200.0,
        "package": "袋",
        "category": "普通货物",
        "shape": "长方体",
    },
]

# These are controlled simulation facts, not defaults for imported cargo.
for _simulated_item in CATALOG:
    _simulated_item.update(
        {
            "hazardous_status": "non_hazardous",
            "packaging_status": "adequate",
            "load_bearing_status": "adequate",
            "support_status": "adequate",
        }
    )


class SimulatedOrderSource(OrderSource):
    def __init__(
        self,
        *,
        seed: int = DEFAULT_SEED,
        days: int = DEFAULT_DAYS,
        orders_per_day: int = DEFAULT_ORDERS_PER_DAY,
        urgent_ratio: float = DEFAULT_URGENT_RATIO,
        fresh_ratio: float = DEFAULT_FRESH_RATIO,
        fragile_ratio: float = DEFAULT_FRAGILE_RATIO,
        day_start_hour: float = DEFAULT_DAY_START_HOUR,
        day_end_hour: float = DEFAULT_DAY_END_HOUR,
        destination: str = "北京",
        rate_table: dict | None = None,
        catalog: list | None = None,
        arrival_profile: list | None = None,
    ) -> None:
        self.seed = seed
        self.days = days
        self.orders_per_day = orders_per_day
        self.urgent_ratio = urgent_ratio
        self.fresh_ratio = fresh_ratio
        self.fragile_ratio = fragile_ratio
        self.day_start_hour = day_start_hour
        self.day_end_hour = day_end_hour
        self.destination = destination
        self.rate_table = rate_table or DEFAULT_RATE_TABLE
        self.catalog = catalog or CATALOG
        # 分时段到货强度：[(起始时, 结束时, 权重), ...]，None 表示营业时间内均匀到货
        self.arrival_profile = arrival_profile

    def events(self) -> Iterator[OrderEvent]:
        rng = random.Random(self.seed)
        for day in range(1, self.days + 1):
            n = max(1, self.orders_per_day + rng.randint(-2, 3))
            arrivals = []
            for i in range(n):
                hour = self._sample_hour(rng)
                arrivals.append((hour, self._make_order(rng, day, i, hour)))
            arrivals.sort(key=lambda t: t[0])
            for hour, order in arrivals:
                yield OrderEvent("arrival", day, hour, order)
            yield OrderEvent("day_end", day)

    def _sample_hour(self, rng: random.Random) -> float:
        """按分时段到货强度采样到达时刻；无 profile 时营业时间内均匀。"""
        profile = self.arrival_profile
        if not profile:
            return self.day_start_hour + rng.random() * (self.day_end_hour - self.day_start_hour)
        total = sum(w for _, _, w in profile)
        r = rng.random() * total
        for start, end, w in profile:
            if r < w:
                return start + rng.random() * (end - start)
            r -= w
        start, end, _ = profile[-1]
        return start + rng.random() * (end - start)

    def _pick_category(self, rng: random.Random) -> dict:
        weights = [c.get("share", 1.0) for c in self.catalog]
        return rng.choices(self.catalog, weights=weights, k=1)[0]

    def _make_order(self, rng: random.Random, day: int, i: int, hour: float) -> dict:
        cat = self._pick_category(rng)
        quantity = rng.randint(int(cat.get("qty_min", 1)), int(cat.get("qty_max", 8)))
        urgent = rng.random() < self.urgent_ratio
        fresh = (not urgent) and (rng.random() < self.fresh_ratio)
        if fresh:
            urgent = True  # 生鲜时效性强，归入加急（当日必发）
        fragile = rng.random() < cat.get("fragile_p", self.fragile_ratio)
        order = {
            "order_id": f"O{day:02d}-{i:03d}",
            "cargo_name": cat["cargo_name"],
            "destination": self.destination,
            "unit_length_m": cat["length"],
            "unit_width_m": cat["width"],
            "unit_height_m": cat["height"],
            "unit_volume_m3": round(cat["length"] * cat["width"] * cat["height"], 4),
            "unit_weight_kg": cat["weight"],
            "quantity": quantity,
            "package": cat["package"],
            "category": cat.get("category", ""),
            "shape": cat.get("shape", ""),
            "hazardous_status": cat.get("hazardous_status", ""),
            "packaging_status": cat.get("packaging_status", ""),
            "load_bearing_status": cat.get("load_bearing_status", ""),
            "support_status": cat.get("support_status", ""),
            "urgent": urgent,
            "fresh": fresh,
            "fragile": fragile,
            "arrival_day": day,
            "arrival_hour": round(hour, 2),
            "max_delay_days": 0 if urgent else 1,
        }
        # 每个订单自带运费（最终价，含加急）；真实数据用托货单上的运费直给，此处按运价表模拟
        order["freight_currency"] = price_order(order, self.rate_table)["p"]
        return order
