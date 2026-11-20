"""Inventory v1: deterministic quantity facts and whole-order outbound admission.

Quantities are integers in each SKU's declared base unit. A receipt stock identity
survives HU splitting, picking and packing; inactive parents remain in the graph.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from contextlib import contextmanager


SCHEMA = "loadagent-inventory-v1"
_EVENT_SCHEMA = ContextVar("inventory_event_schema", default=2)
_EVENT_TIME = ContextVar("inventory_event_time", default=None)
_CHECKED_SIMULATION = ContextVar("inventory_checked_simulation", default=False)

# These commands preserve existing balances or validate the balances they change.
# The loop wrappers only update metadata after their children.
_INVARIANT_PRESERVING = frozenset({
    "RECEIVE", "CREATE_ORDER", "RESERVE", "VEHICLE_ARRIVED", "HU_ARRIVED_OUTBOUND",
    "COST_LOOP_CLOCK", "COST_LOOP_ADVANCE", "COST_LOOP_DONE",
    "COST_LOOP_SEED_ORDERS", "COST_LOOP_INTAKE", "COST_LOOP_STAGING",
    "COST_LOOP_DELIVER",
})


@contextmanager
def checked_simulation():
    """Avoid repeated scans of unchanged balances within a checked journal."""
    token = _CHECKED_SIMULATION.set(True)
    try:
        yield
    finally:
        _CHECKED_SIMULATION.reset(token)


class InventoryError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


def require(condition, code, detail=""):
    if not condition:
        raise InventoryError(code, detail)


def identifier(value):
    require(isinstance(value, str) and bool(value) and value == value.strip() and len(value) <= 160,
            "INVALID_ID")
    return value.strip()


def quantity(value, *, zero=False):
    require(type(value) is int and value >= (0 if zero else 1), "INVALID_QUANTITY")
    return value


def timestamp(value):
    require(isinstance(value, str), "INVALID_TIME")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "TIMEZONE_REQUIRED")
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError) as exc:
        raise InventoryError("INVALID_TIME", str(value)) from exc


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def empty_state():
    return {"schema": SCHEMA, "revision": 0, "stocks": {}, "hus": {}, "orders": {},
            "picks": {}, "manifests": {}, "shipments": {}, "departures": {}}


def _order(state, order_id):
    require(order_id in state["orders"], "ORDER_NOT_FOUND")
    return state["orders"][order_id]


def _hu(state, hu_id):
    require(hu_id in state["hus"], "HU_NOT_FOUND", str(hu_id))
    hu = state["hus"][hu_id]
    require(hu["active"], "HU_INACTIVE", hu_id)
    return hu


def _allocations(state):
    for order in state["orders"].values():
        for allocation in order["allocations"]:
            yield order, allocation


def _remaining(allocation):
    return allocation["quantity"] - allocation["picked"] - allocation["released"]


def _reserved(state, hu_id, stock_id):
    return sum(_remaining(a) for _, a in _allocations(state)
               if a["source_hu"] == hu_id and a["stock_id"] == stock_id)


def _new_hu(state, hu_id, *, role, location, contents, parents=(), order_id=None,
            portions=None, geometry=None, quality="RELEASED"):
    hu_id = identifier(hu_id)
    require(hu_id not in state["hus"], "HU_ALREADY_EXISTS", hu_id)
    state["hus"][hu_id] = {
        "hu_id": hu_id, "active": True, "role": role,
        "location": identifier(location), "quality": quality,
        "contents": dict(contents), "parents": list(parents), "order_id": order_id,
        "portions": dict(portions or {}), "geometry": geometry,
    }
    return hu_id


def _reserved_quantities(state):
    quantities = Counter()
    for _, allocation in _allocations(state):
        quantities[(allocation["source_hu"], allocation["stock_id"])] += _remaining(allocation)
    return quantities


def balances(state):
    """Separate physical on-site, reservation, picked, departed and free quantities."""
    return _balances(state, _reserved_quantities(state))


def _balances(state, reserved_quantities):
    result = {sid: {"received": stock["received"], "on_site": 0, "reserved": 0,
                    "picked": 0, "available": 0, "departed": 0}
              for sid, stock in state["stocks"].items()}
    for hu in state["hus"].values():
        if not hu["active"]:
            continue
        for sid, count in hu["contents"].items():
            row = result[sid]
            row["on_site"] += count
            reserved = reserved_quantities[(hu["hu_id"], sid)]
            row["reserved"] += reserved
            if hu["role"] in {"INBOUND", "STORAGE"} and hu["quality"] == "RELEASED":
                row["available"] += count - reserved
            if hu["role"] in {"PICKED", "OUTBOUND", "RETURN_PENDING"}:
                row["picked"] += count
    for departure in state["departures"].values():
        for sid, count in departure["contents"].items():
            result[sid]["departed"] += count
    return result


def _assert_invariants(state):
    reserved_quantities = _reserved_quantities(state)
    for row in _balances(state, reserved_quantities).values():
        require(row["received"] == row["on_site"] + row["departed"],
                "QUANTITY_NOT_CONSERVED")
        require(min(row.values()) >= 0, "NEGATIVE_BALANCE")
    for _, allocation in _allocations(state):
        require(_remaining(allocation) >= 0 and
                0 <= allocation["returned"] <= allocation["picked"], "INVALID_ALLOCATION")
    for hu in state["hus"].values():
        if hu["active"]:
            for sid, count in hu["contents"].items():
                require(count > 0 and reserved_quantities[(hu["hu_id"], sid)] <= count,
                        "OVER_RESERVED")


def outbound_manifest(state, order_ids):
    require(isinstance(order_ids, list) and order_ids and
            len(set(order_ids)) == len(order_ids), "INVALID_ORDERS")
    cargo = []
    lanes = set()
    for oid in sorted(order_ids):
        order = _order(state, oid)
        require(order["status"] == "RESERVED", "ORDER_NOT_OPEN", oid)
        require(not order["differences"], "UNRESOLVED_DIFFERENCE", oid)
        hus = [h for h in state["hus"].values()
               if h["active"] and h["order_id"] == oid]
        require(hus and all(h["role"] == "OUTBOUND" and h["location"] == "OUTBOUND"
                            and h["quality"] == "RELEASED" and h["geometry"] for h in hus),
                "OUTBOUND_NOT_READY", oid)
        actual = Counter()
        allocations = {a["id"]: a for a in order["allocations"]}
        for hu in sorted(hus, key=lambda h: h["hu_id"]):
            require(hu["parents"] and all(p in state["hus"] for p in hu["parents"]),
                    "LINEAGE_MISSING")
            trace = []
            for aid, count in hu["portions"].items():
                a = allocations[aid]
                actual[a["line_id"]] += count
                stock = state["stocks"][a["stock_id"]]
                require(stock["owner"] == order["owner"], "OWNER_MISMATCH")
                trace.append({"allocation_id": aid, "line_id": a["line_id"],
                              "stock_id": a["stock_id"], "lot": stock["lot"],
                              "sku": stock["sku"], "base_unit": stock["base_unit"],
                              "quantity": count, "source_hu": a["source_hu"]})
            cargo.append({"cargo_id": hu["hu_id"], "order_id": oid,
                          "destination": order["destination"], "lane": order["lane"],
                          "unload_seq": order["unload_seq"], "quantity": 1,
                          **hu["geometry"], "trace": trace, "parents": hu["parents"]})
        require(dict(actual) == {line["line_id"]: line["quantity"]
                                 for line in order["lines"]}, "ORDER_INCOMPLETE", oid)
        require(all(a["picked"] == a["quantity"] and not a["released"]
                    and not a["returned"] for a in allocations.values()), "PICK_INCOMPLETE")
        lanes.add(order["lane"])
    require(len(lanes) == 1, "INCOMPATIBLE_LANES")
    body = {"schema": "loadagent-outbound-manifest-v1", "order_ids": sorted(order_ids),
            "cargo": cargo}
    return {**body, "fingerprint": digest(body)}


def _geometry(obj):
    values = {}
    for key in ("length_cm", "width_cm", "height_cm", "weight_kg"):
        value = obj.get(key)
        require(type(value) in (int, float) and math.isfinite(value) and value > 0,
                "GEOMETRY_REQUIRED", key)
        values[key] = value
    for key in ("fragile", "can_rotate", "can_stack"):
        require(type(obj.get(key)) is bool, "PACKING_RULE_REQUIRED", key)
        values[key] = "yes" if obj[key] else "no"
    require(obj.get("source") in {"MEASURED", "DECLARED", "SCENARIO"},
            "GEOMETRY_SOURCE_REQUIRED")
    # HMC-DC-01 first-phase manifest uses regular, ambient general cargo.
    # Classification is supplied by inspection, never inferred from the HU name.
    require(obj.get("category") == "general" and obj.get("shape") == "box",
            "UNSUPPORTED_PACK_CLASSIFICATION")
    values.update(category=obj["category"], shape=obj["shape"])
    from src.loadagent.domain.packing.loading_units import metadata
    values.update(metadata(obj))
    values["geometry_source"] = obj["source"]
    return values


def apply(state, kind, payload, *, event_schema_version=None, event_occurred_at=None, copy_state=True):
    """Propagate the store-owned envelope through existing nested loop commands."""
    version = _EVENT_SCHEMA.get() if event_schema_version is None else event_schema_version
    require(type(version) is int and version in {1, 2}, "EVENT_SCHEMA_UNSUPPORTED")
    token = _EVENT_SCHEMA.set(version)
    time_token = _EVENT_TIME.set(_EVENT_TIME.get() if event_occurred_at is None else event_occurred_at)
    try:
        return _apply_event(state, kind, payload, event_schema_version=version, copy_state=copy_state)
    finally:
        _EVENT_SCHEMA.reset(token)
        _EVENT_TIME.reset(time_token)


def _require_cost_pooling_record(state, shipment):
    from src.loadagent.domain.business_contract import verify_pooling_evidence

    evidence = shipment.get("accepted_pooling_evidence")
    require(isinstance(evidence, dict), "POOL_PERMISSION_EVIDENCE_MISSING")
    require(evidence.get("permission_version") == (evidence.get("policy_ref") or {}).get("permission_version"),
            "SHIPMENT_PERMISSION_VERSION_MISMATCH")
    require(evidence.get("policy_ref") == state.get("active_pooling_policy"), "POOL_POLICY_CHANGED_REPLAN_REQUIRED")
    require(_EVENT_TIME.get() is not None, "POOL_ACCEPT_TIME_REQUIRED")
    projected = shipment.get("projected_trip") or {}
    require(sorted(projected.get("order_ids", [])) == sorted(shipment["order_ids"]) and
            projected.get("permission_evaluation") == evidence.get("candidate_evaluation"), "POOL_MEMBERS_CHANGED_REPLAN_REQUIRED")
    for key in ("candidate_evaluation", "accepted_evaluation"):
        proof = verify_pooling_evidence(state, shipment["order_ids"], evidence.get(key),
            evaluated_at=_EVENT_TIME.get(), scenario_id=evidence.get("scenario_id"))
        require(proof["valid"], proof.get("reason", "POOL_PERMISSION_NOT_ALLOW"))


def apply_intake_command(state, kind, payload):
    """Apply a nested command to the outer transaction's working copy."""
    return _apply_event(state,kind,payload,event_schema_version=_EVENT_SCHEMA.get(),copy_state=False)


def _apply_event(state, kind, payload, *, event_schema_version, copy_state=True):
    """Apply one validated business fact; caller commits the returned state atomically."""
    if copy_state:
        state = deepcopy(state)
    p = payload
    if kind == "SET_RESEARCH_POOLING_POLICY":
        from src.loadagent.domain.business_contract import validate_pooling_policy

        require(event_schema_version == 2 and p.get("mode") == "SIMULATION", "SIMULATION_ONLY")
        identifier(p.get("actor"))
        study = identifier(p.get("study_id"))
        matrix = deepcopy(p.get("matrix"))
        errors = validate_pooling_policy(matrix, evaluation_context={
            "mode": "SIMULATION", "scenario_id": study, "evaluated_at": p.get("at"),
            "expected_permission_version": matrix.get("permission_version") if isinstance(matrix, dict) else None,
            "expected_content_hash": matrix.get("content_hash") if isinstance(matrix, dict) else None})
        require(not errors, "POOL_MATRIX_INVALID", str(errors))
        version = matrix["permission_version"]
        snapshots = state.setdefault("pooling_policy_snapshots", {})
        require(version not in snapshots or snapshots[version] == matrix, "POOL_VERSION_CONTENT_CONFLICT")
        snapshots[version] = matrix
        previous = state.get("active_pooling_policy", {})
        active = {"permission_id": matrix["permission_id"], "permission_version": version,
                  "content_hash": matrix["content_hash"], "mode": "SIMULATION", "study_id": study}
        same = all(previous.get(key) == value for key, value in active.items())
        active["epoch"] = previous.get("epoch", 0) + (0 if same else 1)
        state["active_pooling_policy"] = active
        result = {"status": "RESEARCH_POLICY_ACTIVE", "policy_ref": deepcopy(active)}
    elif kind == "RECEIVE":
        hu_id = identifier(p["hu_id"])
        require(p.get("quality") in {"HOLD", "RELEASED", "REJECTED"}, "INVALID_QUALITY")
        require(p["contents"] and isinstance(p["contents"], list), "EMPTY_RECEIPT")
        contents = {}
        for row in p["contents"]:
            sid = identifier(row["stock_id"])
            require(sid not in state["stocks"], "STOCK_ALREADY_EXISTS")
            stock = {key: identifier(row[key]) for key in
                     ("owner", "sku", "lot", "base_unit", "source_ref")}
            stock.update(received=quantity(row["quantity"]),
                         received_at=timestamp(p["received_at"]))
            # A SKU has one base unit for a given owner; conversions happen upstream.
            require(all(s["base_unit"] == stock["base_unit"] for s in state["stocks"].values()
                        if (s["owner"], s["sku"]) == (stock["owner"], stock["sku"])),
                    "BASE_UNIT_MISMATCH")
            state["stocks"][sid] = stock
            contents[sid] = stock["received"]
        _new_hu(state, hu_id, role="INBOUND", location=p["location"], contents=contents,
                quality=p["quality"])
        result = {"hu_id": hu_id}
    elif kind == "VEHICLE_ARRIVED":
        vid = identifier(p["vehicle_id"])
        require(bool(p.get("source_ref")), "VEHICLE_ARRIVAL_SOURCE_REQUIRED")
        facts = state.setdefault("vehicle_facts", {})
        arrival = timestamp(p["arrived_at"])
        require(vid not in facts or facts[vid]["arrived_at"] == arrival, "VEHICLE_ARRIVAL_CONFLICT")
        facts[vid] = {"arrived_at": arrival, "source_ref": p["source_ref"]}
        result = {"vehicle_id": vid, "arrived_at": arrival}
    elif kind == "SPLIT_HU":
        parent = _hu(state, p["hu_id"])
        require(parent["role"] in {"INBOUND", "STORAGE"}, "HU_NOT_SPLITTABLE")
        require(not any(_reserved(state, parent["hu_id"], sid) for sid in parent["contents"]),
                "HU_RESERVED")
        total = Counter()
        require(p["children"], "EMPTY_SPLIT")
        for child in p["children"]:
            contents = {sid: quantity(q) for sid, q in child["contents"].items()}
            total.update(contents)
            _new_hu(state, child["hu_id"], role="STORAGE", location=parent["location"],
                    contents=contents, parents=[parent["hu_id"]], quality=parent["quality"])
        require(dict(total) == parent["contents"], "SPLIT_NOT_CONSERVED")
        parent["active"] = False
        result = {"children": [c["hu_id"] for c in p["children"]]}
    elif kind == "QUALITY":
        hu = _hu(state, p["hu_id"])
        require(p["quality"] in {"HOLD", "RELEASED", "REJECTED"}, "INVALID_QUALITY")
        require(bool(p.get("inspection_ref")), "INSPECTION_REQUIRED")
        if p["quality"] == "RELEASED":
            require(not any(a["source_hu"] == hu["hu_id"] and any(
                d["allocation_id"] == a["id"] for d in order["differences"].values())
                for order, a in _allocations(state)), "UNRESOLVED_DIFFERENCE")
        hu["quality"] = p["quality"]
        hu["inspection_ref"] = p["inspection_ref"]
        result = {"quality": hu["quality"]}
    elif kind == "CREATE_ORDER":
        oid = identifier(p["order_id"])
        require(oid not in state["orders"], "ORDER_ALREADY_EXISTS")
        lines = [{"line_id": identifier(line["line_id"]), "sku": identifier(line["sku"]),
                  "quantity": quantity(line["quantity"]),
                  "lot": identifier(line["lot"]) if line.get("lot") is not None else None}
                 for line in p["lines"]]
        require(lines and len({l["line_id"] for l in lines}) == len(lines), "INVALID_LINES")
        require(type(p.get("allow_cross_lot", False)) is bool, "INVALID_CROSS_LOT")
        state["orders"][oid] = {
            "order_id": oid, "owner": identifier(p["owner"]),
            "destination": identifier(p["destination"]), "lane": identifier(p["lane"]),
            "unload_seq": quantity(p["unload_seq"]), "lines": lines,
            "allow_cross_lot": p.get("allow_cross_lot", False), "status": "OPEN",
            "allocations": [], "differences": {},
        }
        if p.get("service_deadline") is not None:
            state["orders"][oid]["service_deadline"] = timestamp(p["service_deadline"])
        if event_schema_version == 2:
            for key in ("customer_id", "destination_id", "identity_source"):
                if key in p:
                    state["orders"][oid][key] = identifier(p[key]) if p[key] is not None else None
            if "assumption_status" in p:
                require(p["assumption_status"] in {None, "ASSUMED"}, "RESEARCH_ASSUMPTION_REQUIRED")
                state["orders"][oid]["assumption_status"] = p["assumption_status"]
        result = {"order_id": oid}
    elif kind == "RESERVE":
        order = _order(state, p["order_id"])
        require(order["status"] == "OPEN", "ORDER_NOT_OPEN")
        lines = sorted(order["lines"], key=lambda line: line["lot"] is None)
        requested_skus = {line["sku"] for line in lines}
        sources = defaultdict(list)
        source_keys = set()
        for hid, hu in state["hus"].items():
            if not hu["active"] or hu["role"] not in {"INBOUND", "STORAGE"} or hu["quality"] != "RELEASED":
                continue
            for sid, count in hu["contents"].items():
                stock = state["stocks"][sid]
                if stock["owner"] == order["owner"] and stock["sku"] in requested_skus:
                    sources[stock["sku"]].append((stock["received_at"], sid, hid, stock["lot"], count))
                    source_keys.add((hid, sid))
        reserved = Counter()
        for _, allocation in _allocations(state):
            key = (allocation["source_hu"], allocation["stock_id"])
            if key in source_keys:
                reserved[key] += _remaining(allocation)
        single_lots = {}
        for index, line in enumerate(lines):
            candidates = []
            for received_at, sid, hid, lot, count in sources[line["sku"]]:
                if line["lot"] is not None and lot != line["lot"]:
                    continue
                free = count - reserved[(hid, sid)]
                if free > 0:
                    candidates.append((received_at, sid, hid, lot, free))
            candidates.sort()
            if not order["allow_cross_lot"] and line["lot"] is None:
                lots = list(dict.fromkeys(c[3] for c in candidates))
                needed_for_sku = sum(l["quantity"] for l in lines[index:]
                                     if l["sku"] == line["sku"] and l["lot"] is None)
                chosen = single_lots.get(line["sku"])
                if chosen is None:
                    chosen = next((lot for lot in lots if sum(c[4] for c in candidates
                                  if c[3] == lot) >= needed_for_sku), None)
                    single_lots[line["sku"]] = chosen
                candidates = [c for c in candidates if c[3] == chosen]
            needed = line["quantity"]
            for _, sid, hid, _, free in candidates:
                take = min(free, needed)
                aid = f"{order['order_id']}:{len(order['allocations']) + 1}"
                order["allocations"].append({"id": aid, "line_id": line["line_id"],
                    "stock_id": sid, "source_hu": hid, "quantity": take,
                    "picked": 0, "released": 0, "returned": 0})
                # Later lines share this source balance and may only take its remainder.
                reserved[(hid, sid)] += take
                needed -= take
                if not needed:
                    break
            require(needed == 0, "INSUFFICIENT_STOCK", line["line_id"])
        order["status"] = "RESERVED"
        result = {"allocations": deepcopy(order["allocations"])}
    elif kind == "PICK_CONFIRMED":
        order = _order(state, p["order_id"])
        require(order["status"] == "RESERVED", "ORDER_NOT_OPEN")
        pick_id = identifier(p["pick_id"])
        require(pick_id not in state["picks"], "PICK_ALREADY_RECORDED")
        matches = [a for a in order["allocations"] if a["id"] == p["allocation_id"]]
        require(len(matches) == 1, "ALLOCATION_NOT_FOUND")
        a = matches[0]
        actual = quantity(p["actual_quantity"], zero=True)
        short = quantity(p.get("short_quantity", 0), zero=True)
        require(actual + short > 0 and actual + short <= _remaining(a), "PICK_QUANTITY_EXCEEDED")
        source = _hu(state, a["source_hu"])
        require(source["quality"] == "RELEASED", "QUALITY_NOT_RELEASED")
        if short:
            require(bool(p.get("reason")), "SHORT_REASON_REQUIRED")
            # A short-pick observation is not an approved stock write-off. Hold
            # remaining source stock for recount, including after cancellation.
            source["quality"] = "HOLD"
            order["differences"][pick_id] = {"allocation_id": a["id"], "quantity": short,
                                             "reason": p["reason"]}
        if actual:
            source["contents"][a["stock_id"]] -= actual
            if not source["contents"][a["stock_id"]]:
                del source["contents"][a["stock_id"]]
            source["active"] = bool(source["contents"])
            a["picked"] += actual
            _new_hu(state, p["picked_hu_id"], role="PICKED", location=p["location"],
                    contents={a["stock_id"]: actual}, parents=[a["source_hu"]],
                    order_id=order["order_id"], portions={a["id"]: actual})
        state["picks"][pick_id] = deepcopy(p)
        result = {"planned_quantity": a["quantity"], "actual_quantity": a["picked"],
                  "unmet_quantity": a["quantity"] - a["picked"],
                  "pick_status": "COMPLETE" if not _remaining(a) else "PARTIAL"}
    elif kind == "VERIFY_DIFFERENCE":
        order = _order(state, p["order_id"])
        require(p["pick_id"] in order["differences"], "DIFFERENCE_NOT_FOUND")
        require(p.get("resolution") == "FOUND" and p.get("inspection_ref"),
                "RECOUNT_REQUIRED")
        del order["differences"][p["pick_id"]]
        result = {"resolution": "FOUND"}
    elif kind == "CANCEL_ORDER":
        order = _order(state, p["order_id"])
        require(order["status"] in {"OPEN", "RESERVED"}, "ORDER_LOCKED_OR_CLOSED")
        for a in order["allocations"]:
            a["released"] += _remaining(a)
        for hu in state["hus"].values():
            if hu["active"] and hu["order_id"] == order["order_id"]:
                hu["role"] = "RETURN_PENDING"
        order["status"] = "CANCELLED"
        result = {"status": "CANCELLED"}
    elif kind == "RETURN_VERIFIED":
        hu = _hu(state, p["hu_id"])
        require(hu["role"] == "RETURN_PENDING" and p.get("inspection_ref"), "RETURN_CHECK_REQUIRED")
        require(p["quality"] in {"HOLD", "RELEASED", "REJECTED"}, "INVALID_QUALITY")
        order = _order(state, hu["order_id"])
        for a in order["allocations"]:
            a["returned"] += hu["portions"].get(a["id"], 0)
        _new_hu(state, p["returned_hu_id"], role="STORAGE", location=p["location"],
                contents=hu["contents"], parents=[hu["hu_id"]], quality=p["quality"])
        hu["active"] = False
        result = {"returned_hu_id": p["returned_hu_id"]}
    elif kind == "PACK_CONFIRMED":
        order = _order(state, p["order_id"])
        require(order["status"] == "RESERVED", "ORDER_NOT_OPEN")
        require(p.get("packaging_verified") is True and p.get("quality_verified") is True
                and bool(p.get("inspection_ref")), "PACK_CHECK_REQUIRED")
        require(p["picked_hu_ids"] and len(set(p["picked_hu_ids"])) == len(p["picked_hu_ids"]),
                "INVALID_PICKED_HUS")
        contents, portions = Counter(), Counter()
        for hid in p["picked_hu_ids"]:
            hu = _hu(state, hid)
            require(hu["role"] == "PICKED" and hu["order_id"] == order["order_id"]
                    and hu["quality"] == "RELEASED", "PACK_SOURCE_INVALID")
            contents.update(hu["contents"])
            portions.update(hu["portions"])
            hu["active"] = False
        _new_hu(state, p["outbound_hu_id"], role="OUTBOUND", location="PACK",
                contents=contents, portions=portions, parents=p["picked_hu_ids"],
                order_id=order["order_id"], geometry=_geometry(p["geometry"]))
        state["hus"][p["outbound_hu_id"]]["inspection_ref"] = p["inspection_ref"]
        result = {"outbound_hu_id": p["outbound_hu_id"], "pack_status": "VERIFIED"}
    elif kind == "HU_ARRIVED_OUTBOUND":
        hu = _hu(state, p["hu_id"])
        require(hu["role"] == "OUTBOUND" and p.get("movement_ref"), "MOVEMENT_REQUIRED")
        hu["location"] = "OUTBOUND"
        result = {"location": "OUTBOUND"}
    elif kind == "CREATE_MANIFEST":
        mid = identifier(p["manifest_id"])
        require(mid not in state["manifests"], "MANIFEST_ALREADY_EXISTS")
        manifest = outbound_manifest(state, p["order_ids"])
        state["manifests"][mid] = manifest
        result = {"manifest_id": mid, **manifest}
    elif kind == "REGISTER_DRAFT":
        if event_schema_version == 2 and p.get("cost_decision_id"):
            _require_cost_pooling_record(state, p)
        manifest = outbound_manifest(state, p["order_ids"])
        require(manifest["fingerprint"] == p["manifest_fingerprint"], "STALE_MANIFEST")
        sid = identifier(p["shipment_id"])
        require(sid not in state["shipments"], "SHIPMENT_ALREADY_EXISTS")
        state["shipments"][sid] = {**deepcopy(p), "status": "DRAFT"}
        result = {"shipment_id": sid, "status": "DRAFT"}
    elif kind == "CONFIRM_SHIPMENT":
        require(bool(p.get("actor")), "ACTOR_REQUIRED")
        shipment = state["shipments"].get(p["shipment_id"])
        require(shipment is not None and shipment["status"] == "DRAFT", "DRAFT_NOT_FOUND")
        if event_schema_version == 2 and shipment.get("cost_decision_id"):
            _require_cost_pooling_record(state, shipment)
        manifest = outbound_manifest(state, shipment["order_ids"])
        require(manifest["fingerprint"] == shipment["manifest_fingerprint"], "STALE_MANIFEST")
        vehicles = set(shipment["vehicle_ids"])
        require(not any(vehicles.intersection(s["vehicle_ids"]) for s in state["shipments"].values()
                        if s["status"] in {"LOCKED", "DEPARTED"}), "VEHICLE_COMMITTED")
        shipment.update(status="LOCKED", confirmed_by=p["actor"])
        for oid in shipment["order_ids"]:
            state["orders"][oid]["status"] = "LOCKED"
        result = {"status": "LOCKED", "loading_started": False}
    elif kind == "RELEASE_SHIPMENT":
        shipment = state["shipments"].get(p["shipment_id"])
        require(shipment is not None and shipment["status"] == "LOCKED" and p.get("actor"),
                "LOCKED_SHIPMENT_REQUIRED")
        require(not shipment.get("cost_record"), "COST_EXECUTION_RELEASE_REQUIRED")
        shipment["status"] = "RELEASED"
        for oid in shipment["order_ids"]:
            state["orders"][oid]["status"] = "RESERVED"
        result = {"status": "RELEASED"}
    elif kind == "DEPARTURE_CONFIRMED":
        # Called by the execution-feedback adapter, never by candidate confirmation.
        shipment = state["shipments"].get(p["shipment_id"])
        require(shipment is not None and shipment["status"] == "LOCKED", "LOCKED_SHIPMENT_REQUIRED")
        expected = sorted(shipment["hu_ids"])
        require(sorted(p["loaded_hu_ids"]) == expected and
                sorted(p["departed_vehicle_ids"]) == sorted(shipment["vehicle_ids"]) and
                bool(p.get("execution_ref")), "EXECUTION_FEEDBACK_INCOMPLETE")
        departed_at = timestamp(p["departed_at"])
        contents = Counter()
        for hid in expected:
            hu = _hu(state, hid)
            require(hu["quality"] == "RELEASED", "QUALITY_NOT_RELEASED")
            contents.update(hu["contents"])
            hu["active"] = False
        state["departures"][p["shipment_id"]] = {
            "contents": dict(contents), "departed_at": departed_at,
            "execution_ref": p["execution_ref"],
        }
        shipment["status"] = "DEPARTED"
        for oid in shipment["order_ids"]:
            state["orders"][oid]["status"] = "DEPARTED"
        result = {"status": "DEPARTED", "departed_at": departed_at}
    elif kind.startswith("COST_LOOP_"):
        from src.loadagent.domain.inventory_cost_loop import change

        state, result = change(state, kind, p)
    elif kind in {"COST_ADVICE", "COST_ACCEPT", "COST_FEEDBACK", "COST_WAKE"}:
        from src.loadagent.domain.inventory_cost_state import change

        state, result = change(state, kind, p, event_schema_version=event_schema_version)
    else:
        raise InventoryError("UNKNOWN_COMMAND", str(kind))
    if not _CHECKED_SIMULATION.get() or kind not in _INVARIANT_PRESERVING:
        _assert_invariants(state)
    state["revision"] += 1
    return state, result
