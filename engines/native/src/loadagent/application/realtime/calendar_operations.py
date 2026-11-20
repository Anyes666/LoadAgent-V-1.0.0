"""Deterministic, wall-clock SIMULATION operations; never physical execution approval.

A solver plan reserves an arrived vehicle, but does not itself load or depart it.
One simulated forklift/bay per lane. Missed worker time is not fast-forwarded.
"""

from copy import deepcopy
from datetime import timedelta
import math
import json

from .calendar_plan import timestamp, TYPES
from .calendar_business import evaluate_vehicle, unit_ledger
from .loading_time_policy import MODE, DEFAULT_SECONDS, estimate_loading_time, validate_tier_seconds

DEFAULT_SETTINGS = {"load_seconds": 30.0, "departure_seconds": 30.0}


def operation_settings(raw=None):
    values = dict(DEFAULT_SETTINGS)
    if raw is not None:
        if not isinstance(raw, dict) or set(raw) - {
            "load_seconds",
            "departure_seconds",
            "timing_mode",
            "tier_seconds",
            "layout_refinement_enabled",
            "rolling_matching_enabled",
            "resource_windows",
            "resource_profile",
        }:
            raise ValueError(
                "仿真作业参数只允许 load_seconds、departure_seconds、timing_mode、tier_seconds、layout_refinement_enabled、rolling_matching_enabled、resource_windows、resource_profile"
            )
        values.update(raw)
    if 'resource_windows' in values:
        from .calendar_resources import normalize_resource_windows

        values['resource_windows'] = normalize_resource_windows(values['resource_windows'])
    if 'resource_profile' in values:
        from .calendar_resources import normalize_resource_profile

        values['resource_profile'] = normalize_resource_profile(values['resource_profile'])
    if "layout_refinement_enabled" in values and not isinstance(
        values["layout_refinement_enabled"], bool
    ):
        raise ValueError("布局修整开关必须为布尔值")
    if "rolling_matching_enabled" in values and not isinstance(
        values["rolling_matching_enabled"], bool
    ):
        raise ValueError("滚动换配开关必须为布尔值")
    mode = values.get("timing_mode", "fixed")
    if mode not in {"fixed", MODE}:
        raise ValueError("不支持的装车计时规则版本")
    for key in DEFAULT_SETTINGS:
        value = values[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 1 <= value <= 3600
        ):
            raise ValueError("仿真作业时长必须为 1–3600 秒；不是播放倍速")
        values[key] = float(value)
    if mode == MODE:
        values["tier_seconds"] = validate_tier_seconds(values.get("tier_seconds", DEFAULT_SECONDS))
    else:
        if "tier_seconds" in values:
            raise ValueError("固定时长模式不能包含分档时长")
        values.pop("timing_mode", None)
    return values


class CalendarOperations:
    def __init__(self, settings=None, saved=None, *, business_policy=None):
        self.data = (
            deepcopy(saved)
            if saved is not None
            else {
                "contract_version": "loadagent-calendar-operations-v1",
                "execution_scope": "SIMULATION",
                "settings": operation_settings(settings),
                "revision": 0,
                "received_ids": [],
                "plan_keys": [],
                "vehicles": [],
                "events": [],
            }
        )
        if saved is None and business_policy is not None:
            self.data["business_policy"] = deepcopy(business_policy)
        if self.data.get("contract_version") != "loadagent-calendar-operations-v1":
            raise ValueError("仿真作业快照版本不支持")
        operation_settings(self.data["settings"])
        if any(e["sequence"] != i for i, e in enumerate(self.data["events"], 1)):
            raise ValueError("仿真作业事件序号不连续")

    def snapshot(self):
        # Operations are a JSON contract; detach the complete prefix once in C.
        return json.loads(json.dumps(self.data, ensure_ascii=False, allow_nan=False))

    def observe_resource_pressure(self, lane, evaluation, now):
        """Persist one escalation per continuous known late-resource episode."""
        timing = (evaluation.get('proposal') or {}).get('release_timing') or {}
        heads = self.data.get('resource_pressure', {})
        head = heads.get(lane)
        late = timing.get('predicted_lateness_seconds', 0)
        if late > 0 and timing.get('resource_delay_seconds', 0) > 0:
            ids = sorted(o['order_id'] for o in evaluation['proposal']['orders'])
            fields = dict(lane=lane, affected_order_ids=ids,
                          predicted_departure_at=timing['predicted_departure_at'],
                          earliest_deadline_at=timing['earliest_deadline_at'],
                          predicted_lateness_seconds=late,
                          resource_id='SIMULATED-BAY/' + lane)
            if self.data['settings'].get('resource_profile'):
                fields.update(resource_id='DECLARED-RESOURCES/'+lane,
                    resource_ids=timing.get('resource_ids',[]))
            if head is None:
                episode = f"resource-episode-{len(self.data['events']) + 1}"
                self._event('RESOURCE_ESCALATED', now, episode_id=episode, **fields)
                self.data.setdefault('resource_pressure', {})[lane] = dict(episode_id=episode, affected_order_ids=ids)
                return True
            additional = set(ids) - set(head['affected_order_ids'])
            if additional:
                head['affected_order_ids'] = sorted(set(ids) | set(head['affected_order_ids']))
                self._event('RESOURCE_ESCALATION_UPDATED', now, episode_id=head['episode_id'], **fields)
                return True
        elif head is not None and (timing or evaluation.get('status') == 'IDLE'):
            self._event('RESOURCE_PRESSURE_CLEARED', now, lane=lane, episode_id=head['episode_id'])
            del heads[lane]
            return True
        return False

    def _event(self, kind, at, **fields):
        self.data["events"].append(
            {
                "sequence": len(self.data["events"]) + 1,
                "kind": kind,
                "at": at.isoformat(),
                "execution_scope": "SIMULATION",
                **fields,
            }
        )
        self.data["revision"] += 1

    def _step(self, vehicle, now):
        index = len(vehicle["loaded_cargo_ids"])
        cargo_id = vehicle["cargo_ids"][index]
        timing = vehicle.get("cargo_timing", {}).get(cargo_id)
        if timing is None:
            # Old fixed snapshots remain fixed; incomplete adaptive evidence is conservative.
            timing = estimate_loading_time(None, self.data["settings"])
        vehicle["active_load"] = {
            **deepcopy(timing),
            "cargo_id": vehicle["cargo_ids"][index],
            "load_seq": vehicle["load_sequences"][index],
            "started_at": now.isoformat(),
            "ends_at": (now + timedelta(seconds=timing["duration_seconds"])).isoformat(),
        }

    def _acquire_resources(self, vehicle, now):
        from .calendar_resources import resource_requirements

        for requirement in resource_requirements(self.data['settings'],vehicle['lane']):
            lease = dict(requirement, acquired_at=now.isoformat(), released_at=None)
            vehicle.setdefault('resource_allocations',[]).append(lease)
            self._event('RESOURCE_ACQUIRED',now,vehicle_id=vehicle['vehicle_id'],
                lane=vehicle['lane'],**deepcopy(lease))

    def _release_resources(self, vehicle, now, event):
        for lease in vehicle.get('resource_allocations',[]):
            if not lease.get('released_at') and lease['release_at']==event:
                lease['released_at'] = now.isoformat()
                self._event('RESOURCE_RELEASED',now,vehicle_id=vehicle['vehicle_id'],
                    lane=vehicle['lane'],**deepcopy(lease))

    def resume(self, now):
        """Restart incomplete work from now; preserve already recorded events and loaded cargo."""
        for vehicle in self.data["vehicles"]:
            if vehicle["state"] == "LOADING":
                self._step(vehicle, now)
                self._event(
                    "LOADING_RESUMED", now, vehicle_id=vehicle["vehicle_id"], lane=vehicle["lane"]
                )
            elif vehicle["state"] == "LOADED":
                vehicle["departure_due_at"] = (
                    now + timedelta(seconds=self.data["settings"]["departure_seconds"])
                ).isoformat()
                self._event(
                    "DEPARTURE_RESUMED", now, vehicle_id=vehicle["vehicle_id"], lane=vehicle["lane"]
                )

    def has_due_work(self, rows, sessions, now):
        """Cheap conservative check before making an independent candidate copy."""
        if self.data.get("business_policy"):
            return True  # Business gates may change with time independently of a load.
        received = set(self.data["received_ids"])
        if any(
            r.get("accepted_at")
            and r["event_id"] not in received
            and timestamp(r["accepted_at"]) <= now
            for r in rows
        ):
            return True
        plans = set(self.data["plan_keys"])
        for lane, session in sessions.items():
            for dispatch in session.get("dispatches", []):
                if dispatch.get("safety_verified") and any(
                    f"{lane}/{dispatch['dispatch_id']}/{record['vehicle_id']}" not in plans
                    for record in (dispatch.get("deep_check") or {}).get("result_records", [])
                ):
                    return True
        occupied = {v["lane"] for v in self.data["vehicles"] if v["state"] in {"LOADING", "LOADED"}}
        for v in self.data["vehicles"]:
            if (
                v["state"] == "LOADING"
                and v.get("active_load")
                and now >= timestamp(v["active_load"]["ends_at"])
            ):
                return True
            if v["state"] == "LOADED" and now >= timestamp(v["departure_due_at"]):
                return True
            if v["state"] == "QUEUED" and v["lane"] not in occupied:
                return True
        return False

    def advance(self, rows, sessions, now):
        before = self.data["revision"]
        received = set(self.data["received_ids"])
        for row in rows:
            if not row.get("accepted_at") or row["event_id"] in received:
                continue
            instant = timestamp(row["accepted_at"])
            if instant > now:
                continue
            if self.data.get("business_policy") and timestamp(row["at"]) > now:
                continue
            p, lane = row["payload"], row["lane"]
            if row["kind"] == "ORDER_ARRIVAL":
                self._event(
                    "CARGO_ARRIVED",
                    instant,
                    order_id=f"{lane}/{p['order_id']}",
                    lane=lane,
                    quantity=p["quantity"],
                    planned_at=row["at"],
                )
            else:
                for i in range(p["count"]):
                    # A batch identity is unambiguous even when another plan ID contains a numeric suffix.
                    vid = (
                        f"{lane}/{p['vehicle_id']}"
                        if p["count"] == 1
                        else f"{lane}/{p['vehicle_id']}[第{i + 1}辆]"
                    )
                    if any(v["vehicle_id"] == vid for v in self.data["vehicles"]):
                        raise ValueError("到场车辆实例编号冲突：" + vid)
                    self.data["vehicles"].append(
                        {
                            "vehicle_id": vid,
                            "source_vehicle_id": p["vehicle_id"],
                            "lane": lane,
                            "vehicle_type_id": p["vehicle_type_id"],
                            "arrived_at": instant.isoformat(),
                            "state": "WAITING",
                            "plan_key": None,
                            "loaded_cargo_ids": [],
                            "cargo_ids": [],
                            "load_sequences": [],
                            "active_load": None,
                            **(
                                {"business_input": deepcopy(p.get("business") or {})}
                                if self.data.get("business_policy")
                                else {}
                            ),
                        }
                    )
                    self._event(
                        "VEHICLE_ARRIVED", instant, vehicle_id=vid, lane=lane, planned_at=row["at"]
                    )
            received.add(row["event_id"])
            self.data["received_ids"].append(row["event_id"])

        plans = set(self.data["plan_keys"])
        assigned = {cargo for v in self.data["vehicles"] for cargo in v["cargo_ids"]}
        # Only already accepted cargo can influence handling times, never future plan rows.
        arrived_payloads = {
            (r["lane"], r["payload"]["order_id"]): r["payload"]
            for r in rows
            if r["kind"] == "ORDER_ARRIVAL"
            and r.get("accepted_at")
            and timestamp(r["accepted_at"]) <= now
        }
        for lane, session in sessions.items():
            cargo_payloads = {
                f"{lane}/{cid}": arrived_payloads.get((lane, order["order_id"]))
                for order in session.get("orders", [])
                for cid in order.get("cargo_ids", [])
            }
            for dispatch in session.get("dispatches", []):
                if not dispatch.get("safety_verified"):
                    continue
                grouped = {}
                for record in (dispatch.get("deep_check") or {}).get("result_records") or []:
                    grouped.setdefault(str(record["vehicle_id"]), []).append(record)
                physical_ids = dispatch.get("physical_vehicle_ids") or []
                if physical_ids and (len(physical_ids) != 1 or len(grouped) != 1):
                    raise ValueError("滚动释放必须绑定一个物理车辆实例")
                for source_id, records in grouped.items():
                    key = f"{lane}/{dispatch['dispatch_id']}/{source_id}"
                    if key in plans:
                        continue
                    type_id = next(
                        (
                            t
                            for t in sorted(
                                TYPES | {v["vehicle_type_id"] for v in self.data["vehicles"]},
                                key=len, reverse=True,
                            )
                            if source_id.startswith(t)
                        ),
                        None,
                    )
                    vehicle = next(
                        (
                            v
                            for v in self.data["vehicles"]
                            if v["lane"] == lane
                            and v["vehicle_type_id"] == type_id
                            and not v["plan_key"]
                            and (not physical_ids or v["vehicle_id"] == physical_ids[0])
                        ),
                        None,
                    )
                    if vehicle is None:
                        raise ValueError("配载方案找不到已到场的空闲车辆：" + key)
                    ordered = sorted(records, key=lambda r: r["load_seq"])
                    ids = [f"{lane}/{r['cargo_id']}" for r in ordered]
                    sequences = [r["load_seq"] for r in ordered]
                    if (
                        len(set(ids)) != len(ids)
                        or assigned.intersection(ids)
                        or len(set(sequences)) != len(sequences)
                    ):
                        raise ValueError("配载方案存在重复货物或装载序号")
                    assigned.update(ids)
                    vehicle.update(
                        plan_key=key,
                        state="QUEUED",
                        cargo_ids=ids,
                        load_sequences=sequences,
                        cargo_timing={
                            cid: estimate_loading_time(
                                cargo_payloads.get(cid), self.data["settings"]
                            )
                            for cid in ids
                        },
                    )
                    plans.add(key)
                    self.data["plan_keys"].append(key)
                    self._event(
                        "PLAN_ASSIGNED",
                        now,
                        vehicle_id=vehicle["vehicle_id"],
                        lane=lane,
                        quantity=len(ids),
                    )

        ledger = None

        def business_allowed(vehicle):
            nonlocal ledger
            if not self.data.get("business_policy"):
                return True
            if ledger is None:
                ledger = unit_ledger(rows, now)
            assessment = evaluate_vehicle(vehicle, rows, now, self.data["settings"], ledger=ledger)
            if assessment != vehicle.get("business"):
                vehicle["business"] = assessment
                self._event(
                    "BUSINESS_GATE_EVALUATED",
                    now,
                    vehicle_id=vehicle["vehicle_id"],
                    lane=vehicle["lane"],
                    assessment=deepcopy(assessment),
                )
            return assessment["allowed"]

        # At most one completed piece per worker observation: no burst catch-up after sleep/slow I/O.
        for vehicle in self.data["vehicles"]:
            active = vehicle["active_load"]
            if vehicle["state"] == "LOADING" and active and now >= timestamp(active["ends_at"]):
                vehicle["loaded_cargo_ids"].append(active["cargo_id"])
                self._event(
                    "CARGO_LOADED",
                    now,
                    started_at=active["started_at"],
                    scheduled_end_at=active["ends_at"],
                    duration_seconds=active.get(
                        "duration_seconds", self.data["settings"]["load_seconds"]
                    ),
                    timing_tier=active.get("tier", "FIXED"),
                    timing_policy=active.get("policy_version", "fixed-v1"),
                    vehicle_id=vehicle["vehicle_id"],
                    lane=vehicle["lane"],
                    cargo_id=active["cargo_id"],
                    load_seq=active["load_seq"],
                )
                if len(vehicle["loaded_cargo_ids"]) == len(vehicle["cargo_ids"]):
                    vehicle.update(
                        state="LOADED",
                        active_load=None,
                        loaded_at=now.isoformat(),
                        departure_due_at=(
                            now + timedelta(seconds=self.data["settings"]["departure_seconds"])
                        ).isoformat(),
                    )
                    self._event(
                        "LOADING_COMPLETED",
                        now,
                        vehicle_id=vehicle["vehicle_id"],
                        lane=vehicle["lane"],
                        quantity=len(vehicle["cargo_ids"]),
                    )
                    self._release_resources(vehicle,now,'LOADING_COMPLETED')
                else:
                    self._step(vehicle, now)
            elif vehicle["state"] == "LOADED" and now >= timestamp(vehicle["departure_due_at"]):
                if not business_allowed(vehicle):
                    continue
                vehicle.update(state="DISPATCHED", departed_at=now.isoformat())
                self._event(
                    "VEHICLE_DEPARTED", now, vehicle_id=vehicle["vehicle_id"], lane=vehicle["lane"]
                )
                self._release_resources(vehicle,now,'VEHICLE_DEPARTED')
        occupied = {v["lane"] for v in self.data["vehicles"] if v["state"] in {"LOADING", "LOADED"}}
        for vehicle in self.data["vehicles"]:
            if vehicle["state"] == "QUEUED" and vehicle["lane"] not in occupied:
                from .calendar_resources import resources_available_now

                load = sum(t['duration_seconds'] for t in vehicle['cargo_timing'].values())
                if not resources_available_now(self.data,vehicle['lane'],now,load,self.data['settings']['departure_seconds']):
                    if self.data['settings'].get('resource_profile') and not vehicle.get('resource_wait'):
                        from .calendar_resources import resource_requirements

                        vehicle['resource_wait'] = dict(started_at=now.isoformat(),
                            reason='named_resource_or_calendar_unavailable',
                            requirements=deepcopy(resource_requirements(self.data['settings'],vehicle['lane'])))
                        self._event('RESOURCE_START_BLOCKED',now,vehicle_id=vehicle['vehicle_id'],
                            lane=vehicle['lane'],**deepcopy(vehicle['resource_wait']))
                    continue
                if not business_allowed(vehicle):
                    continue
                occupied.add(vehicle["lane"])
                if vehicle.get('resource_wait'):
                    self._event('RESOURCE_START_READY',now,vehicle_id=vehicle['vehicle_id'],
                        lane=vehicle['lane'],waiting_since=vehicle['resource_wait']['started_at'])
                    del vehicle['resource_wait']
                vehicle.update(state="LOADING", loading_started_at=now.isoformat())
                self._acquire_resources(vehicle,now)
                self._step(vehicle, now)
                self._event(
                    "LOADING_STARTED", now, vehicle_id=vehicle["vehicle_id"], lane=vehicle["lane"]
                )
        return self.data["revision"] != before
