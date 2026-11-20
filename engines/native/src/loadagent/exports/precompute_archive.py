"""Consistent replay archive, integrity validation and conservation. No solver imports."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import gc
import math
import os
from pathlib import Path
import re
import sqlite3
import time
import zlib

import orjson

CONTRACT = "loadagent-candidate-replay-v1"
MAX_BYTES = 64 * 1024 * 1024
# Storage only: same table/index, decoded bytes/checksums and external transport.
RAW_ENCODING = "json-utf8"
COMPRESSED_ENCODING = "zlib-json-utf8-v1"
SHARED_ENCODING = "zlib-shared-warehouse-json-v1"
SHARED_SHAPES_ENCODING = "zlib-shared-warehouse-json-v2"
COLUMNAR_ENCODING = "zlib-columnar-warehouse-json-v1"
MAX_DECODED_BYTES = MAX_BYTES
# orjson may decode integers outside its 64-bit range as large floats. Keep
# arbitrary-precision legacy JSON values by falling back for those spellings.
# The scan runs on its fast native serialization, not over every Python node.
_LARGE_JSON_FLOAT = re.compile(rb"e\+?(?:1[89]|[2-9][0-9]|[12][0-9]{2}|30[0-8])(?:[,}\]]|$)")


def observation_encoding(manifest):
    encoding = manifest.get("observation_encoding", RAW_ENCODING)
    if not isinstance(encoding, str) or encoding not in {
        RAW_ENCODING,
        COMPRESSED_ENCODING,
        SHARED_ENCODING,
        SHARED_SHAPES_ENCODING,
        COLUMNAR_ENCODING,
    }:
        raise ValueError("不支持的观察点存储编码；不会猜测或回落")
    return encoding


def decode_observation_bytes(blob, encoding, expected_hash):
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise ValueError("观察点必须为二进制内容")
    blob = bytes(blob)
    if len(blob) > MAX_BYTES:
        raise ValueError("观察点存储内容超限")
    if encoding == RAW_ENCODING:
        decoded = blob
    elif encoding in {
        COMPRESSED_ENCODING,
        SHARED_ENCODING,
        SHARED_SHAPES_ENCODING,
        COLUMNAR_ENCODING,
    }:
        try:
            inflater = zlib.decompressobj()
            decoded = inflater.decompress(blob, MAX_DECODED_BYTES + 1)
            if len(decoded) > MAX_DECODED_BYTES or inflater.unconsumed_tail:
                raise ValueError("观察点解码内容超限")
            if not inflater.eof or inflater.unused_data:
                raise ValueError("观察点压缩流截断、损坏或包含尾随内容")
        except zlib.error as exc:
            raise ValueError("观察点压缩流损坏") from exc
    else:
        raise ValueError("不支持的观察点存储编码")
    if len(decoded) > MAX_DECODED_BYTES:
        raise ValueError("观察点解码内容超限")
    if sha256(decoded).hexdigest() != expected_hash:
        raise ValueError("观察点解码校验不匹配")
    return decoded


def _json_loads(decoded):
    def reject_constant(value):
        raise ValueError("观察点不能包含非有限数值")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            reject_constant(value)
        return number

    def legacy_loads():
        return json.loads(decoded, parse_constant=reject_constant, parse_float=finite_float)

    try:
        try:
            content = orjson.loads(decoded)
        except orjson.JSONDecodeError:
            # Retain legacy BOM/escaped-Unicode compatibility, while rejecting
            # nonfinite numbers and invalid UTF-8/JSON exactly at this boundary.
            content = legacy_loads()
        else:
            if _LARGE_JSON_FLOAT.search(orjson.dumps(content)):
                content = legacy_loads()
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("观察点不是有效UTF-8 JSON") from exc
    return content


def _decode_content(blob, encoding, expected_hash, *, validation=False, compact_boxes=False):
    decoded = decode_observation_bytes(blob, encoding, expected_hash)
    content = _json_loads(decoded)
    if not isinstance(content, dict):
        raise ValueError("观察点内容必须为对象")
    if encoding == COLUMNAR_ENCODING:
        if any(key in content for key in ("_action_schemas", "_box_columns", "_action_rows_json")):
            raise ValueError("列式观察包含保留的内部字段")
        if content.pop("storage_contract", None) != "warehouse-columnar-fields-v1":
            raise ValueError("列式观察字段契约不匹配")
        shared = content.pop("shared_storage_contract", None)
        if shared not in {"warehouse-shared-fields-v1", "warehouse-shared-fields-v2"}:
            raise ValueError("列式共享字段契约不匹配")
        payload, facts = content["payload"], content["ledger"]
        if "boxes" in payload or "actions" in facts:
            raise ValueError("列式观察包含歧义的重复字段")
        box_table = payload.pop("box_table", None)
        if validation and compact_boxes and shared == "warehouse-shared-fields-v1":
            columns, rows = _check_table(box_table)
            content["_box_columns"] = columns
            payload["boxes"] = rows
        else:
            payload["boxes"] = _unpack_rows(box_table)
        action_table = facts.pop("action_table", None)
        if validation and isinstance(action_table, dict) and "rows_json" in action_table:
            if set(action_table) != {"schemas", "rows_json"} or not isinstance(
                action_table["rows_json"], str
            ):
                raise ValueError("列式事件行文本无效")
            schemas, _ = _check_table({"schemas": action_table["schemas"], "rows": []})
            content["_action_schemas"] = schemas
            content["_action_rows_json"] = action_table["rows_json"]
            facts["actions"] = []  # Validated as an exact append-only prefix below.
        elif validation:
            schemas, rows = _check_table(action_table)
            content["_action_schemas"] = schemas
            facts["actions"] = rows
        else:
            facts["actions"] = _unpack_rows(action_table)
        timings = None
        if "timing_catalog" in content:
            timings = [
                (timing, any(isinstance(value, (dict, list)) for value in timing.values()))
                for timing in _unpack_rows(content.pop("timing_catalog"))
            ]
        for vehicle in facts["vehicles"]:
            if "cargo_timing_refs" in vehicle:
                if timings is None or "cargo_timing" in vehicle or "cargo_timing_table" in vehicle:
                    raise ValueError("列式作业时长包含歧义或缺失目录")
                refs = vehicle.pop("cargo_timing_refs")
                if not isinstance(refs, dict) or any(
                    not isinstance(key, str)
                    or type(index) is not int
                    or not 0 <= index < len(timings)
                    for key, index in refs.items()
                ):
                    raise ValueError("列式作业时长引用无效")
                if validation:
                    continue
                vehicle["cargo_timing"] = {
                    key: deepcopy(timings[index][0])
                    if timings[index][1]
                    else dict(timings[index][0])
                    for key, index in refs.items()
                }
                continue
            if "cargo_timing_table" not in vehicle:
                continue
            if "cargo_timing" in vehicle:
                raise ValueError("列式作业时长包含歧义的重复字段")
            table = vehicle.pop("cargo_timing_table")
            if not isinstance(table, dict) or set(table) != {"keys", "values"}:
                raise ValueError("列式作业时长索引无效")
            keys = table["keys"]
            values = _unpack_rows(table["values"])
            if (
                not isinstance(keys, list)
                or len(keys) != len(values)
                or any(not isinstance(key, str) for key in keys)
                or len(set(keys)) != len(keys)
            ):
                raise ValueError("列式作业时长索引无效")
            vehicle["cargo_timing"] = dict(zip(keys, values))
        content["storage_contract"] = shared
        encoding = SHARED_SHAPES_ENCODING if shared.endswith("v2") else SHARED_ENCODING
    if encoding in {SHARED_ENCODING, SHARED_SHAPES_ENCODING}:
        if content.pop("storage_contract", None) != (
            "warehouse-shared-fields-v2"
            if encoding == SHARED_SHAPES_ENCODING
            else "warehouse-shared-fields-v1"
        ):
            raise ValueError("共享观察字段契约不匹配")
        payload, facts = content["payload"], content["ledger"]
        live = payload["live_scene"]
        if encoding == SHARED_SHAPES_ENCODING:
            catalog = content.pop("cargo_geometry_catalog", None)
            if not isinstance(catalog, dict) or any(
                not isinstance(g, dict) or digest(g) != key for key, g in catalog.items()
            ):
                raise ValueError("形状目录指纹无效")
            for row in [*payload["boxes"], *payload.get("dashboard", {}).get("orders", [])]:
                key = row.pop("cargo_geometry_ref", None)
                if (
                    "cargo_geometry" in row
                    or key is not None
                    and (not isinstance(key, str) or key not in catalog)
                ):
                    raise ValueError("形状引用缺失或包含歧义重复字段")
                if key is not None:
                    row["cargo_geometry"] = dict(catalog[key])
        if "events" in live or "vehicles" in live or any("boxes" in v for v in payload["vehicles"]):
            raise ValueError("共享观察包含歧义的重复字段")
        live["events"], live["vehicles"] = facts["actions"], facts["vehicles"]
        if not validation:
            grouped = {}
            for box in payload["boxes"]:
                grouped.setdefault(box["vehicle_id"], []).append(box)
            for vehicle in payload["vehicles"]:
                vehicle["boxes"] = grouped.get(vehicle["vehicle_id"], [])
    return content


def decode_content(blob, encoding, expected_hash):
    """Return the unchanged public replay structure for every storage encoding."""
    return _decode_content(blob, encoding, expected_hash)


def _pack_rows(rows):
    schemas, ids, packed = [], {}, []
    for row in rows:
        keys = tuple(sorted(row))
        if keys not in ids:
            ids[keys] = len(schemas)
            schemas.append(list(keys))
        packed.append([ids[keys], *[row[key] for key in keys]])
    return {"schemas": schemas, "rows": packed}


def _check_table(table):
    if not isinstance(table, dict) or set(table) != {"schemas", "rows"}:
        raise ValueError("列式观察表结构无效")
    schemas, rows = table["schemas"], table["rows"]
    if not isinstance(schemas, list) or not isinstance(rows, list):
        raise ValueError("列式观察表结构无效")
    for keys in schemas:
        if (
            not isinstance(keys, list)
            or any(not isinstance(k, str) for k in keys)
            or len(set(keys)) != len(keys)
        ):
            raise ValueError("列式观察列名重复或无效")
    for row in rows:
        if (
            not isinstance(row, list)
            or not row
            or type(row[0]) is not int
            or not 0 <= row[0] < len(schemas)
            or len(row) != len(schemas[row[0]]) + 1
        ):
            raise ValueError("列式观察行宽或索引无效")
    return schemas, rows


def _unpack_rows(table):
    if isinstance(table, dict) and "rows_json" in table:
        if set(table) != {"schemas", "rows_json"} or not isinstance(table["rows_json"], str):
            raise ValueError("列式事件行文本无效")
        table = {
            "schemas": table["schemas"],
            "rows": _json_loads(table["rows_json"].encode("utf8")),
        }
    schemas, rows = _check_table(table)
    return [dict(zip(schemas[row[0]], row[1:])) for row in rows]


def _appended_action_rows(text, previous, schemas, previous_count, event_seq):
    if not text.startswith("[") or not text.endswith("]"):
        raise ValueError("列式事件行文本无效")
    if text == previous:
        rows = []
    elif previous == "[]":
        rows = _json_loads(text.encode("utf8"))
    else:
        prefix = previous[:-1] + ","
        if not text.startswith(prefix):
            raise ValueError("事件前缀改变或遗漏")
        rows = _json_loads(("[" + text[len(prefix) :]).encode("utf8"))
    _, rows = _check_table({"schemas": schemas, "rows": rows})
    if previous_count + len(rows) != event_seq:
        raise ValueError("事件前缀改变或遗漏")
    return rows


def _check_frozen_box_rows(columns, rows, records):
    required = ("cargo_id", "x", "y", "z", "dim_x", "dim_y", "dim_z", "load_seq")
    try:
        positions = [tuple(keys.index(key) + 1 for key in required) for keys in columns]
    except ValueError as exc:
        raise ValueError("3D坐标或装序字段缺失") from exc
    shapes = [
        keys.index("cargo_geometry") + 1 if "cargo_geometry" in keys else None for keys in columns
    ]
    for row in rows:
        cid, x, y, z, dx, dy, dz, seq = positions[row[0]]
        expected = records.get(row[cid])
        if (
            expected is None
            or (row[x], row[y], row[z], row[dx], row[dy], row[dz], row[seq]) != expected
        ):
            raise ValueError("3D坐标或装序与冻结方案不一致")
        shape = shapes[row[0]]
        if shape is not None and row[shape] is not None:
            raise ValueError("回放货物形状与原输入快照不一致")


def columnar_content(content, *, deduplicate_shapes=False):
    """Pack repeated field names only; decoded facts/coordinates stay unchanged."""
    stored = share_content(content, deduplicate_shapes=deduplicate_shapes)
    stored["shared_storage_contract"] = stored["storage_contract"]
    stored["storage_contract"] = "warehouse-columnar-fields-v1"
    stored["payload"] = dict(stored["payload"])
    stored["payload"]["box_table"] = _pack_rows(stored["payload"].pop("boxes"))
    facts = dict(stored["ledger"])
    action_table = _pack_rows(facts.pop("actions"))
    # Preserve a byte-for-byte row prefix, so sealing parses only newly appended
    # events instead of allocating the whole event history at every observation.
    facts["action_table"] = {
        "schemas": action_table["schemas"],
        "rows_json": canonical(action_table["rows"]).decode("utf8"),
    }
    vehicles = []
    timing_ids, timing_catalog = {}, []
    for vehicle in facts["vehicles"]:
        row = dict(vehicle)
        if "cargo_timing" in row:
            timing = row.pop("cargo_timing")
            refs = {}
            for cid, value in timing.items():
                key = canonical(value)
                if key not in timing_ids:
                    timing_ids[key] = len(timing_catalog)
                    timing_catalog.append(value)
                refs[cid] = timing_ids[key]
            row["cargo_timing_refs"] = refs
        vehicles.append(row)
    facts["vehicles"] = vehicles
    stored["ledger"] = facts
    stored["timing_catalog"] = _pack_rows(timing_catalog)
    return stored


def share_content(content, *, deduplicate_shapes=False):
    """Versioned storage deduplication; decoded public facts remain identical."""
    payload, facts = content["payload"], content["ledger"]
    live = payload["live_scene"]
    if live["events"] != facts["actions"] or live["vehicles"] != facts["vehicles"]:
        raise ValueError("共享字段与原始事实不一致")
    grouped = {}
    for box in payload["boxes"]:
        grouped.setdefault(box["vehicle_id"], []).append(box)
    if any(v["boxes"] != grouped.get(v["vehicle_id"], []) for v in payload["vehicles"]):
        raise ValueError("共享箱体与原始车辆方案不一致")
    stored = {
        **content,
        "storage_contract": "warehouse-shared-fields-v1",
        "payload": {
            **payload,
            "live_scene": {k: v for k, v in live.items() if k not in {"events", "vehicles"}},
            "vehicles": [
                {k: v for k, v in row.items() if k != "boxes"} for row in payload["vehicles"]
            ],
        },
    }
    if deduplicate_shapes:
        catalog = {}

        def share_shape(row):
            row = dict(row)
            if row.get("cargo_geometry") is not None:
                geometry = row.pop("cargo_geometry")
                key = digest(geometry)
                catalog[key] = geometry
                row["cargo_geometry_ref"] = key
            return row

        stored["storage_contract"] = "warehouse-shared-fields-v2"
        stored["payload"]["boxes"] = [share_shape(row) for row in payload["boxes"]]
        if "dashboard" in payload:
            stored["payload"]["dashboard"] = {
                **payload["dashboard"],
                "orders": [share_shape(row) for row in payload["dashboard"].get("orders", [])],
            }
        stored["cargo_geometry_catalog"] = catalog
    return stored


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def read(path):
    return json.loads(Path(path).read_text("utf-8"))


def write(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".new")
    with temporary.open("wb") as stream:
        stream.write(canonical(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def dispatch_audit(snapshot):
    """Keep simulated assignments distinct from completed operation facts."""
    if "sessions" not in snapshot:
        return {
            "status": "NOT_RECORDED",
            "plans": [],
            "summary": None,
            "terminal_search_diagnostics": [],
        }
    plans, diagnostics, constraints = [], [], []
    vehicles = snapshot["operations"]["vehicles"]
    for lane, session in snapshot["sessions"].items():
        for dispatch in session.get("dispatches", []):
            prefix = f"{lane}/{dispatch['dispatch_id']}/"
            physical = [v for v in vehicles if str(v.get("plan_key") or "").startswith(prefix)]
            departed = sum(v["state"] == "DISPATCHED" for v in physical)
            deadline_exception = bool(dispatch.get("forced")) or any(
                (v.get("business") or {}).get("is_deadline_exception") for v in physical
            )
            state = (
                "DEPARTED"
                if physical and departed == len(physical)
                else "PARTIALLY_DEPARTED"
                if departed
                else "ASSIGNED"
                if physical
                else "NOT_PROJECTED"
            )
            plans.append(
                {
                    "lane": lane,
                    "dispatch_id": dispatch["dispatch_id"],
                    "operation_state": state,
                    "assigned_piece_count": dispatch.get("piece_count"),
                    "assigned_vehicle_count": len(physical),
                    "departed_vehicle_count": departed,
                    "forced": dispatch.get("forced"),
                    "deadline_exception": deadline_exception,
                    "dispatch_reason": dispatch.get("dispatch_reason"),
                    "benefit": dispatch.get("benefit"),
                    "exception_flags": dispatch.get("exception_flags"),
                    "search_status": dispatch.get("search_status"),
                    "unplaced_feasibility": dispatch.get("unplaced_feasibility"),
                }
            )
        blocking = (session.get("matching_status") or {}).get("blocking_diagnostics") or {}
        for key, reason in (
            ("whole_order_manual_ids", "WHOLE_ORDER_MANUAL_HANDLING"),
            ("whole_order_waiting_vehicle_ids", "WHOLE_ORDER_WAITING_FOR_VEHICLE"),
        ):
            constraints.extend(
                {"lane": lane, "order_id": oid, "reason_code": reason}
                for oid in blocking.get(key, [])
            )
        diagnostics.extend(
            {"lane": lane, **row}
            for row in blocking.get("candidate_rejections", [])
            if row.get("search_status") == "TIMEOUT_INCOMPLETE"
            or row.get("reason_code") == "rule_evaluation_incomplete"
            or row.get("reason_code") == "whole_order_same_vehicle_required"
        )
    departed_plans = [p for p in plans if p["operation_state"] == "DEPARTED"]
    summary = {
        "assigned_plan_count": len(plans),
        "forced_assigned_plan_count": sum(bool(p["forced"]) for p in plans),
        "deadline_exception_assigned_plan_count": sum(p["deadline_exception"] for p in plans),
        "negative_benefit_assigned_plan_count": sum(
            p["benefit"] is not None and p["benefit"] < 0 for p in plans
        ),
        "fully_departed_plan_count": len(departed_plans),
        "forced_fully_departed_plan_count": sum(bool(p["forced"]) for p in departed_plans),
        "deadline_exception_fully_departed_plan_count": sum(
            p["deadline_exception"] for p in departed_plans
        ),
        "negative_benefit_fully_departed_plan_count": sum(
            p["benefit"] is not None and p["benefit"] < 0 for p in departed_plans
        ),
    }
    return {
        "contract": "loadagent-dispatch-audit-v1",
        "status": "RECORDED",
        "order_transport_policy": snapshot.get("order_transport_policy"),
        "scope": "SIMULATION_PLAN_ASSIGNMENT_AND_OPERATION_STATE",
        "search_diagnostics_scope": "TERMINAL_CANDIDATE_DIAGNOSTICS_NOT_ALL_ATTEMPTS",
        "summary": summary,
        "plans": plans,
        "terminal_search_diagnostics": diagnostics,
        "whole_order_constraints": constraints,
    }


def ledger(snapshot):
    vehicles = snapshot["operations"]["vehicles"]
    assignments = [c for v in vehicles for c in v["cargo_ids"]]
    if len(assignments) != len(set(assignments)):
        raise ValueError("同一货物重复占车")
    assigned = set(assignments)
    loaded = {c for v in vehicles for c in v["loaded_cargo_ids"]}
    departed = {c for v in vehicles if v["state"] == "DISPATCHED" for c in v["loaded_cargo_ids"]}
    loading = {(v.get("active_load") or {}).get("cargo_id") for v in vehicles} - {None}
    if not loaded <= assigned or not loading <= assigned or loaded & loading:
        raise ValueError("装车事实与分配或在装边界不一致")
    orders = []
    all_ids = set()
    for row in snapshot["rows"]:
        if not row.get("accepted_at") or row["kind"] != "ORDER_ARRIVAL":
            continue
        p = row["payload"]
        units = p.get("cargo_ids") or [
            p["order_id"] + "-" + str(i) for i in range(1, p["quantity"] + 1)
        ]
        ids = {row["lane"] + "/" + c for c in units}
        if snapshot.get("order_transport_policy") == "WHOLE_ORDER_SAME_VEHICLE_V1":
            owners = [v for v in vehicles if ids.intersection(v["cargo_ids"])]
            if owners and (len(owners) != 1 or not ids <= set(owners[0]["cargo_ids"])):
                raise ValueError("整票同车约束被违反，拒绝发布回放归档")
        if len(ids) != p["quantity"] or all_ids & ids:
            raise ValueError("到场单元身份或数量不一致")
        all_ids.update(ids)
        counts = {
            "pending": len(ids - assigned),
            "queued": len((ids & assigned) - loaded - loading),
            "loading": len(ids & loading),
            "loaded": len((ids & loaded) - departed),
            "departed": len(ids & departed),
        }
        if sum(counts.values()) != p["quantity"]:
            raise ValueError("订单单元守恒失败")
        orders.append(
            {
                "order_id": p["order_id"],
                "lane": row["lane"],
                "arrived_at": row["accepted_at"],
                "quantity": p["quantity"],
                **counts,
            }
        )
    if not assigned <= all_ids:
        raise ValueError("未到场货物提前进入装车任务")
    counts = {
        k: sum(o[k] for o in orders) for k in ("pending", "queued", "loading", "loaded", "departed")
    }
    return {
        "orders": orders,
        "vehicles": vehicles,
        "counts": {"arrived": sum(o["quantity"] for o in orders), **counts},
        "actions": snapshot["operations"]["events"],
        "dispatch_audit": dispatch_audit(snapshot),
    }


def geometry_versions(frames):
    versions, refs = {}, []
    for frame in frames:
        geometry = []
        for lane, session in frame["snapshot"]["sessions"].items():
            for d in session["dispatches"]:
                if d["safety_verified"]:
                    geometry.append(
                        {
                            "lane": lane,
                            "dispatch_id": d["dispatch_id"],
                            "vehicle_ids": d["vehicle_ids"],
                            "result_records": d["deep_check"]["result_records"],
                            "safety_verified": True,
                        }
                    )
        key = digest(geometry)
        versions.setdefault(key, geometry)
        refs.append(key)
    return versions, refs


def finalize(trace, directory, *, metadata, input_plan, cancelled=None):
    """Seal joint facts/geometry/index, SQLite backup, then verify before returning."""
    begin = time.perf_counter()
    directory = Path(directory)
    if directory.exists():
        raise ValueError("不覆盖已有归档")
    directory.mkdir(parents=True)
    streamed = trace.get("contract") == "candidate-cal-logical-driver-v2"
    frames = None if streamed else trace["frames"]
    if streamed:
        versions, count, identity = (
            trace["geometry_versions"],
            trace["observation_count"],
            trace["history_identity"],
        )
    else:
        versions, refs = geometry_versions(frames)
        count = len(frames)
        identity = {
            k: frames[0]["snapshot"]["history"][k]
            for k in ("plan_fingerprint", "parameters_fingerprint")
        }
    common = {
        "run_id": trace["run_id"],
        "cutoff_seq": count,
        "source_history_cutoff_seq": trace["source_history_cutoff_seq"],
        "start": trace["start"],
        "end": trace["end"],
    }
    write(directory / "geometry.json", {**common, "versions": versions})
    write(directory / "input-plan.json", input_plan)
    conn = sqlite3.connect(directory / "archive.sqlite3")
    try:
        if streamed:
            src = readonly(trace["observation_store"])
            try:
                if json.loads(src.execute("SELECT content FROM header").fetchone()[0]) != common:
                    raise ValueError("观察暂存库身份/截止不匹配")
                if cancelled and cancelled():
                    raise ValueError("归档已取消，未发布")
                src.backup(conn)
            finally:
                src.close()
        else:
            from src.loadagent.infrastructure.persistence.precompute_observations import SCHEMA

            conn.executescript(SCHEMA)
            conn.execute("INSERT INTO header VALUES(?)", (canonical(common),))
        for seq, (frame, ref) in enumerate(zip(frames or (), refs if not streamed else ()), 1):
            if cancelled and cancelled():
                raise ValueError("归档已取消，未发布")
            content = canonical({"payload": frame["payload"], "ledger": ledger(frame["snapshot"])})
            conn.execute(
                "INSERT INTO observations VALUES(?,?,?,?,?,?,?)",
                (
                    seq,
                    frame["at"],
                    datetime.fromisoformat(frame["at"]).timestamp(),
                    ref,
                    len(frame["snapshot"]["operations"]["events"]),
                    zlib.compress(content, level=6),
                    sha256(content).hexdigest(),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    # SQLite backup, never copy a live WAL database file.
    src = sqlite3.connect(Path(trace["runtime_history"]).resolve().as_uri() + "?mode=ro", uri=True)
    dest = sqlite3.connect(directory / "source-history.sqlite3")
    try:
        src.backup(dest)
    finally:
        dest.close()
        src.close()
    names = ("archive.sqlite3", "source-history.sqlite3", "geometry.json", "input-plan.json")
    manifest = {
        "contract": CONTRACT,
        **common,
        **metadata,
        "observation_encoding": trace.get("observation_encoding", COMPRESSED_ENCODING),
        "source_observation_policy": trace.get("source_observation_policy", "EACH_REFRESH"),
        "files": {n: sha256((directory / n).read_bytes()).hexdigest() for n in names},
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "production_release_allowed": False,
        **identity,
    }
    write(directory / "manifest.json", manifest)
    validate(directory)
    if cancelled and cancelled():
        raise ValueError("校验后已取消，未发布")
    return {
        "archive_validate_seconds": time.perf_counter() - begin,
        "archive_bytes": sum(p.stat().st_size for p in directory.iterdir() if p.is_file()),
        "manifest_fingerprint": sha256((directory / "manifest.json").read_bytes()).hexdigest(),
        "cutoff_seq": count,
        "geometry_versions": len(versions),
    }


def validate(directory):
    directory = Path(directory)
    manifest = read(directory / "manifest.json")
    if manifest.get("contract") != CONTRACT:
        raise ValueError("回放归档合同不匹配")
    encoding = observation_encoding(manifest)
    names = {"archive.sqlite3", "source-history.sqlite3", "geometry.json", "input-plan.json"}
    if set(manifest["files"]) != names:
        raise ValueError("归档文件集缺失或不匹配")
    if sum(p.stat().st_size for p in directory.iterdir() if p.is_file()) > MAX_BYTES:
        raise ValueError("完整回放归档超过64MiB；未发布")
    for name, expected in manifest["files"].items():
        if sha256((directory / name).read_bytes()).hexdigest() != expected:
            raise ValueError("归档哈希不匹配：" + name)
    geometry = read(directory / "geometry.json")
    # New explicit shapes are bound to original accepted units. Legacy archives
    # with no shape metadata continue unchanged; never infer a cylinder by name.
    from src.loadagent.domain.cargo_geometry import normalize_geometry

    cylinder_units = {}
    for event in read(directory / "input-plan.json").get("events", []):
        payload = event.get("payload", {})
        if event.get("kind") == "ORDER_ARRIVAL" and payload.get("cargo_geometry"):
            normalize_geometry(payload)
            for cid in payload.get("cargo_ids") or [
                f"{payload['order_id']}-{i}" for i in range(1, payload["quantity"] + 1)
            ]:
                cylinder_units[event["lane"] + "/" + cid] = payload["cargo_geometry"]
    # Promote the immutable geometry and release completed computation cycles
    # before repeatedly parsing observations; do not alter global GC settings.
    gc.collect()
    conn = readonly(directory / "archive.sqlite3")
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("归档数据库损坏")
        header = json.loads(conn.execute("SELECT content FROM header").fetchone()[0])
        for key in ("run_id", "cutoff_seq", "source_history_cutoff_seq", "start", "end"):
            if not manifest[key] == header[key] == geometry[key]:
                raise ValueError("事实/几何/索引截止不一致")
        rows = conn.execute(
            "SELECT seq,business_at,at_epoch,geometry_version,event_seq,content,content_sha256 FROM observations ORDER BY seq"
        )
        seen, first_at, last_at = 0, None, None
        previous, previous_actions, locked = None, [], set()
        previous_action_schemas = []
        previous_action_json, previous_event_seq, action_mode = "[]", 0, None
        validated_geometry = {}
        frozen_coordinates = {}
        for seq, at, epoch, ref, event_seq, blob, checksum in rows:
            seen += 1
            if seq != seen:
                raise ValueError("观察前缀有缺口；禁止使用终态填补过去")
            first_at = first_at or at
            last_at = at
            if (
                not math.isfinite(epoch)
                or datetime.fromisoformat(at).timestamp() != epoch
                or previous is not None
                and epoch <= previous
            ):
                raise ValueError("业务时间索引无效")
            previous = epoch
            if ref not in validated_geometry:
                if ref not in geometry["versions"] or digest(geometry["versions"][ref]) != ref:
                    raise ValueError("事实或几何版本无效")
                # Geometry is immutable within this validation call. Check each
                # version's digest once; every observation still checks its boxes.
                validated_geometry[ref] = {
                    d["lane"] + "/" + r["cargo_id"]: r
                    for d in geometry["versions"][ref]
                    for r in d["result_records"]
                }
                if encoding == COLUMNAR_ENCODING and not cylinder_units:
                    frozen_coordinates[ref] = {
                        cid: (
                            r["x"],
                            r["y"],
                            r["z"],
                            r["dim_x"],
                            r["dim_y"],
                            r["dim_z"],
                            r["load_seq"],
                        )
                        for cid, r in validated_geometry[ref].items()
                    }
            content = _decode_content(
                blob, encoding, checksum, validation=True, compact_boxes=not cylinder_units
            )
            facts = content["ledger"]
            actions = facts["actions"]
            previous_event_count = previous_event_seq
            row_text = content.get("_action_rows_json")
            mode = "text" if row_text is not None else "rows"
            if action_mode is not None and mode != action_mode:
                raise ValueError("观察点事件行编码改变")
            action_mode = mode
            if row_text is not None:
                actions = _appended_action_rows(
                    row_text,
                    previous_action_json,
                    content["_action_schemas"],
                    previous_event_count,
                    event_seq,
                )
                previous_action_json = row_text
                new_actions = actions
            else:
                if len(actions) != event_seq or actions[:previous_event_count] != previous_actions:
                    raise ValueError("事件前缀改变或遗漏")
                previous_actions = actions
                new_actions = actions[previous_event_count:]
            # The identical prefix was already time-checked against an earlier
            # strictly increasing epoch. Only new events need timestamp parsing.
            if encoding == COLUMNAR_ENCODING:
                schemas = content["_action_schemas"]
                if schemas[: len(previous_action_schemas)] != previous_action_schemas:
                    raise ValueError("事件列名前缀改变或遗漏")
                previous_action_schemas = schemas
                try:
                    at_columns = [columns.index("at") + 1 for columns in schemas]
                except ValueError as exc:
                    raise ValueError("事件时间字段缺失") from exc
                new_times = (row[at_columns[row[0]]] for row in new_actions)
            else:
                new_times = (a["at"] for a in new_actions)
            if any(datetime.fromisoformat(at).timestamp() > epoch for at in new_times):
                raise ValueError("未来事件泄漏")
            previous_event_seq = event_seq
            if any(
                datetime.fromisoformat(o["arrived_at"]).timestamp() > epoch for o in facts["orders"]
            ):
                raise ValueError("未来订单泄漏")
            if (
                sum(
                    facts["counts"][k]
                    for k in ("pending", "queued", "loading", "loaded", "departed")
                )
                != facts["counts"]["arrived"]
            ):
                raise ValueError("归档库存不守恒")
            records = validated_geometry[ref]
            payload = content["payload"]
            if payload["live_scene"]["run_id"] != manifest["run_id"]:
                raise ValueError("场景运行身份不一致")
            boxes_by_vehicle = {}
            boxes_to_check = payload["boxes"]
            if encoding == COLUMNAR_ENCODING and "_box_columns" in content:
                _check_frozen_box_rows(
                    content["_box_columns"], boxes_to_check, frozen_coordinates[ref]
                )
                boxes_to_check = ()
            if cylinder_units:
                for box in payload["boxes"]:
                    boxes_by_vehicle.setdefault(box["vehicle_id"], []).append(box)
            for box in boxes_to_check:
                record = records.get(box["cargo_id"])
                if record is None or (
                    box["x"],
                    box["y"],
                    box["z"],
                    box["dim_x"],
                    box["dim_y"],
                    box["dim_z"],
                    box["load_seq"],
                ) != (
                    record["x"],
                    record["y"],
                    record["z"],
                    record["dim_x"],
                    record["dim_y"],
                    record["dim_z"],
                    record["load_seq"],
                ):
                    raise ValueError("3D坐标或装序与冻结方案不一致")
                shape = box.get("cargo_geometry")
                expected_shape = cylinder_units.get(box["cargo_id"])
                if shape != expected_shape:
                    raise ValueError("回放货物形状与原输入快照不一致")
                if shape:
                    if abs(box["z"]) > 0.001 or any(
                        not math.isclose(box[k], d, abs_tol=0.001, rel_tol=0)
                        for k, d in (
                            ("dim_x", shape["diameter_m"] * 100),
                            ("dim_y", shape["diameter_m"] * 100),
                            ("dim_z", shape["height_m"] * 100),
                        )
                    ):
                        raise ValueError("回放圆柱违反竖直落地外接占位约束")
                    for other in boxes_by_vehicle[box["vehicle_id"]]:
                        if (
                            other["vehicle_id"] == box["vehicle_id"]
                            and other["cargo_id"] != box["cargo_id"]
                            and all(
                                box[k] + box[d] > other[k] + 0.001
                                and other[k] + other[d] > box[k] + 0.001
                                for k, d in (("x", "dim_x"), ("y", "dim_y"))
                            )
                            and other["z"] >= box["z"] + box["dim_z"] - 0.001
                        ):
                            raise ValueError("回放圆柱不得承托上方货物")
            current_locked = {c for v in facts["vehicles"] for c in v["loaded_cargo_ids"]}
            if not locked <= current_locked:
                raise ValueError("已装货物消失")
            locked = current_locked
            # Do not retain the entire preceding frame while decoding the next.
            # Only its checked action prefix and locked cargo IDs are needed.
            del content, facts, payload, boxes_by_vehicle, actions
        if not seen or seen != manifest["cutoff_seq"]:
            raise ValueError("观察前缀有缺口；禁止使用终态填补过去")
        if first_at != manifest["start"] or last_at != manifest["end"]:
            raise ValueError("观察起终点缺失")
    finally:
        conn.close()
    source = readonly(directory / "source-history.sqlite3")
    try:
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("源历史一致性快照损坏")
        if source.execute("SELECT run_id,latest_seq FROM history_runs").fetchall() != [
            (manifest["run_id"], manifest["source_history_cutoff_seq"])
        ]:
            raise ValueError("源历史身份/截止不匹配")
        if source.execute(
            "SELECT MAX(seq),MAX(observed_at) FROM history_observations"
        ).fetchone() != (manifest["source_history_cutoff_seq"], manifest["end"]):
            raise ValueError("源历史终点不匹配")
    finally:
        source.close()
    return manifest
