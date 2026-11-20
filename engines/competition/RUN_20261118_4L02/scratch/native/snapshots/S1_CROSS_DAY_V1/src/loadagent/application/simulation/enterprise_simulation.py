"""Full demand, explicit uniform-carton simulation; compact ranges, no sampling."""

from collections import deque
from datetime import datetime, timedelta
from hashlib import sha256
import base64
import gzip
import json
from pathlib import Path
import struct
import time
import uuid
import zlib

from src.loadagent.application.realtime.calendar_plan import timestamp
from src.loadagent.domain.simulation_capacity import grid_capacity
from src.loadagent.exports.precompute_archive import canonical
from src.loadagent.infrastructure.persistence.enterprise_simulation import create

CONTRACT = "loadagent-enterprise-simulation-plan-v1"
REPLAY = "loadagent-enterprise-simulation-replay-v1"
PROFILE = {
    "version": "uniform-carton-fleet-v1",
    "scope": "SIMULATION_ONLY",
    "box_mm": [400, 300, 300],
    "unit_grams": 5000,
    "inner_mm": [9600, 2400, 2400],
    "payload_grams": 20000000,
    "supply_seconds": 21600,
    "vehicles_per_slot_per_lane": 1,
    "bays_per_lane": 1,
    "load_seconds": 2,
    "departure_seconds": 60,
    "dispatch_percent": 80,
    "max_wait_seconds": 21600,
    "missing_quantity_policy": "QUARANTINE_WITHOUT_IMPUTATION",
    "physical_piece_to_simulated_carton": "1:1",
    "physical_execution_allowed": False,
    "economic_validation": "NOT_PERFORMED",
}
MAX_ROWS = 68115
MAX_PIECES = 1100000
MAX_DECODED = 32 * 1024 * 1024


def identity(plan):
    return sha256(canonical(plan)).hexdigest()


def make_plan(rows, *, start, end, historical_start, reference_sha256, lane_catalog):
    lanes = sorted(lane_catalog)
    lane_ids = {lane: index for index, lane in enumerate(lanes)}
    packed = bytearray(struct.pack(">I", len(rows)))
    normalized = []
    for oid, at, quantity, lane, source in rows:
        at = timestamp(at)
        delta = at - timestamp(start)
        micros = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
        label = oid.encode("utf-8")
        if not 1 <= len(label) <= 150:
            raise ValueError("企业仿真订单编号长度无效")
        packed.extend(struct.pack(">H", len(label)) + label)
        packed.extend(struct.pack(">qIH", micros, quantity or 0, lane_ids[lane]))
        packed.extend(bytes.fromhex(source))
        normalized.append([oid, at.isoformat(), quantity, lane, source])
    return {
        "contract_version": CONTRACT,
        "order_transport_policy": "WHOLE_ORDER_SAME_VEHICLE_V1",
        "start": timestamp(start).isoformat(),
        "end": timestamp(end).isoformat(),
        "historical_start": timestamp(historical_start).isoformat(),
        "reference_sha256": reference_sha256,
        "profile": json.loads(json.dumps(PROFILE)),
        "lane_catalog": lanes,
        "rows_encoding": "gzip-rows-binary-base64-v1",
        "rows_sha256": sha256(canonical(normalized)).hexdigest(),
        "rows": base64.b64encode(gzip.compress(packed, mtime=0)).decode("ascii"),
    }


def validate(plan, start, end, *, verify_source=False):
    if (
        isinstance(plan, dict)
        and plan.get("order_transport_policy", "WHOLE_ORDER_SAME_VEHICLE_V1")
        != "WHOLE_ORDER_SAME_VEHICLE_V1"
    ):
        raise ValueError("新企业模拟计划禁止自动拆单")
    if (
        not isinstance(plan, dict)
        or plan.get("contract_version") != CONTRACT
        or plan.get("profile") != PROFILE
        or plan.get("rows_encoding") != "gzip-rows-binary-base64-v1"
    ):
        raise ValueError("企业仿真合同或模拟参数版本不支持")
    start, end = timestamp(start), timestamp(end)
    if (start.isoformat(), end.isoformat()) != (plan["start"], plan["end"]):
        raise ValueError("企业仿真观察区间必须与保存的完整输入窗口相同，请重新生成")
    if not 1800 <= (end - start).total_seconds() <= 648 * 3600:
        raise ValueError("企业仿真当前支持0.5至648小时完整参考窗口")
    if len(canonical(plan)) > 4 * 1024 * 1024:
        raise ValueError("企业仿真压缩输入超过4MiB")
    try:
        compressed = base64.b64decode(plan["rows"], validate=True)
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(compressed, MAX_DECODED + 1)
        if (
            len(raw) > MAX_DECODED
            or not decoder.eof
            or decoder.unused_data
            or decoder.unconsumed_tail
        ):
            raise ValueError("企业仿真输入解码超限或流不完整")
        count = struct.unpack_from(">I", raw)[0]
        if not 0 < count <= MAX_ROWS:
            raise ValueError("企业仿真票数超限")
        rows, cursor = [], 4
        for _ in range(count):
            size = struct.unpack_from(">H", raw, cursor)[0]
            cursor += 2
            if not 1 <= size <= 150:
                raise ValueError("企业仿真订单编号长度无效")
            oid = raw[cursor : cursor + size].decode("utf-8")
            cursor += size
            micros, quantity, lane = struct.unpack_from(">qIH", raw, cursor)
            cursor += 14
            source = raw[cursor : cursor + 32].hex()
            cursor += 32
            rows.append(
                [
                    oid,
                    (start + timedelta(microseconds=micros)).isoformat(),
                    quantity or None,
                    plan["lane_catalog"][lane],
                    source,
                ]
            )
        if cursor != len(raw) or sha256(canonical(rows)).hexdigest() != plan["rows_sha256"]:
            raise ValueError("企业仿真逐票输入哈希或长度不匹配")
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        struct.error,
        zlib.error,
    ) as exc:
        raise ValueError("企业仿真逐票输入损坏") from exc
    lanes = plan["lane_catalog"]
    if not isinstance(lanes, list) or lanes != sorted(set(lanes)) or not 1 <= len(lanes) <= 128:
        raise ValueError("企业仿真线路目录无效")
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS:
        raise ValueError("企业仿真票数超出明确范围")
    ids, keys, previous, pieces, missing = set(), set(), None, 0, 0
    for row in rows:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError("企业仿真逐票格式错误")
        oid, at, quantity, lane, source = row
        when = timestamp(at)
        if (
            not isinstance(oid, str)
            or oid in ids
            or not isinstance(source, str)
            or len(source) != 64
            or source in keys
            or lane not in lanes
            or not start <= when < end
            or previous is not None
            and (when, source) < previous
        ):
            raise ValueError("企业仿真逐票身份、顺序或到场时间无效")
        if quantity is not None and (type(quantity) is not int or quantity <= 0):
            raise ValueError("企业物理件数必须为已知正整数或缺失")
        pieces += quantity or 0
        missing += quantity is None
        ids.add(oid)
        keys.add(source)
        previous = (when, source)
    if pieces > MAX_PIECES:
        raise ValueError("企业仿真件数超出明确范围")
    if verify_source:
        from .precompute_enterprise import load_reference

        reference, manifest = load_reference()
        lower = timestamp(plan["historical_start"])
        upper = lower + (end - start)
        if (
            plan["reference_sha256"] != manifest["reference_sha256"]
            or lower < timestamp(reference["start"])
            or upper > timestamp(reference["end"])
        ):
            raise ValueError("企业仿真来源或完整历史范围不匹配")
        expected = sorted(
            (r for r in reference["records"] if lower <= timestamp(r["at"]) < upper),
            key=lambda r: (timestamp(r["at"]), r["source_record_key"]),
        )
        if len(expected) != len(rows):
            raise ValueError("企业仿真必须包含整个窗口，不能抽样或漏票")
        for row, source in zip(rows, expected):
            if row[1:] != [
                (start + (timestamp(source["at"]) - lower)).isoformat(),
                source["quantity"],
                source.get("route_key") or "待核对网点",
                source["source_record_key"],
            ]:
                raise ValueError("企业仿真输入与参考逐票事实不一致")
        if lanes != sorted({r.get("route_key") or "待核对网点" for r in reference["records"]}):
            raise ValueError("企业仿真车池线路目录必须使用固定参考目录")
    slots = int((end - start).total_seconds()) // PROFILE["supply_seconds"] + 1
    return rows, {
        "orders": len(rows),
        "physical_cargo_units": pieces,
        "physical_pieces": pieces,
        "missing_quantity_orders": missing,
        "physical_vehicles": slots * len(lanes),
        "lanes": len({r[3] for r in rows}),
        "fleet_lanes": len(lanes),
        "input_start": rows[0][1],
        "input_end": rows[-1][1],
        "observation_start": start.isoformat(),
        "observation_end": end.isoformat(),
    }


def generate(*, start, duration_hours=24, reference_kind="typical", reference_start=None):
    from .precompute_enterprise import generate_demand, load_reference

    if reference_kind == "all_reference":
        reference, _ = load_reference()
        complete_hours = (
            timestamp(reference["end"]) - timestamp(reference["start"])
        ).total_seconds() / 3600
        if duration_hours != complete_hours or reference_start is not None:
            raise ValueError("全部参考必须使用完整参考时长，且不另选历史起点")
        reference_start, reference_kind = reference["start"], "typical"
    demand = generate_demand(
        start=start,
        duration_hours=duration_hours,
        reference_kind=reference_kind,
        reference_start=reference_start,
    )
    reference, manifest = load_reference()
    lower, upper = (
        timestamp(demand["demand"]["historical_start"]),
        timestamp(demand["demand"]["historical_end"]),
    )
    selected = sorted(
        (r for r in reference["records"] if lower <= timestamp(r["at"]) < upper),
        key=lambda r: (timestamp(r["at"]), r["source_record_key"]),
    )
    rows = [
        [
            order["order_id"],
            order["at"],
            order["quantity"],
            order["route_key"],
            source["source_record_key"],
        ]
        for order, source in zip(demand["demand"]["orders"], selected)
    ]
    plan = make_plan(
        rows,
        start=start,
        end=demand["end"],
        historical_start=lower,
        reference_sha256=manifest["reference_sha256"],
        lane_catalog={r.get("route_key") or "待核对网点" for r in reference["records"]},
    )
    _, summary = validate(plan, start, demand["end"])
    return {
        "plan": plan,
        "start": plan["start"],
        "end": plan["end"],
        "summary": summary,
        "summary_checked": summary,
        "executable": True,
        "enterprise_simulation": True,
        "name": "企业整批统一包装仿真",
        "profile": PROFILE,
        "historical_start": lower.isoformat(),
        "historical_end": upper.isoformat(),
        "hourly": demand["hourly"],
        "warnings": [
            "真实完整窗口订单＋明确的统一箱规/车池仿真；1已知物理件对应1模拟箱，不抽样缩货。不是企业实测包装或现场配载。",
            "缺件数订单保留并隔离；不填补件数。车辆每线路每6小时到场，箱规、重量和装卸速度均为模拟。",
            "整数网格仅适用于统一模拟箱；不等同原异构货物3D算法或经济收益验证。原小样例限制保持。",
        ],
    }


def execute(
    plan, directory, *, start, end, run_id=None, version_label="", cancelled=None, progress=None
):
    from .precompute_driver import ComputationCancelled

    begin = time.perf_counter()
    rows, summary = validate(plan, start, end)
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=False)
    database = path / "simulation.sqlite3"
    db = create(database)
    grid = grid_capacity(
        PROFILE["box_mm"], PROFILE["inner_mm"], PROFILE["unit_grams"], PROFILE["payload_grams"]
    )
    capacity = grid["capacity"]
    lanes = plan["lane_catalog"]
    queues = {lane: deque() for lane in lanes}
    available = {lane: deque() for lane in lanes}
    pending = {lane: 0 for lane in lanes}
    active = {}
    lower, upper = timestamp(start).timestamp(), timestamp(end).timestamp()
    times = [timestamp(r[1]).timestamp() for r in rows]
    db.executemany(
        "INSERT INTO orders VALUES(?,?,?,?,?,?)",
        [(r[0], at, r[1], r[2], r[3], r[4]) for r, at in zip(rows, times)],
    )
    db.commit()
    current, next_slot = lower, lower
    next_minute = (int(lower) // 60 + 1) * 60
    index = seq = arrived = assigned = departed = unknown = 0
    load_number = 0
    try:
        while True:
            if seq % 128 == 0:
                if cancelled and cancelled():
                    raise ComputationCancelled("用户取消企业仿真，未发布归档")
                if time.perf_counter() - begin > 180:
                    raise RuntimeError("compute_time_budget_exceeded")
            while index < len(rows) and times[index] <= current:
                oid, _, quantity, lane, _ = rows[index]
                if quantity is None:
                    unknown += 1
                else:
                    if quantity <= capacity:
                        queues[lane].append([oid, 0, quantity, times[index]])
                    pending[lane] += quantity
                    arrived += quantity
                index += 1
            for lane, job in list(active.items()):
                if job["departed_at"] <= current:
                    departed += job["quantity"]
                    del active[lane]
            if current == next_slot:
                slot = int((current - lower) // PROFILE["supply_seconds"])
                vehicles = [
                    (f"SIM-TRUCK-{slot:04d}-{li:03d}", lane, current)
                    for li, lane in enumerate(lanes, 1)
                ]
                db.executemany("INSERT INTO vehicles VALUES(?,?,?)", vehicles)
                for vehicle, lane, _ in vehicles:
                    available[lane].append(vehicle)
                next_slot += PROFILE["supply_seconds"]
            for lane in lanes:
                if lane in active or not available[lane] or not queues[lane]:
                    continue
                selected, count = [], 0
                for order in queues[lane]:
                    if count + order[2] <= capacity:
                        selected.append(order)
                        count += order[2]
                if not selected or (
                    count * 100 < capacity * PROFILE["dispatch_percent"]
                    and current - selected[0][3] < PROFILE["max_wait_seconds"]
                ):
                    continue
                load_number += 1
                lid = f"LOAD-{load_number:07d}"
                vid = available[lane].popleft()
                finish = current + count * PROFILE["load_seconds"]
                job = {
                    "quantity": count,
                    "start": current,
                    "loaded_at": finish,
                    "departed_at": finish + PROFILE["departure_seconds"],
                }
                db.execute(
                    "INSERT INTO loads VALUES(?,?,?,?,?,?,?)",
                    (lid, vid, lane, current, finish, job["departed_at"], count),
                )
                cell = 0
                allocations = []
                for order in selected:
                    allocations.append((lid, order[0], 0, order[2], cell))
                    cell += order[2]
                selected_ids = {o[0] for o in selected}
                queues[lane] = deque(o for o in queues[lane] if o[0] not in selected_ids)
                db.executemany("INSERT INTO allocations VALUES(?,?,?,?,?)", allocations)
                pending[lane] -= count
                assigned += count
                active[lane] = job
            loaded_total = departed + sum(
                min(j["quantity"], max(0, int((current - j["start"]) // PROFILE["load_seconds"])))
                for j in active.values()
            )
            counts = [
                arrived,
                arrived - assigned,
                assigned - loaded_total,
                loaded_total - departed,
                departed,
            ]
            if min(counts) < 0 or sum(counts[1:]) != arrived:
                raise ValueError("企业仿真数量不守恒")
            seq += 1
            at_text = datetime.fromtimestamp(current, tz=timestamp(start).tzinfo).isoformat()
            db.execute(
                "INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)",
                (seq, current, at_text, *counts, index, unknown),
            )
            if seq % 256 == 0 or current == upper:
                db.commit()
                if progress:
                    progress(seq, (current - lower) / (upper - lower))
            if current == upper:
                break
            while next_minute <= current:
                next_minute += 60
            choices = [upper, next_minute, next_slot]
            if index < len(rows):
                choices.append(times[index])
            choices.extend(
                t
                for j in active.values()
                for t in (j["loaded_at"], j["departed_at"])
                if t > current
            )
            current = min(t for t in choices if t > current)
        db.commit()
    finally:
        db.close()
    return {
        "contract": REPLAY,
        "database": str(database),
        "start": plan["start"],
        "end": plan["end"],
        "run_id": run_id or "CAL-" + uuid.uuid4().hex[:20],
        "summary": summary,
        "observation_count": seq,
        "compute_seconds": time.perf_counter() - begin,
        "grid": grid,
        "terminal_counts": dict(
            zip(("arrived", "pending", "loading", "loaded", "departed"), counts)
        ),
        "version_label": version_label,
    }
