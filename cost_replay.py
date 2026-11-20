"""COST-only projection of frozen native decisions and actual simulation loads."""
from datetime import datetime


def epoch(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def attach(plan, business, cargo, vehicles, tasks, event):
    placements = {row["physical_id"]: row for row in business["placements"]}
    if len(placements) != len(business["placements"]):
        raise ValueError("COST 物理件位置重复")
    matched = set()
    starts = {}
    equipment=business.get("equipment_execution")
    decisions = []
    for entry in business["decisions"]:
        advice = entry["advice"]
        rec = advice.get("recommendation")
        if not rec:
            continue
        stamp = epoch(advice["request"]["observed_at"])
        predicted = [trip["cost_record"]["predicted"]["payable_cents"] for trip in rec["trips"]]
        row = dict(decision_id=entry["decision_id"], action=rec["action"], at=stamp,
                   candidate_id=rec["id"], orders=rec["service_set"],
                   vehicles=[trip["vehicle_id"] for trip in rec["trips"]],
                   increment_cents=rec["increment_cents"],
                   predicted_payable_cents=sum(predicted) if all(c is not None for c in predicted) else None)
        decisions.append(row)
        event("COST_ADVICE", stamp, "ALGORITHM_OUTPUT", provenance="NATIVE_DECISION",
              decision_id=row["decision_id"], action=row["action"], vehicle_id=row["vehicles"][0])
        if rec["action"] == "START":
            trip = rec["trips"][0]
            for hu in trip["hu_ids"]:
                key=(trip["vehicle_id"], epoch(trip["start_at"]), hu)
                if key in starts:
                    raise ValueError("COST START 关联不唯一")
                starts[key] = row["decision_id"]
    if equipment:
        for row in equipment["events"]:
            event(row["kind"],row["at"],"VIRTUAL_WAREHOUSE",provenance="DERIVED_MOTION",
                  **{k:v for k,v in row.items() if k not in ("kind","at")})
        tasks.extend(equipment["tasks"])
    for v in vehicles:
        for load in v.get("loads", []):
            pid=load["physical_id"]
            place=placements.get(pid)
            c=cargo[load["cargo_id"]]
            if pid in matched or not place or load["placement"] != place or place["vehicle_id"] != v["id"] or place["ref"] != load["placement_ref"]:
                raise ValueError("COST placement 与逐件装车记录不一致")
            matched.add(pid)
            decision=starts.get((v["id"],v["load_start"],place["cargo_id"]))
            if equipment:
                task=next((t for t in equipment['tasks'] if t['physical_id']==pid and t['kind']=='LOAD_PLACE'),None)
                decision=task and task['decision_id']
                if not task or task['vehicle_id']!=v['id'] or task['end']!=load['end']:
                    raise ValueError("COST 排程与放置反馈不一致")
            if not decision or c["stored_at"] > load["start"] or not load["start"] < load["end"]:
                raise ValueError("COST 逐件任务缺少原生 START 或可执行时窗")
            if equipment: continue
            tid="COST-MOTION-"+pid
            target=[40.25,1.2,-18+(v["dock"]-1)*6]
            origin=c["slot"]
            tasks.append(dict(id=tid, kind="STAGE_TO_TRUCK", provenance="DERIVED_MOTION",
                              physical_id=pid, order_id=c["order"], decision_id=decision, placement_ref=place["ref"],
                              cargo_id=c["id"], vehicle_id=v["id"], forklift_id="FL-01",
                              start=load["start"], end=load["end"], origin=origin,target=target,home=origin,
                              path=[origin,[origin[0],origin[1],target[2]],target]))
            event("STAGE_TO_TRUCK",load["start"],"VIRTUAL_WAREHOUSE",provenance="DERIVED_MOTION",
                  task_id=tid,physical_id=pid,decision_id=decision,cargo_id=c["id"],vehicle_id=v["id"])
    if matched != set(placements):
        raise ValueError("COST placement 与已反馈物理件未全部对应")
    ordered=sorted((t for t in tasks if t["kind"]=="STAGE_TO_TRUCK"),key=lambda t:(t["start"],t["id"]))
    if any(a["end"] > b["start"] for a,b in zip(ordered,ordered[1:])):
        raise ValueError("COST 派生叉车任务时间重叠")
    costs=business["costs"]
    business["costs"]={**costs,"decisions":decisions,"order_ids":sorted({c["order"] for c in plan["cargo"]}),
                       "vehicle_ids":sorted({p["vehicle_id"] for p in placements.values()}),
                       "departed":sum(v.get("departure") is not None for v in vehicles)}

