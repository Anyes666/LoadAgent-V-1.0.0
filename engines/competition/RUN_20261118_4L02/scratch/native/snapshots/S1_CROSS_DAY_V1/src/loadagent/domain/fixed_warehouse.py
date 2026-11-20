"""Versioned fixed origin warehouse; layout is schematic, never GPS evidence."""

from copy import deepcopy
from hashlib import sha256
import json
import math

LANE_BAYS = (
    ("BAY-01", "LANE-BEIJING", "北京"),
    ("BAY-02", "LANE-SHANGHAI", "上海"),
    ("BAY-03", "LANE-HENAN", "河南"),
    ("BAY-04", "LANE-HARBIN", "哈尔滨"),
    ("BAY-05", "LANE-SHENYANG", "沈阳"),
    ("BAY-06", "LANE-CHANGCHUN", "长春"),
    ("BAY-07", "LANE-LANZHOU", "兰州"),
)
SCHEMA = "loadagent-fixed-warehouse-v1"
GENERATOR = "SYNTHETIC_FIXED_WAREHOUSE_V1"


def default_profile():
    return {
        "schema": SCHEMA,
        "warehouse_id": "WH-ORIGIN-001",
        "name": "始发专线仓库",
        "position_semantics": "BUSINESS_LAYOUT_ONLY",
        "vehicle_type": "6.8米",
        "lanes": [
            {
                "bay_id": bay,
                "lane_id": key,
                "name": name,
                "enabled": True,
                "order_weight": weight,
                "vehicles": vehicles,
            }
            for (bay, key, name), weight, vehicles in zip(
                LANE_BAYS, [22, 18, 16, 14, 12, 10, 8], [11, 9, 8, 7, 6, 5, 4]
            )
        ],
    }


def validate_profile(raw):
    if (
        not isinstance(raw, dict)
        or raw.get("schema") != SCHEMA
        or raw.get("warehouse_id") != "WH-ORIGIN-001"
    ):
        raise ValueError("仓库配置版本或身份无效")
    if set(raw) - {
        "schema",
        "warehouse_id",
        "name",
        "position_semantics",
        "vehicle_type",
        "lanes",
        "revision",
    }:
        raise ValueError("仓库配置包含不支持的字段")
    name = raw.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError("仓库名称须为1至60个字")
    if (
        raw.get("vehicle_type") != "6.8米"
        or raw.get("position_semantics") != "BUSINESS_LAYOUT_ONLY"
    ):
        raise ValueError("本版固定车池使用6.8米车型，位置仅为业务分布示意")
    lanes = raw.get("lanes")
    if not isinstance(lanes, list) or len(lanes) != len(LANE_BAYS):
        raise ValueError("须保留7个固定专线位置")
    result = deepcopy(raw)
    result.pop("revision", None)
    result["name"] = name.strip()
    seen = set()
    for lane in result["lanes"]:
        if not isinstance(lane, dict) or set(lane) - {
            "bay_id",
            "lane_id",
            "name",
            "enabled",
            "order_weight",
            "vehicles",
        }:
            raise ValueError("专线配置结构或字段无效")
        identity = (lane.get("bay_id"), lane.get("lane_id"), lane.get("name"))
        if identity not in LANE_BAYS or identity in seen:
            raise ValueError("专线身份重复或不属于当前仓库")
        seen.add(identity)
        if type(lane.get("enabled")) is not bool:
            raise ValueError("专线启用状态须为布尔值")
        weight = lane.get("order_weight")
        count = lane.get("vehicles")
        if (
            isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or not math.isfinite(weight)
            or weight < 0
            or weight > 1000
            or lane["enabled"]
            and weight <= 0
        ):
            raise ValueError("启用专线的货量权重须大于0且不超过1000")
        if type(count) is not int or not 0 <= count <= 100:
            raise ValueError("各线初始车辆数须为0至100整数")
    if not any(l["enabled"] for l in result["lanes"]):
        raise ValueError("至少启用一条经营专线")
    if sum(l["vehicles"] for l in result["lanes"]) > 100:
        raise ValueError("初始车池总计最多100辆")
    result["lanes"].sort(key=lambda l: l["bay_id"])
    return result


def revision(profile):
    return sha256(
        json.dumps(
            validate_profile(profile), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
