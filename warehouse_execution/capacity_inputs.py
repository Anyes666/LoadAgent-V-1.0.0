"""Read and verify the frozen P1-D workbook, request and P0 arrival lineage."""

import json
from collections import defaultdict

from dispatch_inputs import cargo_size, vehicle_capacity
from .admission import P0_HASHES, file_hash, read, require, seconds
from .dual_admission import preflight_dual

REQUEST_SHA = "a5d49cfe9a86f6fc1910347d623a778a14adfc8903f06581287fed22b9cbed01"
WORKBOOK_SHA = "e5834f0c2187101c6e04cb193d184d8399a25ea6a59b176e7beba578ff7c1b8f"
P0_EXTRA = {
    "baseline_events.jsonl": "31b98479a11f67d62489f8ab990b588ce8425337091a607361157657d4b2919d",
    "baseline.json": "36d8392766b1210e140bf50016e4a65b4096d08bf6be47428713152dc5c69968",
    "capacity_screen.json": "19785dd492aca875f640ae3530a5ae26ebf542e0264a956a022c3fbe7249ae83",
}
EQUIPMENT_SHA = "7df1ee8210bf1c5a0f16d4f06b7bd6111da95db2a3ce233a04c8168997590b79"
SCHEMA = "warehouse-capacity-p1-d-v1"


def normalize(request_path, workbook, p0_dir, equipment_path):
    hashes = {str(path.resolve()): file_hash(path) for path in
              [request_path, workbook, equipment_path, *(p0_dir / name for name in (*P0_HASHES, *P0_EXTRA))]}
    for path, expected in [(request_path, REQUEST_SHA), (workbook, WORKBOOK_SHA), (equipment_path, EQUIPMENT_SHA),
                           *((p0_dir / n, h) for n, h in {**P0_HASHES, **P0_EXTRA}.items())]:
        require(hashes[str(path.resolve())] == expected, f"FROZEN_INPUT_CHANGED:{path.name}")
    request = read(request_path)
    plan, cost = request["plan"], request["config"]["cost"]
    require(plan["sha256"] == WORKBOOK_SHA, "WORKBOOK_LINEAGE")
    require((cost["start_at"], cost["horizon_end"]) ==
            ("2026-11-12T08:10:00+08:00", "2026-11-13T00:00:00+08:00"), "SHIFT_CHANGED")
    start, end = seconds(cost["start_at"]), seconds(cost["horizon_end"])
    manual = set(cost["manual_hold_orders"])
    groups, pieces = defaultdict(list), {}
    for row in plan["cargo"]:
        oid, lane = row["order"], row["lane"]
        size, kg = cargo_size(row)
        rules = cost["handling_by_cargo"][row["id"]]
        require(not any(rules[key] for key in ("允许旋转", "允许堆叠", "承压状态")), "UNSUPPORTED_FROZEN_HANDLING_RULE")
        for n in range(1, row["quantity"] + 1):
            pid = f"{lane}/{oid}-{row['id']}-{n}"
            require(pid not in pieces, "DUPLICATE_PLANNED_PIECE")
            pieces[pid] = {"id":pid,"order":oid,"lane":lane,"cargo_id":row["id"],"size_m":size,"kg":kg,
                           "arrival":seconds(row["arrival"]),"source_row":row["row"],
                           "requirements":row["requirements"],"handling":rules}
            groups[oid].append(pid)
    source_keys, input_keys, arrivals = set(), set(), {}
    with (p0_dir / "baseline_events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            ev = json.loads(line)
            if ev["kind"] != "RECEIVED":
                continue
            pid = ev["piece_id"]
            at = seconds(ev["at"])
            require(pid in pieces and pid not in arrivals and ev["order_id"] == pieces[pid]["order"]
                    and start <= at <= end and at == pieces[pid]["arrival"], "FROZEN_ARRIVAL_MISMATCH")
            require(ev["id"] not in source_keys and ev["task_id"] not in input_keys and ev["id"] and ev["task_id"],
                    "DUPLICATE_ARRIVAL_SOURCE")
            source_keys.add(ev["id"])
            input_keys.add(ev["task_id"])
            arrivals[pid] = {"source_event_id":ev["id"],"source_input_id":ev["task_id"],"source_at":ev["at"]}
    require(set(arrivals)==set(pieces) and len(pieces)==8046, "ARRIVAL_LINEAGE_COVERAGE")
    for pid, provenance in arrivals.items():
        pieces[pid].update(provenance)
    require(set(groups)==set(cost["orders"]) and len(groups)==2000 and manual <= set(groups), "ORDER_LINEAGE_COVERAGE")
    orders={}
    for oid,pids in groups.items():
        terms = cost["orders"][oid]
        require(len({pieces[pid]["lane"] for pid in pids})==1, "ORDER_CROSS_LANE")
        ready = max(max(pieces[pid]["arrival"] for pid in pids), seconds(terms["ready_at"]))
        orders[oid] = {**terms,"id":oid,"pieces":pids,"lane":pieces[pids[0]]["lane"],"ready":ready,
                       "cutoff":seconds(terms["deadline"]),"manual":oid in manual}
    require(len(manual)==691 and sum(len(groups[o]) for o in manual)==3137, "MANUAL_QUEUE_LINEAGE")
    fleet={}
    for row in plan["vehicles"]:
        vid = row["id"]
        terms = cost["vehicles"][vid]
        require(vid not in fleet and terms["charge_start_kind"]=="VEHICLE_ARRIVED", "FLEET_OR_WAIT_TERMS_UNSUPPORTED")
        fleet[vid] = {**vehicle_capacity(plan,row), **terms,"id":vid,"lane":row["lane"],"model":row["type"],
                      "arrival":seconds(row["arrival"]),"window":seconds(terms["window_start"]),
                      "cutoff":seconds(terms["window_end"])}
    require(len(fleet)==18 and set(fleet)==set(cost["vehicles"]), "FLEET_LINEAGE_COVERAGE")
    return {"schema":SCHEMA,"input_sha256":hashes,"start":start,"end":end,"pieces":pieces,
            "orders":orders,"vehicles":fleet,"fee_profile":cost["profile"],"equipment_fixture":read(equipment_path),
            "history":{"baseline":read(p0_dir/"baseline.json"),"screen":read(p0_dir/"capacity_screen.json")},
            "policy":{"max_order_prefix":4,"priority_after_skips":3,"maximum_parallel_trips":1,
                      "packing":"P1_REAR_DOOR_CENTERED_SINGLE_FLOOR_ROW",
                      "minimum_piece_gap_m":0.02,"supported_docks":[1,7],"receiving_capacity_pieces":1,"b2_capacity_pieces":1}}


def admit_routes(inputs, p0):
    _, geometry, paths, _ = p0
    all_slots=[s for s in geometry["slots"] if s["valid"]]
    require(len(all_slots)==90 and all(s["bay"] in paths["bays"] for s in all_slots), "P0_SLOT_COVERAGE")
    return preflight_dual(inputs["equipment_fixture"], p0,
                          additional_pieces=[{"slot":s["slot_id"]} for s in all_slots])

