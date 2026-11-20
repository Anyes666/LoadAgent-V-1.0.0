"""Inventory use cases and the existing Planner's qualified-manifest adapter."""

from __future__ import annotations

import csv
from contextlib import contextmanager
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from src.loadagent.domain.inventory import InventoryError, identifier, outbound_manifest, require
from src.loadagent.domain.rules.rule_engine import audit_rule_results
from src.loadagent.infrastructure.persistence.inventory import InventoryStore


PUBLIC_COMMANDS = frozenset({
    "SET_RESEARCH_POOLING_POLICY",
    "RECEIVE", "SPLIT_HU", "QUALITY", "CREATE_ORDER", "RESERVE", "PICK_CONFIRMED",
    "VERIFY_DIFFERENCE", "CANCEL_ORDER", "RETURN_VERIFIED", "PACK_CONFIRMED",
    "HU_ARRIVED_OUTBOUND", "CREATE_MANIFEST", "CONFIRM_SHIPMENT", "RELEASE_SHIPMENT", "VEHICLE_ARRIVED",
})
_LOCAL_SOLVER_LOCK = Lock()
# Declared single geometry-call budget for the current Local/BlockSpace adapter.
DEFAULT_GEOMETRY_TIME_BUDGET_SECONDS = 10


def _restore_check_ids(value, aliases):
    if isinstance(value, dict):
        return {key: _restore_check_ids(item, aliases) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore_check_ids(item, aliases) for item in value]
    if isinstance(value, str):
        return re.sub(r"INV-[CV]-\d{6}", lambda match: aliases.get(match[0], match[0]), value)
    return value


class InventoryApplication:
    def __init__(self, root, *, compute_store=None, cost_advisor=None, layout_refinement=None):
        self.store = InventoryStore(root)
        self.compute_store = compute_store
        self.cost_advisor = cost_advisor
        self.layout_refinement = layout_refinement

    @contextmanager
    def _compute_slot(self):
        require(_LOCAL_SOLVER_LOCK.acquire(blocking=False), "COMPUTE_BUSY")
        holder = "INVENTORY-" + uuid4().hex
        acquired = False
        try:
            if self.compute_store is not None:
                from src.loadagent.infrastructure.persistence.precompute_jobs import JobConflict

                try:
                    self.compute_store.claim_realtime(holder, {"kind": "INVENTORY_PLANNING"})
                    acquired = True
                except JobConflict as exc:
                    raise InventoryError("COMPUTE_BUSY", str(exc)) from exc
            yield
        finally:
            try:
                if acquired:
                    self.compute_store.release_realtime(holder)
            finally:
                _LOCAL_SOLVER_LOCK.release()

    def command(self, **command):
        require(command.get("kind") in PUBLIC_COMMANDS, "COMMAND_NOT_PUBLIC")
        result = self.store.execute(**command)
        if not result["duplicate"] and any(d.get("accepted_wait") and not d["accepted_wait"].get("reviewed_by")
                                         for d in self.store.snapshot().get("cost_decisions", {}).values()):
            from src.loadagent.application.dispatch.inventory_cost_runtime import inventory_changed

            try:
                review = inventory_changed(self, command["kind"], command["occurred_at"], command["event_id"])
            except (InventoryError, ValueError, KeyError) as exc:
                review = {"status": "REVIEW_REQUIRED", "reason": str(exc)}
            if review is not None:
                result = {**result, "revision": self.store.snapshot()["revision"], "cost_review": review}
        return result

    def plan(self, *, manifest_id, shipment_id, vehicles, event_id, occurred_at,
             expected_revision):
        """Real manifest -> normal local Planner -> checked draft; no loading action."""
        identifier(shipment_id)
        snapshot = self.store.snapshot()
        # An idempotent completed plan can be returned without solving again.
        prior = snapshot["shipments"].get(shipment_id)
        if prior:
            require(prior["planning_request"] == {"manifest_id": manifest_id, "vehicles": vehicles,
                    "event_id": event_id, "occurred_at": occurred_at}, "SHIPMENT_ALREADY_EXISTS")
            return {"shipment_id": shipment_id, "status": prior["status"], "duplicate": True,
                    "placements": prior["placements"]}
        require(snapshot["revision"] == expected_revision, "REVISION_CONFLICT")
        frozen = snapshot["manifests"].get(manifest_id)
        require(frozen is not None, "MANIFEST_NOT_FOUND")
        manifest = outbound_manifest(snapshot, frozen["order_ids"])
        require(manifest["fingerprint"] == frozen["fingerprint"], "STALE_MANIFEST")
        solved = self.verify_manifest(manifest, vehicles)
        placements, result = solved["placements"], solved["result"]
        cargo_alias, vehicle_alias = solved["cargo_alias"], solved["vehicle_alias"]
        expected = {c["cargo_id"] for c in manifest["cargo"]}
        # Check again inside the transaction: other writers may have canceled or
        # changed quality while the solver ran. Revision conflict leaves no draft.
        payload = {
            "shipment_id": shipment_id, "manifest_id": manifest_id,
            "manifest_fingerprint": manifest["fingerprint"], "order_ids": manifest["order_ids"],
            "hu_ids": sorted(expected), "vehicle_ids": sorted({str(p["vehicle_id"]) for p in placements}),
            "placements": placements, "manifest": manifest, "vehicles": vehicles,
            "solver_status": result["status"],
            "checks": _restore_check_ids(result.get("post_check", []),
                                         {**cargo_alias, **vehicle_alias}),
            "warnings": result.get("warnings", []),
            "transport_aliases": {"cargo": cargo_alias, "vehicles": vehicle_alias},
            "planning_request": {"manifest_id": manifest_id, "vehicles": vehicles,
                                 "event_id": event_id, "occurred_at": occurred_at},
        }
        receipt = self.store.execute(event_id=event_id, kind="REGISTER_DRAFT", payload=payload,
                                     occurred_at=occurred_at, expected_revision=expected_revision)
        return {**receipt, "shipment_id": shipment_id, "status": "DRAFT", "placements": placements,
                "manifest_fingerprint": manifest["fingerprint"], "solver_status": result["status"]}

    def verify_manifest(self, manifest, vehicles, *, geometry_time_budget_seconds=None,
                        geometry_mode=None):
        """Run original geometry and whole-order checks without writing a draft.

        geometry_time_budget_seconds is the declared per-solve budget passed to the
        existing planner solver (default 10s, unchanged for plan()).
        geometry_mode selects the existing planner geometry adapter; omitted/local keeps
        the historical plan() path unchanged, while COST passes block_space explicitly.
        """
        budget = (DEFAULT_GEOMETRY_TIME_BUDGET_SECONDS if geometry_time_budget_seconds is None
                  else geometry_time_budget_seconds)
        require(type(budget) in (int, float) and math.isfinite(budget) and budget > 0,
                "GEOMETRY_BUDGET_INVALID")
        mode = "local" if geometry_mode is None else geometry_mode
        require(mode in {"local", "block_space"}, "GEOMETRY_MODE_INVALID", str(mode))
        require(isinstance(vehicles, list) and vehicles, "VEHICLES_REQUIRED")
        require(all(isinstance(v, dict) for v in vehicles), "INVALID_VEHICLES")
        vehicle_ids = [identifier(v["vehicle_id"]) for v in vehicles]
        require(len(set(vehicle_ids)) == len(vehicle_ids), "DUPLICATE_VEHICLES")
        rows = [{key: value for key, value in cargo.items() if key not in {"trace", "parents"}}
                for cargo in manifest["cargo"]]
        # Planner's CSV reader infers numeric IDs. Transport aliases preserve
        # barcode identities such as "000123" without changing the legacy API.
        cargo_alias = {f"INV-C-{n:06d}": row["cargo_id"] for n, row in enumerate(rows)}
        vehicle_alias = {f"INV-V-{n:06d}": vid for n, vid in enumerate(vehicle_ids)}
        order_alias = {oid: f"INV-O-{n:06d}" for n, oid in enumerate(manifest["order_ids"])}
        transport_rows = [{**row, "cargo_id": alias, "order_id": order_alias[row["order_id"]]}
                          for alias, row in zip(cargo_alias, rows)]
        transport_vehicles = [{**vehicle, "vehicle_id": alias}
                              for alias, vehicle in zip(vehicle_alias, vehicles)]
        from src.loadagent.application.planner import run_planning

        # Inputs come exclusively from the qualified persisted manifest. Temporary
        # CSVs are transport for Planner's existing API; trace stays in the draft.
        with TemporaryDirectory(prefix="inventory-planner-") as temp:
            cargo_path, vehicle_path = Path(temp) / "cargo.csv", Path(temp) / "vehicles.csv"
            for path, records in ((cargo_path, transport_rows), (vehicle_path, transport_vehicles)):
                columns = list(dict.fromkeys(key for row in records for key in row))
                with path.open("w", newline="", encoding="utf-8-sig") as handle:
                    writer = csv.DictWriter(handle, fieldnames=columns)
                    writer.writeheader()
                    writer.writerows(records)
            with self._compute_slot():
                config = {"algorithm": {"mode": mode}, "vehicle_search": True, "time_budget_seconds": budget}
                if self.layout_refinement is not None:
                    config["layout_refinement"] = {"enabled": True, "policy": self.layout_refinement}
                result = run_planning(str(cargo_path), str(vehicle_path), config=config)
        placements = result["result_df"].to_dict("records")
        for placement in placements:
            placement["cargo_id"] = cargo_alias.get(str(placement["cargo_id"]), str(placement["cargo_id"]))
            placement["vehicle_id"] = vehicle_alias.get(str(placement["vehicle_id"]), str(placement["vehicle_id"]))
        from src.loadagent.domain.packing.loading_units import violations
        unit_errors=violations(placements,rows) if any(c.get('loading_unit_version')=='loading-unit-plan-v2' for c in rows) else []
        require(not unit_errors,'LOADING_UNIT_UNSAFE',str(unit_errors))
        expected = {c["cargo_id"] for c in rows}
        actual = [str(p["cargo_id"]) for p in placements]
        require(set(actual) == expected and len(actual) == len(expected) and
                result["unplaced_df"].empty, "SOLVER_INCOMPLETE", str(result.get("errors")))
        # Proof coverage is independent of the existing WARN/INFO admission policy.
        proof = audit_rule_results(result.get("post_check", []))
        require(proof["complete"], "SOLVER_NOT_SAFE", str(proof))
        require(result["status"] in {"ok", "needs_review"} and
                not any(c.get("status") in {"fail", "manual_review"}
                        for c in result.get("post_check", [])), "SOLVER_NOT_SAFE")
        valid_vehicles = set(vehicle_ids)
        require(all(str(p["vehicle_id"]) in valid_vehicles for p in placements), "SOLVER_UNKNOWN_VEHICLE")
        for oid in manifest["order_ids"]:
            ids = {c["cargo_id"] for c in rows if c["order_id"] == oid}
            require(len({str(p["vehicle_id"]) for p in placements if p["cargo_id"] in ids}) == 1,
                    "SOLVER_SPLIT_ORDER", oid)
        return {"placements": placements, "result": result,
                "cargo_alias": cargo_alias, "vehicle_alias": vehicle_alias,
                "checks": _restore_check_ids(result.get("post_check", []), {**cargo_alias, **vehicle_alias}) + ([{"rule_id":"LOADING_UNIT_V2","status":"pass","violations":[]}] if any(c.get("loading_unit_version")=="loading-unit-plan-v2" for c in rows) else [])}

    def cost_advise(self, **request):
        from src.loadagent.application.dispatch.inventory_cost_runtime import advise
        return advise(self, **request)

    def cost_accept(self, **request):
        from src.loadagent.application.dispatch.inventory_cost_runtime import accept
        return accept(self, **request)

    def cost_feedback(self, **request):
        from src.loadagent.application.dispatch.inventory_cost_runtime import feedback, inventory_changed
        result = feedback(self, **request)
        if not result["duplicate"]:
            try:
                review = inventory_changed(self, "COST_FEEDBACK", request["observed_at"], request["event_id"])
            except (InventoryError, ValueError, KeyError) as exc:
                review = {"status": "REVIEW_REQUIRED", "reason": str(exc)}
            if review:
                result = {**result, "cost_review": review, "revision": self.store.snapshot()["revision"]}
        return result

    def cost_review(self, **request):
        from src.loadagent.application.dispatch.inventory_cost_runtime import review
        return review(self, **request)

    def cost_loop_start(self, **request):
        from src.loadagent.application.simulation.inventory_cost_loop import start
        return start(self, **request)

    def cost_loop_advance(self, **request):
        from src.loadagent.application.simulation.inventory_cost_loop import advance
        return advance(self, **request)

    def cost_execution_schedule(self, **request):
        from src.loadagent.application.simulation.inventory_cost_loop import schedule_execution
        return schedule_execution(self, **request)

    def record_departure(self, **command):
        """Trusted execution-adapter seam; deliberately absent from public routes.

        Requires all loaded HUs, departed vehicles and actual execution reference.
        The existing execution service remains responsible for START_LOADING and
        dispatch authorization; this method only posts their confirmed facts.
        """
        require(command.get("kind") == "DEPARTURE_CONFIRMED", "EXECUTION_EVENT_REQUIRED")
        return self.store.execute(**command)
