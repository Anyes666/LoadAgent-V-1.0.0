"""Use the calendar resource-allocation vocabulary for inventory-backed shipments."""

from copy import deepcopy

from src.loadagent.domain.cost_decision import at
from src.loadagent.domain.inventory import require


def reserve(state, trip):
    profile = trip["resource_settings"]["resource_profile"]
    pools = {p["id"]:p for p in profile["pools"]}
    leases = []
    for requirement in profile["requirements"][trip["lane"]]:
        pool = pools[requirement["pool_id"]]
        end = trip["end_at"] if requirement["release_at"] == "LOADING_COMPLETED" else trip["departure_at"]
        lease = {**deepcopy(requirement),"capacity":pool["capacity"],
            "reserved_from":trip["start_at"],"reserved_until":end,"acquired_at":None,"released_at":None}
        existing = [r for s in state["shipments"].values() for r in s.get("resource_allocations",[])
                    if r["pool_id"] == lease["pool_id"] and not r["released_at"]]
        require(all(r["capacity"] == lease["capacity"] for r in existing),"RESOURCE_PROFILE_CHANGED")
        # An actual outstanding allocation survives its predicted end.
        require(not any(r["acquired_at"] for r in existing),"RESOURCE_RELEASE_UNCONFIRMED")
        points = {at(lease["reserved_from"])} | {at(r["reserved_from"]) for r in existing
            if at(lease["reserved_from"]) <= at(r["reserved_from"]) < at(end)}
        for t in points:
            used = sum(r["units"] for r in existing if at(r["reserved_from"]) <= t < at(r["reserved_until"]))
            require(used+lease["units"] <= lease["capacity"],"RESOURCE_RESERVATION_CONFLICT")
        leases.append(lease)
    return leases


def apply_feedback(state, shipment, task):
    times = task["events"]
    start = times.get("HANDLING_STARTED")
    for lease in shipment.get("resource_allocations",[]):
        if start:
            lease["acquired_at"] = start
        release = times.get(lease["release_at"])
        if task["cancelled"] and times.get("VEHICLE_RELEASED"):
            release = times["VEHICLE_RELEASED"]
        if release:
            lease["released_at"] = release
        if lease["acquired_at"]:
            # Validate the entire actual interval, including completed allocations
            # supplied in a single delayed feedback batch.
            begin = at(lease["acquired_at"])
            end = at(lease["released_at"]) if lease["released_at"] else None
            others = [r for s in state["shipments"].values() if s is not shipment
                      for r in s.get("resource_allocations",[]) if r["pool_id"]==lease["pool_id"] and r["acquired_at"]]
            points = {begin} | {at(r["acquired_at"]) for r in others if at(r["acquired_at"]) >= begin
                                and (end is None or at(r["acquired_at"]) < end)}
            for t in points:
                used = sum(r["units"] for r in others if at(r["acquired_at"]) <= t and
                           (not r["released_at"] or t < at(r["released_at"])))
                require(used+lease["units"] <= lease["capacity"],"RESOURCE_CAPACITY_EXCEEDED")
