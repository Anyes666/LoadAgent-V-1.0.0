"""按到货批归集连续经营基准的仓内配方需求。只返回汇总数据。"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field


DAY_S = 86_400
WINDOW_S = 14_400
HORIZONS = (1, 7, 14, 30)
STAGES = ("inbound", "assessment", "handoff", "preparation")
PEOPLE = frozenset("REVIEW TECH INSPECTOR PORTER EXPERT ISOTECH HAND CARRIER".split())
STATIONS = frozenset("RECV RETURNBAY STAGE BENCH TABLE CELL DOCK YARD PARK GATE".split())
EQUIPMENT = frozenset(
    "RFID BELT DWS MAG ARM LIFT WRAP PAD AGV GANTRY RIG SHUTTLE FORK MOVER "
    "ISOMOVER GAUGE PACKBOT LID CARTON DOLLY HOIST".split()
)
OPERATIONS = frozenset(
    "UNLOAD SCAN REVIEW PUT EXAM REPACK REJOIN HANDOFF FEEDIN ADMIT DWS FEED "
    "CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN FORM_FIX "
    "FORM_PICK FORM_SETUP FORM_TRANSFER GAUGE BUILD BIND DOLLY".split()
)
PALLET_BLOCK = frozenset("AGV ARM BELT CELL DWS GANTRY LIFT MAG PAD WRAP".split())


def _require(condition, label):
    if not condition:
        raise ValueError(label)


def _natural(value):
    return type(value) is int and value >= 0


@dataclass
class _Demand:
    bases: Counter = field(default_factory=Counter)
    occurrences: Counter = field(default_factory=Counter)
    step_seconds: Counter = field(default_factory=Counter)
    assignments: Counter = field(default_factory=Counter)
    direct: Counter = field(default_factory=Counter)
    held: Counter = field(default_factory=Counter)

    def add(self, other, count=1):
        for name in ("bases", "occurrences", "step_seconds", "assignments", "direct", "held"):
            getattr(self, name).update({key: value*count for key, value in getattr(other, name).items()})


def _recipe(row, pools):
    zone = row["zone"]
    _require(zone in ("IN", "WAIT", "ISO") and type(row["send"]) is bool, "模板分区或发运标志无效")
    _require(_natural(row["pieces"]) and _natural(row["intakeN"]), "模板作业基数无效")
    _require(len(row["steps"]) == len(row["blocks"]) == len(STAGES), "模板须含四段基准配方")
    job = _Demand()
    job.bases.update(tickets=1, pieces=row["pieces"], unload_batches=row["intakeN"],
                     prep_eligible_tickets=int(row["send"]), zone_in=int(zone == "IN"),
                     zone_wait=int(zone == "WAIT"), zone_iso=int(zone == "ISO"))
    if row["send"]:
        job.bases["prep_units"] = len(row["units"])
        _require(row["kind"] in ("AUTO", "FORM", "NEW"), "备货途径无效")
        job.bases["prep_" + row["kind"].lower() + "_tickets"] = 1
        job.bases["prep_" + row["kind"].lower() + "_units"] = len(row["units"])
    pallets = row["stock"].get("PALLET", 0)
    _require(_natural(pallets) and (not pallets or row["send"]), "托盘补给基数无效")
    job.bases["prep_pallets"] = pallets
    for stage, steps, (duration, block_roles) in zip(STAGES, row["steps"], row["blocks"], strict=True):
        resources = set()
        step_duration = 0
        for activity in steps:
            op, seconds, roles = activity["op"], activity["seconds"], set(activity["resources"])
            _require(op in OPERATIONS and _natural(seconds) and seconds > 0 and roles and roles <= pools.keys(),
                     "配方工序、工时或资源无效")
            operation = (stage, zone, op)
            job.occurrences[operation] += 1
            job.step_seconds[operation] += seconds
            step_duration += seconds
            resources.update(roles)
            for role in roles:
                job.assignments[(*operation, role)] += seconds
                job.direct[stage, role] += seconds
        _require(step_duration == duration and resources == set(block_roles)
                 and len(resources) == len(block_roles), "分段时长或联锁资源与配方不一致")
        for role in resources:
            job.held[stage, role] += duration
    if row["send"]:
        _require("STAGE" in pools, "发运备货资源缺失")
        job.held["staging_reservation", "STAGE"] += row["blocks"][2][0] + row["blocks"][3][0]
    if pallets:
        _require(set(row["blocks"][3][1]) == PALLET_BLOCK, "托盘补给的整段资源与基准不一致")
    return job


def _resource_type(role):
    if role in PEOPLE:
        return "manual_role"
    if role in STATIONS:
        return "station"
    return "equipment"


def _hours(seconds):
    return round(seconds / 3600, 4)


def _resource_load(direct, held, count, seconds):
    # 同一角色的资源秒可加。不同角色并行时，角色秒不能解读为工序历时。
    return dict(direct_s=direct, held_s=held, non_direct_hold_s=held-direct,
                direct_h=_hours(direct), held_h=_hours(held), non_direct_hold_h=_hours(held-direct),
                direct_min_parallel=(direct+seconds-1)//seconds,
                held_min_parallel=(held+seconds-1)//seconds,
                direct_pressure=round(direct/(count*seconds), 4) if count else None,
                held_pressure=round(held/(count*seconds), 4) if count else None)


def _summary(job, seconds, pools, *, detail=False):
    direct, held = Counter(), Counter()
    for (_, role), n in job.direct.items():
        direct[role] += n
    for (_, role), n in job.held.items():
        held[role] += n
    resources = {role: _resource_load(direct[role], held[role], pools[role], seconds)
                 for role in sorted(held)}
    totals = defaultdict(Counter)
    for role in resources:
        label = _resource_type(role)
        totals[label].update(direct_s=direct[role], held_s=held[role],
                             non_direct_hold_s=held[role]-direct[role])
    operations = {}
    roles_by_operation = defaultdict(set)
    for stage, zone, op, role in job.assignments:
        roles_by_operation[stage, zone, op].add(role)
    operation_modes = defaultdict(Counter)
    for (stage, zone, op), n in sorted(job.occurrences.items()):
        key = f"{stage}/{zone}/{op}" if detail else op
        group = operations.setdefault(key, dict(occurrences=0, serial_recipe_s=0))
        op_seconds = job.step_seconds[stage, zone, op]
        group["occurrences"] += n
        group["serial_recipe_s"] += op_seconds
        roles = roles_by_operation[stage, zone, op]
        if roles & PEOPLE:
            mode = "manual_with_equipment" if roles & EQUIPMENT else "manual_without_equipment"
        else:
            mode = "equipment_without_staff_role" if roles & EQUIPMENT else "station_only"
        operation_modes[mode].update(occurrences=n, serial_recipe_s=op_seconds)
    result = dict(window_s=seconds, bases=dict(job.bases), resources=resources,
                  totals_by_resource_type=dict(totals), operations=operations,
                  operation_modes=dict(operation_modes))
    if detail:
        result["resource_by_stage"] = {
            stage: {role: _resource_load(job.direct[stage, role], s, pools[role], seconds)
                    for (name, role), s in sorted(job.held.items()) if name == stage}
            for stage in (*STAGES, "staging_reservation")
        }
        for (stage, zone, op, role), n in job.assignments.items():
            group = operations[f"{stage}/{zone}/{op}"]
            group.setdefault("direct_resource_s", {})[role] = n
    return result


def _peak_same_window(periods, pools, window_s):
    peak = {}
    for role in sorted(pools):
        available = [p["resources"][role] for p in periods if role in p["resources"]]
        if available:
            peak[role] = _resource_load(max(r["direct_s"] for r in available),
                                        max(r["held_s"] for r in available),
                                        pools[role], window_s)
            # 人工直接量峰值和整段持有峰值可能来自不同日期，不能相减。
            del peak[role]["non_direct_hold_s"], peak[role]["non_direct_hold_h"]
    return peak


def diagnose(templates, stream, pools):
    """按模拟日及固定四小时窗口归集。输入中的身份键仅用于内存连接。"""
    _require(pools.keys() <= PEOPLE | EQUIPMENT | STATIONS and all(map(_natural, pools.values())),
             "资源池含未登记资源或容量无效")
    recipes = {}
    for row in templates:
        _require(row["id"] not in recipes, "模板身份键重复")
        recipes[row["id"]] = _recipe(row, pools)
    _require(bool(recipes) and bool(stream), "缺少模板或到货")
    windows = defaultdict(Counter)
    days = 0
    for row in stream:
        arrival, day = row["arrival_s"], row["day"]
        _require(_natural(arrival) and _natural(day) and day == arrival // DAY_S
                 and row["base"] in recipes and day < max(HORIZONS), "到货时钟或模板关联无效")
        windows[arrival // WINDOW_S][row["base"]] += 1
        days = max(days, day+1)
    horizon_results, daily = {}, []
    cumulative = _Demand()
    for day in range(days):
        periods = []
        daily_job = _Demand()
        slots_per_day = DAY_S // WINDOW_S
        for slot in range(slots_per_day):
            period_job = _Demand()
            for key, count in windows[day * slots_per_day + slot].items():
                period_job.add(recipes[key], count)
            daily_job.add(period_job)
            periods.append(dict(start_hour=slot*WINDOW_S//3600, end_hour=(slot+1)*WINDOW_S//3600,
                                **_summary(period_job, WINDOW_S, pools)))
        daily.append(dict(day=day+1, windows=periods, **_summary(daily_job, DAY_S, pools)))
        cumulative.add(daily_job)
        if day+1 in HORIZONS:
            report = _summary(cumulative, (day+1)*DAY_S, pools, detail=True)
            report["use"] = "development" if day < 7 else "report_only"
            pallets = cumulative.bases["prep_pallets"]
            extras = max(0, pallets-1)//8 * 14
            report["unallocated_magazine_s"] = dict(MAG_direct_s=extras,
                added_hold_s_per_role={role: extras for role in sorted(PALLET_BLOCK | {"STAGE"})})
            report["peak_day"] = _peak_same_window(daily, pools, DAY_S)
            report["peak_four_hour_window"] = _peak_same_window(
                [p for d in daily for p in d["windows"]], pools, WINDOW_S)
            horizon_results[str(day+1)] = report
    return dict(template_count=len(recipes), arrival_count=len(stream), days_available=days,
                pools={role: dict(configured_parallel=n, resource_type=_resource_type(role))
                       for role, n in sorted(pools.items())},
                days=daily, horizons=horizon_results, methodology={
                    "cohort": "首日为既有首日样本及估计到货时刻。后续为基准有放回合成。开发仅用首日和7天，14/30天仅报告。",
                    "clock": "北京时间，相对日0-24时按四小时分窗。整票所有作业全部归到其到货窗，不按服务发生时切割。",
                    "bases": "配方步计数按步实例计。卸货另报批次，备货另报可发票、装具单元及托盘。",
                    "direct": "直接秒取名列于工序配方的资源；人工岗位与设备可同时参与，设施/工位另列。配方无人工岗位的设备步只表示模型设定，不证明现实无人运行。",
                    "held": "基准每段同时占用全部所需资源。间接持有是整段减直接。STAGE仅算交接和制备的最低占位，未加排队。",
                    "capacity": "资源需求秒除配置数和全窗秒为压力，可超过1。并发下界向上取整：前提为此批在对应窗内完成且资源全时可用。未计依赖、先后顺序、停机、轮班、重叠排队与码头共用，不能作为排班推荐或实际利用率。",
                    "utilization": "实际或回放利用率须分配到资源实例，用窗内观察到的服务秒或占用秒除以实际可用资源秒，并分别报告两种分子。",
                    "peaks": "当天/当窗到货批中的直接与持有峰值分别提取，可能来自不同日或时窗。",
                    "magazine": "按窗汇总均为静态配方。各累计前缀单列完成本批时按每8托14秒推导的补给，不分摊到日或四小时窗。",
                    "dock_exclusion": "车辆门岗、停车、月台、场内调车、装车与出门均按车次计量，应另用调度结果核对。月台独有GATE/PARK/DOCK/YARD/FORK/INSPECTOR容量只列配置。DOLLY/AGV/SHUTTLE的月台用量不并入备货。",
                    "external_exclusion": "HANDOFF是库内移交，外部专项评估及承运未计。HAND工位为人工岗位，不表示外移去向容量。",
                })
