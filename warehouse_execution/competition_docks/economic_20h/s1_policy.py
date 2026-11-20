"""S1_BATCH_V2, deterministic FIFO batch and maximum dwell rules for this experiment."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import batch_pack
from batch_pack import pack_orders, certify_orders


IDENTITY = "S1_BATCH_V2"
THRESHOLDS = dict(tickets=24, handling_units=36, capacity_fraction=.8, maximum_dwell_seconds=43200)


class Policy:
    def __init__(self, native_root: Path, scratch: Path):
        self.native_root = Path(native_root)
        self.sequence = 0
        self.hashes = {p.name: sha256(p.read_bytes()).hexdigest()
                       for p in (Path(__file__), Path(batch_pack.__file__))}

    def decide(self, obs):
        now = obs["now"]
        truck = obs["vehicle"]
        rows = sorted(obs["ready"], key=lambda order: (order["ready"], order["id"]))
        if truck["arrived"] > now or any(o["route"] != obs["route"] or
                                         o["ready"] > now or o["open"] > now for o in rows):
            raise ValueError("FUTURE_OR_WRONG_ROUTE_IN_ACTUAL_OBSERVATION")
        horizon_hus = max(0, (obs["end"] - now - obs["close_seconds"]) // obs["hu_seconds"])
        limit = min(52, obs.get("resources", {}).get("staging", 52), horizon_hus)
        ids, plan = pack_orders(rows, max_hus=limit, truck=truck["profile"])
        included = set(ids)
        selected = [row for row in rows if row["id"] in included]
        mass = sum(o["kg"] for o in selected)
        envelope = sum(p["dim_x"] * p["dim_y"] * p["dim_z"] / 1e6 for p in plan)
        first_ready = min((o["ready"] for o in selected), default=None)
        oldest_age = None if first_ready is None else now - first_ready
        triggers = []
        if len(ids) >= THRESHOLDS["tickets"]:
            triggers.append("TICKET_BATCH")
        if len(plan) >= THRESHOLDS["handling_units"]:
            triggers.append("HU_BATCH")
        if max(mass / truck["kg"], envelope / truck["m3"]) >= THRESHOLDS["capacity_fraction"]:
            triggers.append("CAPACITY_BATCH")
        if oldest_age is not None and oldest_age >= THRESHOLDS["maximum_dwell_seconds"]:
            triggers.append("MAX_DWELL")
        action = "NO_PLAN" if not ids else "START" if triggers else "WAIT"
        reason = triggers or ["AWAIT_FIXED_BATCH" if ids else "NO_WHOLE_ORDER_FITS"]
        placements, checks = [], []
        if action == "START":
            placements, checks = certify_orders(selected, plan, truck["id"], self.native_root, truck["profile"])
        review = first_ready + THRESHOLDS["maximum_dwell_seconds"] if action == "WAIT" else None
        actual_ids = ids if action == "START" else []
        self.sequence += 1
        evidence = dict(strategy_identity=IDENTITY, observed_at=now, native_action=action,
                        native_order_ids=actual_ids, native_placements=placements, checks=checks,
                        thresholds=THRESHOLDS, reason=reason, source_sha256=self.hashes,
                        candidate=dict(order_ids=ids, handling_units=len(plan), kg=mass,
                                       physical_envelope_m3=envelope, oldest_ready=first_ready,
                                       oldest_age_seconds=oldest_age, executable_hu_limit=limit))
        return dict(action=action, native_id=f"S1B-{self.sequence:07d}", order_ids=actual_ids,
                    placements=placements, review_at=review, predicted_total_yuan=None, native_evidence=evidence)
