"""Versioned synthetic near-vehicle handling time, not measured forklift cycles.

This is not a load-capacity check, robot command or field-release authorization.
The small-piece tiers represent staged handoff/placement with a forklift icon.
"""

from copy import deepcopy
import math

MODE = "size_weight_v1"
DEFAULT_SECONDS = (5, 10, 20, 35, 50, 75, 120)
# All three upper bounds must hold. Final tier is a conservative simulation fallback.
TIERS = (
    ("T1", "微小轻件", 0.3, 0.015, 5),
    ("T2", "小件", 0.5, 0.06, 20),
    ("T3", "中小件", 0.8, 0.25, 50),
    ("T4", "普通箱件", 1.2, 1.0, 300),
    ("T5", "标准大件/重件", 1.6, 2.0, 800),
    ("T6", "较大较重件", 2.2, 4.0, 1500),
    ("T7", "超出上述任一上限", None, None, None),
)
ASSUMPTION = (
    "仿真假设：货物已在车旁备好，按单件取放/就位计时；小件为短距交接示意，"
    "不代表叉车完整往返周期。未计长距离行驶、分拣、称重、绑扎或设备能力验证；"
    "不是企业实测、设备控制时长或现场装车批准。"
)


def validate_tier_seconds(values):
    if not isinstance(values, (list, tuple)) or len(values) != len(TIERS):
        raise ValueError("分档时长必须包含7个秒数")
    if any(
        isinstance(v, bool)
        or not isinstance(v, (int, float))
        or not math.isfinite(v)
        or not 1 <= v <= 3600
        for v in values
    ):
        raise ValueError("每档仿真时长必须为1–3600秒")
    if any(a > b for a, b in zip(values, values[1:])):
        raise ValueError("分档时长必须随尺寸/重量档位非递减")
    return [float(v) for v in values]


def rule_table(settings=None):
    seconds = validate_tier_seconds((settings or {}).get("tier_seconds", DEFAULT_SECONDS))
    return [
        {
            "档位": code,
            "类别": name,
            "最长边上限m": edge if edge else "其余",
            "体积上限m³": volume if volume else "其余",
            "单重上限kg": weight if weight else "其余",
            "每件秒数": seconds[i],
        }
        for i, (code, name, edge, volume, weight) in enumerate(TIERS)
    ]


def estimate_loading_time(payload, settings=None):
    settings = {"timing_mode": MODE} if settings is None else settings
    if settings.get("timing_mode", "fixed") == "fixed":
        return {
            "policy_version": "fixed-v1",
            "scope": "SIMULATION_ONLY",
            "tier": "FIXED",
            "duration_seconds": float(settings.get("load_seconds", 30)),
            "reason_code": "EXPLICIT_FIXED_SECONDS",
            "inputs": None,
        }
    if settings["timing_mode"] != MODE:
        raise ValueError("不支持的装车计时规则版本")
    seconds = validate_tier_seconds(settings.get("tier_seconds", DEFAULT_SECONDS))
    keys = ("unit_length_m", "unit_width_m", "unit_height_m", "unit_weight_kg")
    values = [payload.get(key) for key in keys] if isinstance(payload, dict) else []
    valid = len(values) == 4 and all(
        not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v > 0
        for v in values
    )
    result = {
        "policy_version": MODE,
        "scope": "SIMULATION_ONLY",
        "tier": "T7",
        "duration_seconds": seconds[-1],
        "reason_code": "MISSING_OR_INVALID_CARGO_DATA",
        "inputs": None,
    }
    if not valid:
        return result
    length, width, height, weight = values
    volume, edge = length * width * height, max(length, width, height)
    if not math.isfinite(volume):
        return result
    result.update(
        inputs={**dict(zip(keys, values)), "volume_m3": volume, "max_edge_m": edge},
        reason_code="SIZE_WEIGHT_TIER",
    )
    for i, (code, _, max_edge, max_volume, max_weight) in enumerate(TIERS[:-1]):
        # Small tolerance is for floating-point multiplication, not extra capacity.
        if edge <= max_edge + 1e-12 and volume <= max_volume + 1e-12 and weight <= max_weight:
            result.update(tier=code, duration_seconds=seconds[i])
            break
    if edge > 3 or volume > 8 or weight > 3000:
        result["reason_code"] = "OUTSIDE_DEMO_ENVELOPE_REVIEW_REQUIRED"
    return deepcopy(result)
