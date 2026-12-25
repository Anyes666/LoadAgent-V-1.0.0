"""Adapt the frozen three-day, historical-distribution-calibrated simulation trajectory."""
import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path

from .scenarios import LANES, PHYSICAL, PROFILE_VERSION, SCHEMA_VERSION, _line, _settings, _vehicles, validate_world


THREE_DAY_SHA = "6314929ebcf62828125363fdd5939eee0cdd3d64b853a8c4a78bd78a8e42c2d2"
ADAPTER_VERSION = "J12-LEGACY-3D-1"


def _minutes(seconds):
    if type(seconds) is not int or seconds < 0:
        raise ValueError("旧轨迹时刻须为非负整数秒")
    return (seconds + 59) // 60


def _millimetres(metres):
    mm = Decimal(str(metres)) * 1000
    if not mm.is_finite() or mm <= 0 or mm != mm.to_integral_value():
        raise ValueError("旧轨迹 HU 外廓须能精确表示为整数毫米")
    return int(mm)


def _adapt(rows, source_hash):
    lines = [_line(lane, i, 0, "four") for i, lane in enumerate(LANES)]
    by_lane = {line["id"]: line for line in lines}
    for line in lines:
        # Never coalesce source unloading ranks. A synthetic distinct service node represents each rank.
        trunk = sum(line["travel"])
        line["nodes"] = [f"{line['id']}/顺序代理网点{rank}" for rank in (1, 2, 3)]
        line["travel"] = [trunk - 100, 50, 50]
        line["node_windows"] = {node: [0, 1440] for node in line["nodes"]}
        line["route_version"] = "J12-3D-RANK-NODES-1"

    orders, hus, templates = [], [], {}
    for index, old in enumerate(rows, 1):
        oid = f"L3-O{index:04d}"
        line = by_lane[old["route"]]
        if not old["hus"] or len({h["unload_seq"] for h in old["hus"]}) != 1:
            raise ValueError(f"第 {index} 票的 HU 不完整或站序不一致")
        rank = old["hus"][0]["unload_seq"]
        if type(rank) is not int or rank not in (1, 2, 3):
            raise ValueError(f"第 {index} 票的卸货顺序没有对应节点")
        node = line["nodes"][rank - 1]
        opening, ready = _minutes(old["open"]), _minutes(old["ready"])
        if opening > ready:
            raise ValueError(f"第 {index} 票旧入库时间早于开单")
        if (sum(h["pieces"] for h in old["hus"]) != old["pieces"]
                or sum(Decimal(str(h["kg"])) for h in old["hus"]) != Decimal(str(old["kg"]))):
            raise ValueError(f"第 {index} 票原件数或总重无法对账")
        orders.append({
            "id": oid, "line": line["id"], "node": node, "eligible_line_ids": [line["id"]],
            "ultimate_destination": None, "due": ready + sum(line["travel"][:rank]) + 600,
            "split": "never", "split_basis": "source_permission_unknown", "min_qty": 1,
            "max_parts": 1, "max_gap": 0, "cross_line_allowed": False,
            "total_hus": len(old["hus"]), "quantity": len(old["hus"]), "quantity_unit": "HU",
            "internal_pieces": old["pieces"], "original_kg": old["kg"],
            "source_open_seconds": old["open"], "source_ready_seconds": old["ready"],
            "source_row": index, "source": "synthetic", "rule_version": "J12-3D-WHOLE-1",
            "revenue_cents": None,
        })
        for j, old_hu in enumerate(old["hus"], 1):
            if (old_hu.get("dimension_source") != "构造示例" or old_hu.get("category") != "general"
                    or old_hu.get("shape") != "box"):
                raise ValueError(f"第 {index} 票 HU {j} 与受支持的原构造普货输入不一致")
            hid = f"{oid}-H{j:02d}"
            hu = {
                "id": hid, "order_id": oid, "node": node, "qty": 1, "quantity_unit": "HU",
                "internal_pieces": old_hu["pieces"], "source_hu_row": j,
                "l": _millimetres(old_hu["l"]), "w": _millimetres(old_hu["w"]), "h": _millimetres(old_hu["h"]),
                "kg": old_hu["kg"], "can_stack": old_hu["can_stack"], "top_load_kg": old_hu["max_top_load_kg"],
                "fragile": old_hu["fragile"], "packaging": old_hu["packaging_kind"], "rotate": False,
                "group": "ordinary", "special_class": "normal", "template_version": 1, "source_unload_rank": rank,
                "arrival": ready, "ready": ready, "known": ready, "physical_source": "synthetic",
                "observation_source": "synthetic", "observation_basis": "frozen_constructed_dimensions",
                "observation_version": ADAPTER_VERSION, "mass_certified": False, "dimensions_certified": False,
            }
            signature = (hu["packaging"], hu["l"], hu["w"], hu["h"], hu["fragile"], hu["can_stack"], hu["top_load_kg"])
            if signature not in templates:
                tid = f"LEGACY-T{len(templates) + 1:03d}"
                templates[signature] = {"id": tid, "version": 1, "source": "synthetic",
                                        **{k: hu[k] for k in ("packaging", "l", "w", "h", "fragile", "can_stack", "top_load_kg")}}
            hu["template_id"] = templates[signature]["id"]
            hu["observed"] = {k: hu[k] for k in PHYSICAL}
            hus.append(hu)
    world = {
        "schema_version": SCHEMA_VERSION, "profile_version": PROFILE_VERSION,
        "mode": "SIMULATION", "period": "development_historical_diagnostic", "scale": "four",
        "family": "frozen_three_day_distributed_from_historical_aggregates", "seed": 20261119,
        "quality": "source_constructed", "split_mode": "never", "lines": lines,
        "vehicles": _vehicles(lines), "orders": orders, "hus": hus, "settings": _settings("four", False),
        "historical_packaging_templates": list(templates.values()),
        "provenance": {
            "adapter": ADAPTER_VERSION, "frozen_input_sha256": source_hash, "template_set": "J12-LEGACY-PACKAGE-1",
            "source_class": "archived_simulation_calibrated_to_historical_distributions",
            "node_mapping": "old unload rank maps to a synthetic distinct node on the old line",
            "source_time_mapping": "ceil(source ready seconds / 60); external arrival and known time assumed equal before queue blocking",
            "due_basis": "source ready + synthetic travel to target + 600 min",
            "customer_revenue": "excluded; historical simulated income is not a procurement cost",
        },
    }
    validate_world(world)
    return world


def make_historical_world(path):
    """Read the known local frozen source, retaining no original commercial identifiers."""
    payload = Path(path).read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != THREE_DAY_SHA:
        raise ValueError("输入哈希与该适配器对应的冻结三日批次不同，来源和字段语义需要另行核对")
    return _adapt(json.loads(payload), digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    world = make_historical_world(args.source)
    payload = json.dumps(world, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        if args.output.read_bytes() != payload:
            raise FileExistsError("已有结果内容不同，请指定新输出")
    else:
        with args.output.open("xb") as stream:
            stream.write(payload)
    print(json.dumps({"orders": len(world["orders"]), "hus": len(world["hus"]),
                      "source_sha256": THREE_DAY_SHA, "output_sha256": hashlib.sha256(payload).hexdigest()}))


if __name__ == "__main__":
    main()
