"""Bounded read-only queries over the selected saved enterprise prefix."""

from hashlib import sha256
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src.loadagent.application.realtime.calendar_plan import timestamp
from src.loadagent.domain.simulation_capacity import grid_position
from src.loadagent.infrastructure.persistence.enterprise_simulation import readonly
from src.loadagent.exports.enterprise_simulation_archive import validate_database
from .enterprise_simulation import REPLAY, identity


class EnterpriseReplayReader:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.manifest = json.loads((self.directory / "manifest.json").read_text("utf-8"))
        if self.manifest.get("contract") != REPLAY:
            raise ValueError("企业回放合同版本不支持")
        if set(self.manifest["files"]) != {"simulation.sqlite3", "input-plan.json"}:
            raise ValueError("企业回放文件清单错误")
        for name, digest in self.manifest["files"].items():
            if sha256((self.directory / name).read_bytes()).hexdigest() != digest:
                raise ValueError("企业回放文件校验不匹配")
        self.plan = json.loads((self.directory / "input-plan.json").read_text("utf-8"))
        if (
            identity(self.plan) != self.manifest["input_fingerprint"]
            or self.plan["start"] != self.manifest["start"]
            or self.plan["end"] != self.manifest["end"]
        ):
            raise ValueError("企业回放输入身份或窗口不匹配")
        checked = validate_database(self.directory / "simulation.sqlite3", self.plan)
        if any(checked[key] != self.manifest[key] for key in checked):
            raise ValueError("企业回放登记与完整事实不匹配")
        # validate_database rejects unsupported profiles. Interpret this archive
        # with its own validated parameters, never mutable runtime defaults.
        self.profile = self.plan["profile"]
        self._signatures = self._signatures_now()

    def _signatures_now(self):
        paths = [
            self.directory / name
            for name in ("manifest.json", "input-plan.json", "simulation.sqlite3")
        ]
        if any(
            (self.directory / ("simulation.sqlite3" + suffix)).exists()
            for suffix in ("-wal", "-journal")
        ):
            raise ValueError("已发布企业归档出现活跃写入，读取阻断")
        return [(p.stat().st_size, p.stat().st_mtime_ns, p.stat().st_ctime_ns) for p in paths]

    def _unchanged(self):
        if self._signatures_now() != self._signatures:
            raise ValueError("企业归档在校验后改变，读取阻断")

    def index(self, *, artifact_fingerprint):
        self._unchanged()
        return {
            "contract": REPLAY,
            "run_id": self.manifest["run_id"],
            "artifact_fingerprint": artifact_fingerprint,
            "start": self.plan["start"],
            "end": self.plan["end"],
            "summary": self.manifest["summary"],
            "observations": self.manifest["observations"],
            "profile": dict(self.profile),
            "grid": self.manifest["grid"],
            "lane_catalog": self.plan["lane_catalog"],
            "input_fingerprint": self.manifest["input_fingerprint"],
            "reference_sha256": self.plan["reference_sha256"],
            "rows_sha256": self.plan["rows_sha256"],
            "historical_start": self.plan["historical_start"],
            "method": "UNIFORM_CARTON_CAPACITY_AND_OPERATIONS_SIMULATION",
            "physical_execution_allowed": False,
        }

    def transport(self, **kwargs):
        raise ValueError("企业整批回放请使用有界索引和指定时刻，不传输完整帧列表")

    def segment(self, **kwargs):
        raise ValueError("企业整批回放使用指定时刻查询，不使用小样例帧段合同")

    def at(self, at, *, request_id=0, lane=None, vehicle_id=None, page=0, warehouse=False):
        self._unchanged()
        instant = timestamp(at).timestamp()
        if (
            not timestamp(self.plan["start"]).timestamp()
            <= instant
            <= timestamp(self.plan["end"]).timestamp()
        ):
            raise ValueError("企业回放时刻越界")
        if (
            type(page) is not int
            or not 0 <= page <= 1000
            or lane
            and lane not in self.plan["lane_catalog"]
        ):
            raise ValueError("企业回放筛选条件无效")
        with readonly(self.directory / "simulation.sqlite3") as db:
            db.row_factory = __import__("sqlite3").Row
            observation = dict(
                db.execute(
                    "SELECT * FROM observations WHERE at<=? ORDER BY at DESC LIMIT 1", (instant,)
                ).fetchone()
            )
            instant = observation["at"]
            following = db.execute(
                "SELECT at_text FROM observations WHERE seq=?", (observation["seq"] + 1,)
            ).fetchone()
            route_rows = {
                row["lane"]: dict(row)
                for row in db.execute(
                    "SELECT lane,COUNT(*) orders,COALESCE(SUM(quantity),0) arrived,SUM(quantity IS NULL) quarantined_orders FROM orders WHERE at<=? GROUP BY lane",
                    (instant,),
                )
            }
            for row in db.execute(
                "SELECT lane,SUM(quantity) assigned,"
                "SUM(CASE WHEN departed_at<=? THEN quantity ELSE 0 END) departed,"
                "SUM(MIN(quantity,CAST((?-start)/? AS INTEGER))) loaded_total "
                "FROM loads WHERE start<=? GROUP BY lane",
                (instant, instant, self.profile["load_seconds"], instant),
            ):
                route_rows[row["lane"]].update(assigned=row["assigned"], departed=row["departed"])
                route_rows[row["lane"]]["loaded_total"] = row["loaded_total"]
            for route in route_rows.values():
                route["assigned"] = route.get("assigned", 0)
                route["departed"] = route.get("departed", 0)
                route["pending"] = route["arrived"] - route["assigned"]
                route["loading"] = route["assigned"] - route.get("loaded_total", 0)
                route["loaded"] = route.get("loaded_total", 0) - route["departed"]
                route["arrived_orders"] = route["orders"]
            count_keys = (
                "arrived",
                "pending",
                "loading",
                "loaded",
                "departed",
                "arrived_orders",
                "quarantined_orders",
            )
            whole_counts = {key: sum(row[key] for row in route_rows.values()) for key in count_keys}
            if any(whole_counts[key] != observation[key] for key in count_keys):
                raise ValueError("范围统计与保存观察点不一致")
            selected_routes = (
                ([route_rows[lane]] if lane in route_rows else []) if lane else route_rows.values()
            )
            scoped_counts = {key: sum(row[key] for row in selected_routes) for key in count_keys}
            scoped_counts.update({key: observation[key] for key in ("seq", "at", "at_text")})
            clause = " AND v.lane=?" if lane else ""
            params = [instant, instant] + ([lane] if lane else [])
            vehicles = [
                dict(row)
                for row in db.execute(
                    "SELECT v.id,v.lane,v.arrived_at,l.id load_id,l.start,l.loaded_at,l.departed_at,l.quantity FROM vehicles v LEFT JOIN loads l ON v.id=l.vehicle_id AND l.start<=? WHERE v.arrived_at<=?"
                    + clause
                    + " ORDER BY (l.id IS NULL),COALESCE(l.start,v.arrived_at) DESC,v.id LIMIT 100 OFFSET ?",
                    [*params, page * 100],
                )
            ]
            total = db.execute(
                "SELECT COUNT(*) FROM vehicles v WHERE v.arrived_at<=?" + clause,
                [instant] + ([lane] if lane else []),
            ).fetchone()[0]
            for v in vehicles:
                v["state"] = (
                    "AVAILABLE"
                    if v["start"] is None
                    else "DISPATCHED"
                    if v["departed_at"] <= instant
                    else "LOADED"
                    if v["loaded_at"] <= instant
                    else "LOADING"
                )
                v["loaded_quantity"] = self._loaded_quantity(v, instant)
                v["loading_started_at"] = self._start_text(v)
            detail = None
            if vehicle_id:
                vehicle = db.execute(
                    "SELECT v.id,v.lane,v.arrived_at,l.id load_id,l.start,l.loaded_at,l.departed_at,l.quantity FROM vehicles v LEFT JOIN loads l ON v.id=l.vehicle_id AND l.start<=? WHERE v.id=? AND v.arrived_at<=?",
                    (instant, vehicle_id, instant),
                ).fetchone()
                if vehicle is None:
                    raise ValueError("该车不属于所选运行已到场前缀")
                detail = dict(vehicle)
                if lane and detail["lane"] != lane:
                    raise ValueError("车辆不属于所选线路范围")
                detail["state"] = (
                    "AVAILABLE"
                    if detail["start"] is None
                    else "DISPATCHED"
                    if detail["departed_at"] <= instant
                    else "LOADED"
                    if detail["loaded_at"] <= instant
                    else "LOADING"
                )
                detail["loaded_quantity"] = self._loaded_quantity(detail, instant)
                detail["loading_started_at"] = self._start_text(detail)
                detail["allocations"] = [
                    dict(row)
                    for row in db.execute(
                        "SELECT order_id,first_piece,quantity,first_cell FROM allocations WHERE load_id=? ORDER BY first_cell",
                        (detail["load_id"],),
                    )
                ]
                detail["grid"] = self.manifest["grid"]
                detail["positions_mm"] = [
                    grid_position(i, detail["grid"]) for i in range(detail["loaded_quantity"])
                ]
                detail["plan_positions_mm"] = [
                    grid_position(i, detail["grid"]) for i in range(detail["quantity"] or 0)
                ]
            warehouse_payload = None
            if warehouse:
                # Keep archived route identities; presentation must not invent destinations.
                lane_labels = {name: name for name in self.plan["lane_catalog"]}
                order_rows = [
                    dict(row)
                    for row in db.execute(
                        "SELECT id,lane,quantity FROM orders WHERE at<=? AND quantity IS NOT NULL"
                        + (" AND lane=?" if lane else "")
                        + " ORDER BY at,id",
                        [instant] + ([lane] if lane else []),
                    )
                ]
                all_rows = [
                    dict(row)
                    for row in db.execute(
                        "SELECT v.id,v.lane,v.arrived_at,l.id load_id,l.start,l.loaded_at,l.departed_at,l.quantity "
                        "FROM vehicles v LEFT JOIN loads l ON v.id=l.vehicle_id AND l.start<=? "
                        "WHERE v.arrived_at<=?" + clause + " ORDER BY v.arrived_at,v.id",
                        [instant, instant] + ([lane] if lane else []),
                    )
                ]
                for item in all_rows:
                    item["state"] = (
                        "DISPATCHED"
                        if item["start"] is not None and item["departed_at"] <= instant
                        else "LOADED"
                        if item["start"] is not None and item["loaded_at"] <= instant
                        else "LOADING"
                        if item["start"] is not None
                        else "WAITING"
                    )
                    item["loaded_quantity"] = self._loaded_quantity(item, instant)
                    item["loading_started_at"] = self._start_text(item)
                    item["arrived_at_text"] = datetime.fromtimestamp(
                        item["arrived_at"], timezone(timedelta(hours=8))
                    ).isoformat()
                    item["departed_at_text"] = (
                        datetime.fromtimestamp(
                            item["departed_at"], timezone(timedelta(hours=8))
                        ).isoformat()
                        if item["departed_at"] is not None
                        else None
                    )
                    item["lane_label"] = lane_labels[item["lane"]]
                    item["allocations"] = (
                        [
                            dict(row)
                            for row in db.execute(
                                "SELECT order_id,first_piece,quantity,first_cell FROM allocations "
                                "WHERE load_id=? ORDER BY first_cell",
                                (item["load_id"],),
                            )
                        ]
                        if item["load_id"]
                        else []
                    )
                warehouse_payload = {
                    "grid": self.manifest["grid"],
                    "lane_labels": lane_labels,
                    "lane_catalog": [lane] if lane else self.plan["lane_catalog"],
                    "orders": [
                        {
                            "id": row["id"],
                            "lane": row["lane"],
                            "lane_label": lane_labels[row["lane"]],
                            "quantity": row["quantity"],
                        }
                        for row in order_rows
                    ],
                    "vehicles": all_rows,
                }
            quarantined = [
                dict(row)
                for row in db.execute(
                    "SELECT id,at_text,lane FROM orders WHERE quantity IS NULL AND at<=? ORDER BY at LIMIT 100",
                    (instant,),
                )
            ]
        self._unchanged()
        return {
            "contract": REPLAY,
            "run_id": self.manifest["run_id"],
            "request_id": request_id,
            "next_at": following[0] if following else None,
            "observation": observation,
            "routes": list(route_rows.values()),
            "vehicles": vehicles,
            "scope": {"kind": "LANE" if lane else "RUN", "lane": lane or None},
            "scoped_counts": scoped_counts,
            "vehicle_total": total,
            "vehicle_page": page,
            "vehicle_page_size": 100,
            "quarantined": quarantined,
            "vehicle_detail": detail,
            "warehouse": warehouse_payload,
            "physical_execution_allowed": False,
        }

    def _loaded_quantity(self, vehicle, instant):
        if vehicle["start"] is None:
            return 0
        return min(
            vehicle["quantity"],
            max(0, int((instant - vehicle["start"]) // self.profile["load_seconds"])),
        )

    @staticmethod
    def _start_text(vehicle):
        return (
            datetime.fromtimestamp(vehicle["start"], timezone(timedelta(hours=8))).isoformat()
            if vehicle["start"] is not None
            else None
        )
