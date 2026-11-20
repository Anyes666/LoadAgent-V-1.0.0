"""Seal and jointly validate compact simulation facts; never run a solver."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import shutil
import time

from src.loadagent.infrastructure.persistence.enterprise_simulation import readonly
from src.loadagent.exports.precompute_archive import canonical, write


def validate_database(path, plan, *, cancelled=None):
    from src.loadagent.application.simulation.enterprise_simulation import validate
    from src.loadagent.application.realtime.calendar_plan import timestamp
    from src.loadagent.domain.simulation_capacity import grid_capacity

    rows, summary = validate(plan, plan["start"], plan["end"])
    profile = plan["profile"]
    lower, upper = timestamp(plan["start"]).timestamp(), timestamp(plan["end"]).timestamp()
    capacity = grid_capacity(
        profile["box_mm"], profile["inner_mm"], profile["unit_grams"], profile["payload_grams"]
    )["capacity"]

    def check_cancel():
        if cancelled and cancelled():
            from src.loadagent.application.simulation.precompute_driver import ComputationCancelled

            raise ComputationCancelled("企业归档校验取消，未发布")

    check_cancel()
    with readonly(Path(path)) as db:
        if (
            db.execute("PRAGMA user_version").fetchone()[0] != 1
            or db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        ):
            raise ValueError("企业仿真数据库格式或完整性错误")
        saved = db.execute(
            "SELECT id,at_text,quantity,lane,source_key,at FROM orders ORDER BY at,source_key"
        )
        for index, (expected, actual) in enumerate(zip(rows, saved), 1):
            if list(actual[:5]) != expected or actual[5] != timestamp(expected[1]).timestamp():
                raise ValueError("归档逐票输入与原计划不一致")
            if index % 4096 == 0:
                check_cancel()
        if db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] != len(rows):
            raise ValueError("企业归档漏票或包含额外订单")
        bad = db.execute("""SELECT COUNT(*) FROM allocations a
            LEFT JOIN orders o ON a.order_id=o.id LEFT JOIN loads l ON a.load_id=l.id
            LEFT JOIN vehicles v ON l.vehicle_id=v.id
            WHERE o.id IS NULL OR l.id IS NULL OR v.id IS NULL OR o.quantity IS NULL
            OR a.quantity<=0 OR a.first_piece<0 OR a.first_cell<0 OR a.first_piece+a.quantity>o.quantity
            OR a.first_cell+a.quantity>l.quantity OR o.at>l.start OR v.arrived_at>l.start
            OR o.lane!=l.lane OR v.lane!=l.lane""").fetchone()[0]
        if bad:
            raise ValueError("企业归档分配重复、超量、跨线路或使用未来输入")
        if plan.get("order_transport_policy") == "WHOLE_ORDER_SAME_VEHICLE_V1":
            split = db.execute("""SELECT a.order_id FROM allocations a JOIN orders o ON o.id=a.order_id
                GROUP BY a.order_id HAVING COUNT(*)<>1 OR MIN(a.first_piece)<>0
                OR SUM(a.quantity)<>MAX(o.quantity) LIMIT 1""").fetchone()
            if split:
                raise ValueError("企业归档整票同车约束被违反")
        previous_id, last_end = None, 0
        for oid, first, count in db.execute(
            "SELECT order_id,first_piece,quantity FROM allocations ORDER BY order_id,first_piece"
        ):
            if oid != previous_id:
                previous_id, last_end = oid, 0
            if first != last_end:
                raise ValueError("企业归档箱序号分配存在重叠或缺口")
            last_end = first + count
        previous_id, last_end = None, 0
        cell_totals = {}
        for lid, first, count in db.execute(
            "SELECT load_id,first_cell,quantity FROM allocations ORDER BY load_id,first_cell"
        ):
            if lid != previous_id:
                previous_id, last_end = lid, 0
            if first != last_end:
                raise ValueError("企业归档网格位置重复或缺口")
            last_end = first + count
            cell_totals[lid] = last_end
        expected_vehicles = []
        slot, at = 0, lower
        while at <= upper:
            expected_vehicles.extend(
                (f"SIM-TRUCK-{slot:04d}-{i:03d}", lane, at)
                for i, lane in enumerate(plan["lane_catalog"], 1)
            )
            slot += 1
            at = lower + slot * profile["supply_seconds"]
        actual_vehicles = db.execute(
            "SELECT id,lane,arrived_at FROM vehicles ORDER BY arrived_at,id"
        ).fetchall()
        if actual_vehicles != expected_vehicles:
            raise ValueError("归档模拟车池与声明的固定供车节奏不一致")
        loads = db.execute(
            "SELECT id,start,loaded_at,departed_at,quantity,lane FROM loads ORDER BY start,id"
        ).fetchall()
        bay_release = defaultdict(lambda: lower)
        for lid, begin, loaded, departed, quantity, lane in loads:
            if (
                not lower <= begin <= upper
                or not 0 < quantity <= capacity
                or cell_totals.get(lid) != quantity
                or loaded != begin + quantity * profile["load_seconds"]
                or departed != loaded + profile["departure_seconds"]
                or begin < bay_release[lane]
            ):
                raise ValueError("企业归档容量、装卸时间或装卸位约束不一致")
            bay_release[lane] = departed
        # Independent full-prefix conservation check: source arrivals and saved
        # load intervals, rather than trusting the engine's running counters.
        source = [(timestamp(row[1]).timestamp(), row[2]) for row in rows]
        si = li = arrived = assigned = departed = missing = 0
        active = {}
        count = 0
        previous_at = lower - 1
        for obs in db.execute("SELECT * FROM observations ORDER BY seq"):
            seq, at, text, *facts = obs
            if (
                seq != count + 1
                or not previous_at < at <= upper
                or timestamp(text).timestamp() != at
            ):
                raise ValueError("企业归档观察时间或序号不连续")
            if count == 0 and at != lower:
                raise ValueError("企业归档缺观察起点")
            while si < len(source) and source[si][0] <= at:
                arrived += source[si][1] or 0
                missing += source[si][1] is None
                si += 1
            while li < len(loads) and loads[li][1] <= at:
                job = loads[li]
                active[job[0]] = job
                assigned += job[4]
                li += 1
            for lid, job in list(active.items()):
                if job[3] <= at:
                    departed += job[4]
                    del active[lid]
            loaded = departed + sum(
                min(j[4], max(0, int((at - j[1]) // profile["load_seconds"])))
                for j in active.values()
            )
            expected = [
                arrived,
                arrived - assigned,
                assigned - loaded,
                loaded - departed,
                departed,
                si,
                missing,
            ]
            if facts != expected or min(facts) < 0:
                raise ValueError("企业归档观察点与独立来源前缀数量不一致")
            count += 1
            previous_at = at
            if count % 1024 == 0:
                check_cancel()
        if previous_at != upper or si != len(rows):
            raise ValueError("企业归档没有保存完整终点或全部源订单")
    return {
        "summary": summary,
        "observations": count,
        "loads": len(loads),
        "vehicles": len(expected_vehicles),
    }


def finalize(trace, directory, *, metadata, input_plan, cancelled=None):
    from src.loadagent.application.simulation.enterprise_simulation import REPLAY, identity

    begin = time.perf_counter()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    if cancelled and cancelled():
        raise ValueError("企业归档已取消，未发布")
    shutil.copyfile(trace["database"], directory / "simulation.sqlite3")
    write(directory / "input-plan.json", input_plan)
    checked = validate_database(directory / "simulation.sqlite3", input_plan, cancelled=cancelled)
    manifest = {
        "contract": REPLAY,
        "run_id": trace["run_id"],
        "start": trace["start"],
        "end": trace["end"],
        "input_fingerprint": identity(input_plan),
        "grid": trace["grid"],
        **checked,
        "physical_execution_allowed": False,
        "scope": "UNIFORM_CARTON_CAPACITY_AND_OPERATIONS_SIMULATION",
        "metadata": metadata,
        "files": {
            name: sha256((directory / name).read_bytes()).hexdigest()
            for name in ("simulation.sqlite3", "input-plan.json")
        },
    }
    write(directory / "manifest.json", manifest)
    total = sum(p.stat().st_size for p in directory.iterdir() if p.is_file())
    elapsed = time.perf_counter() - begin
    if total > 64 * 1024**2 or elapsed > 5:
        raise ValueError("企业仿真归档超过64MiB或5秒预算，未发布")
    return {
        "archive_validate_seconds": elapsed,
        "archive_bytes": total,
        "manifest_fingerprint": sha256((directory / "manifest.json").read_bytes()).hexdigest(),
        "cutoff_seq": checked["observations"],
        "geometry_versions": 1,
        "terminal_counts": trace["terminal_counts"],
    }
