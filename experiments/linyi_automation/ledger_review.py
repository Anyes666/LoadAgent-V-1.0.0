"""Independent business-ledger review of the fixed LY-AUTO-2 teaching shift.

No scheduler is imported. Durations, ownership, stocks, waits and ticket outcomes
are reconstructed from the declared business contract and actual event records.
Checks are explicit exceptions and remain active under ``python -O``.
"""
from collections import Counter, defaultdict
import re

from .accounting import overdue, summarize
from .fixture import validate


def need(value, message):
    if not value:
        raise ValueError(message)


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _interval(key, step, left, right, waits, consumed):
    cursor = left
    selected = [(i, w) for i, w in enumerate(waits)
                if w[0] == key and w[1] == step and left <= w[2] < right]
    for pos, row in sorted(selected, key=lambda p: p[1][2]):
        need(row[2] == cursor and row[3] <= right and pos not in consumed,
             f"等待交叠或断档 {key} {step} {left}:{right}")
        cursor = row[3]
        consumed.add(pos)
    need(cursor == right, f"未解释等待 {key} {step} {cursor}:{right}")


def timeline(scene, ledger, case):
    lots = {u["id"]: u for u in scene["lots"]}
    trips = {t["id"]: (i, t) for i, t in enumerate(scene["trips"])}
    owners = {**{k: u["trip"] for k, u in lots.items()},
              **{k: i for k, (i, _) in trips.items()}}
    sec = scene["sec"]
    grouped = defaultdict(list)
    waits = ledger["waits"]
    for row in ledger["ops"]:
        need(isinstance(row, list) and len(row) == 8, "工序字段数量")
        k, step, begin, end, tools, slot, trip, tag = row
        need(k in owners and _integer(slot) and _integer(trip) and owners[k] == trip and _integer(begin) and _integer(end)
             and 0 <= begin <= end <= ledger["ends"], "工序主体、时段或车次")
        need(isinstance(step, str) and isinstance(tools, str) and isinstance(tag, str), "工序字段类型")
        if k in lots:
            need(slot == -1 if step in ("REGISTER", "ADMIT") else 0 <= slot < scene["geom"]["sortLimit"],
                 "货物分选位编号")
        else:
            need(slot == -1, "车辆不应占分选编号")
        grouped[k].append(row)
    for row in waits:
        need(isinstance(row, list) and len(row) == 5, "等待字段数量")
        k, _, begin, end, why = row
        need(k in owners and _integer(begin) and _integer(end) and 0 <= begin < end <= ledger["cut"]
             and isinstance(why, str) and why, "等待主体、边界或原因")
    events = Counter()
    for row in ledger["events"]:
        need(isinstance(row, list) and len(row) == 4, "事件字段数量")
        at, k, label, trip = row
        need(k in owners and _integer(trip) and trip == owners[k] and isinstance(label, str)
             and _integer(at) and 0 <= at <= ledger["ends"],
             "事件主体或时间")
        events[tuple(row)] += 1

    def mark(at, key, label):
        events[at, key, label, owners[key]] -= 1

    used = set()

    def chain(key, start):
        for row in grouped[key]:
            need(row[2] >= start, f"主体重叠 {key}")
            _interval(key, row[1], start, row[2], waits, used)
            start = row[3]
        return start

    index = {(r[0], r[1]): r for r in ledger["ops"]}
    stored = {}
    for k, lot in lots.items():
        chain(k, lot["at"])
        actions = [v[1] for v in grouped[k]]
        need(index[k, "REGISTER"][2:4] == [lot["at"], lot["at"]], "入库扫描时点")
        if lot["order"] == case.get("hold"):
            need(actions == ["REGISTER"], "隔离货进入作业线")
            mark(lot["at"], k, "HOLD_WHOLE_TICKET")
            continue
        expected = ["REGISTER", "ADMIT", "DWS"] + (["REVIEW"] if lot["review"] else []) + ["FEED", "CELL"]
        if not lot["full"]:
            if (k, "SUPPLY") in index:
                expected += ["SUPPLY"]
            expected += ["ISSUE", "ASSEMBLE", "RECYCLE", "FILM"]
        need(actions == expected + ["RELEASE", "CART", "TRANSFER", "RETURN"], f"货物工序顺序 {k}")
        stored[k] = index[k, "TRANSFER"][3]
        mark(stored[k], k, "STAGED")
        durations = {"DWS": 3 + sec["inspect"] + sec["inspectPiece"] * lot["pieces"],
                     "REVIEW": sec["recheck"], "SUPPLY": sec["supply"],
                     "ISSUE": sec["buildBase"], "ASSEMBLE": lot["pieces"] * sec["buildPiece"] + sec["armHome"]}
        for step, duration in durations.items():
            if (k, step) not in index:
                continue
            row = index[k, step]
            need(row[3] - row[2] == duration, f"工序耗时 {k} {step}")
        if lot["review"]:
            mark(index[k, "REVIEW"][3], k, "RECHECKED")
        if not lot["full"]:
            mark(index[k, "RECYCLE"][3], k, "TRAY_RETURNED")
            if "shutdown" in case:
                begin, end = case["shutdown"]
                row = index[k, "ASSEMBLE"]
                need(row[3] <= begin or row[2] >= end, "码托检修窗口内作业")
    need([x[0] for x in ledger["ops"] if x[1] == "ADMIT"] ==
         [x[0] for x in ledger["ops"] if x[1] == "DWS"], "入线与量检先进先出不符")
    need(len(ledger["trips"]) == len(trips), "车辆汇总遗漏")
    for i, (tr, row) in enumerate(zip(scene["trips"], ledger["trips"])):
        need(isinstance(row, list) and len(row) == 12, "车次字段数量")
        k, gate, ready, dock, depart, destination, signed, loaded, state, difference, reported, authorized = row
        need(k == tr["id"] and authorized is False, "车次编号或真实放行标志")
        need(all(_integer(x) for x in row[1:8]), "车次时间字段类型")
        need(all(x is None or _integer(x) for x in (difference, reported)), "毛利字段类型")
        last = chain(k, tr["call"])
        if state in ("BACK", "CHECKIN", "POSITION", "PRESENT", "LOAD", "SECURE"):
            _interval(k, state, last, ledger["cut"], waits, used)
        units = [scene["lots"][p]["id"] for p in tr["units"]]
        assignments = [v for v in grouped[k] if v[1] == "LOAD"]
        need([v[7] for v in assignments] in ([], units) and len(assignments) == loaded,
             "固定整车车单被改配、漏装或部分发运")
        for op in assignments:
            mark(op[3], op[7], "ON_TRUCK")
        if case.get("hold") and any(lots[u]["order"] == case["hold"] for u in units):
            need(state == "PLAN_HOLD" and ready < 0 and not grouped[k], "整票隔离未阻止原车单")
            mark(tr["call"], k, "PLAN_HOLD")
        else:
            need(ready == max(stored[u] for u in units), "齐货时点")
            expected_gate = tr["gate"] + (case["lateBy"] if case.get("lateTruck") == k else 0)
            need(index[k, "BOOK"][2:4] == [tr["call"], tr["confirm"]] and
                 index[k, "TRAVEL_IN"][2:4] == [tr["confirm"], expected_gate], "预约与到场时点")
            if case.get("absent") == k:
                need(state == "NO_SHOW" and gate < 0, "未到车辆误入场")
                mark(expected_gate, k, "NO_VEHICLE")
            else:
                need(gate == expected_gate, "到场汇总时点")
                mark(gate, k, "AT_GATE")
        need(gate >= 0 or dock < 0, "无车靠台")
        expected = [] if state == "PLAN_HOLD" else ["BOOK", "TRAVEL_IN"]
        if gate >= 0 and state != "CHECKIN":
            expected += ["CHECKIN"]
        if dock >= 0:
            need(dock >= max(gate, ready) and dock == index[k, "BACK"][2]
                 and loaded == len(units), "未齐备靠台或中途放行")
            expected += ["BACK", "PREPARE"]
            mark(index[k, "PREPARE"][3], k, "BRIDGE_READY")
            for unit in units:
                block = [v for v in grouped[k] if v[7] == unit and v[1] in ("POSITION", "PRESENT", "LOAD")]
                need([v[1] for v in block] == ["POSITION", "PRESENT", "LOAD"], "先空叉定位再落托与插取")
                mark(block[0][3], k, "FORK_BEHIND")
                mark(block[1][3], k, "PICK_FACE_READY")
                need(block[0][3] <= block[1][2] and block[1][3] <= block[2][2], "叉车与龙门交接顺序")
                expected += ["POSITION", "PRESENT", "LOAD"]
            expected += ["SECURE"]
            locked = case.get("safety") == k
            mark(index[k, "SECURE"][3], k, "SAFETY_HOLD" if locked else "SIM_CHECK_ONLY")
            need(state == ("LOCKED" if locked else "DONE") and locked == (depart < 0), "固定复核拦截")
        else:
            need(depart < 0, "未靠台即离仓")
        if depart >= 0:
            expected += ["EXIT", "ROAD", "STOP_WAIT", "UNLOAD", "RECEIPT"]
            travel = tr["drive"] + (case["extraTransit"] if case.get("delayTrip") == k else 0)
            signed_at = max(destination, tr["appointment"]) + sec["receivingWait"][i] + sec["unloadSetup"] + loaded * sec["unload"] + sec["receipt"]
            need(depart == index[k, "EXIT"][3] and destination == depart + travel == index[k, "ROAD"][3]
                 and signed == signed_at == index[k, "RECEIPT"][3], "运输与到站签收时钟")
            need(index[k, "STOP_WAIT"][3] - index[k, "STOP_WAIT"][2] ==
                 max(0, tr["appointment"] - destination) + sec["receivingWait"][i], "预约收货等待")
            need(index[k, "UNLOAD"][3] - index[k, "UNLOAD"][2] == sec["unloadSetup"] + loaded * sec["unload"], "网点卸车耗时")
            mark(depart, k, "EXITED")
            mark(destination, k, "DESTINATION")
            mark(signed, k, "HANDED_OVER")
        else:
            need(destination == signed == -1, "未发运车辆出现运输签收")
        need([v[1] for v in grouped[k]] == expected, f"车辆流程顺序 {k}")
        for step, value in {"CHECKIN": "gateCheck", "BACK": "back", "PREPARE": "prepare",
                            "SECURE": "secure", "EXIT": "leave", "RECEIPT": "receipt"}.items():
            if (k, step) in index:
                op = index[k, step]
                need(op[3] - op[2] == sec[value], f"车辆作业耗时 {k} {step}")
        money = ((case["billFreight"] - case["billQuote"], case["billReported"])
                 if case.get("billTrip") == k else (None, None))
        need((difference, reported) == money, "未知费用被补全或毛利口径合并")
    need(len(used) == len(waits), "多余等待记录")
    need(not any(events.values()), "事件漏记、重记或归属时间错误")
    need(len(ledger["tickets"]) == len(scene["orders"]), "逐票汇总缺失")
    ids = list(trips)
    for order, row in zip(scene["orders"], ledger["tickets"]):
        need(isinstance(row, list) and len(row) == 9 and all(_integer(x) for x in row[1:6])
             and isinstance(row[6], bool) and (row[7] is None or _integer(row[7])), "逐票字段类型")
        k = order["id"]
        i = ids.index(order["trip"])
        tr = ledger["trips"][i]
        deadline = scene["trips"][i]["deadline"]
        depart, signed = tr[4], tr[6]
        scan = order["scan"] - (case["carrySeconds"] if case.get("carryOrder") == k else 0)
        state = ("HANDED" if signed >= 0 else "ISOLATED" if case.get("hold") == k else
                 {"LOCKED": "SAFETY_HOLD", "NO_SHOW": "NO_VEHICLE"}.get(tr[8], "PENDING"))
        expected = [k, i, scan, depart, signed, deadline,
                    overdue(scan, depart, ledger["cut"], scene["rules"]["timeout"]),
                    max(0, signed - deadline) if signed >= 0 else None, state]
        need(row == expected and isinstance(row[6], bool), "逐票扫描、时限、签收或未完结口径")
    need(ledger["ends"] == max(ledger["cut"], max(v[3] for v in ledger["ops"])), "最终事件截断")
    return index, grouped


def _cover(intervals, left, right, label):
    """The union, rather than summed overlaps, must cover the entire waiting interval."""
    cursor = left
    for begin, end in sorted(intervals):
        if end <= cursor or begin >= right:
            continue
        need(begin <= cursor, f"等待原因断档 {label} {cursor}:{right}")
        cursor = min(right, max(cursor, end))
    need(cursor == right, f"等待原因不成立 {label} {cursor}:{right}")


def resources(scene, ledger, case, by, grouped_ops):
    groups = defaultdict(list)
    stock = Counter()
    cut, geom = ledger["cut"], scene["geom"]
    lots = {u["id"]: u for u in scene["lots"]}
    all_ids = set(lots) | {t["id"] for t in scene["trips"]}
    for row in ledger["holds"]:
        need(isinstance(row, list) and len(row) == 4, "资源字段数量")
        dev, owner, begin, end = row
        need(isinstance(dev, str) and dev and owner in all_ids and _integer(begin) and _integer(end)
             and 0 <= begin < end <= cut, f"资源主体或边界 {dev}")
        groups[dev].append((begin, end, owner))
        stock[dev, owner, begin, end] += 1
    for dev, entries in groups.items():
        end = 0
        for begin, stop, owner in sorted(entries):
            need(begin >= end, f"资源重复占用 {dev} {owner}")
            end = stop

    def use(dev, owner, begin, end):
        if begin == end:
            return
        need(stock[dev, owner, begin, end] == 1, f"资源保留缺失 {dev} {owner} {begin}:{end}")
        stock[dev, owner, begin, end] -= 1

    loaded = {}
    for owner, step, begin, end, tools, _, trip, tag in ledger["ops"]:
        side = scene["trips"][trip]["bay"]
        expected = {"REVIEW": "P1,QA", "SUPPLY": "SUPPLY_RAIL", "ISSUE": "FEEDER",
                    "RECYCLE": "TRAY_LIFT,RETURN_LINE", "FILM": "FILM,LABEL", "ASSEMBLE": "ARM",
                    "TRANSFER": "G" + str(side + 1), "PRESENT": "G" + str(side + 1),
                    "CART": "TRUNK,EAST_X" if side else "TRUNK", "RETURN": "TRUNK,EAST_X" if side else "TRUNK",
                    "PREPARE": "DOCK" + str(side + 1), "SECURE": "P1,DOCK" + str(side + 1)}.get(step, "")
        need(tools == expected, f"工序资源标识 {owner} {step}")
        if tools:
            for dev in tools.split(","):
                use(dev, owner, begin, end)
        if step == "LOAD":
            loaded[tag] = end
    lanes = defaultdict(list)
    for row in ledger["legs"]:
        if row[9] not in ("SCAN_SLOT", "STEP_UP"):
            continue
        k = row[0].split("/")[0]
        lane = (row[6] - geom["feeder"][0]) // geom["feederPitch"][0]
        slot = (geom["feeder"][1] - row[7]) // geom["feederPitch"][1]
        need(k in lots and 0 <= lane < geom["feederLanes"] and 0 <= slot < geom["feederDepth"], "待检排位越界")
        need(row[6] == geom["feeder"][0] + lane * geom["feederPitch"][0] and
             row[7] == geom["feeder"][1] - slot * geom["feederPitch"][1], "待检排位坐标")
        lanes[k].append((row[1], f"Q{lane}.{slot}"))
    quarantine = 0
    for owner, lot in lots.items():
        if case.get("hold") == lot["order"]:
            use("QUARANTINE" + str(quarantine), owner, lot["at"], cut)
            quarantine += 1
            continue
        lane = lanes[owner] + [(by[owner, "ADMIT"][2], None)]
        need(len(lane) > 1 and lane[0][0] == lot["at"], "扫描后未登记待检位置")
        for (begin, q), (end, _) in zip(lane, lane[1:]):
            use(q, owner, begin, end)
        side = scene["trips"][lot["trip"]]["bay"]
        slot = by[owner, "DWS"][5]
        for dev, begin, end in [
            ("I" + owner, by[owner, "ADMIT"][2], by[owner, "DWS"][2]),
            ("DWS", by[owner, "DWS"][2], by[owner, "FEED"][2]),
            ("S" + str(slot), by[owner, "DWS"][2], by[owner, "CELL"][3]),
            ("CELL", by[owner, "CELL"][2], by[owner, "TRANSFER"][2]),
            ("PAD", by[owner, "RELEASE"][2], by[owner, "TRANSFER"][2]),
            ("C" + str(side + 1), by[owner, "CART"][2], by[owner, "RETURN"][3]),
            ("B" + owner, by[owner, "CART"][2], loaded.get(owner, cut))]:
            use(dev, owner, begin, end)
    for tr in scene["trips"]:
        key, side = tr["id"], tr["bay"]
        if (key, "CHECKIN") in by:
            use("Y" + str(side + 1), key, by[key, "CHECKIN"][2], by[key, "BACK"][3] if (key, "BACK") in by else cut)
        if (key, "BACK") in by:
            use("N" + str(side + 6), key, by[key, "BACK"][2], by[key, "EXIT"][3] if (key, "EXIT") in by else cut)
        positions = [v for v in grouped_ops[key] if v[1] == "POSITION"]
        for row in positions:
            lot = lots[row[7]]
            ending = next(v[3] for v in grouped_ops[key] if v[1] == "LOAD" and v[7] == row[7])
            use("LAND" + str(side + 1), key, row[2], ending)
            use("F" + str(side + 1), key, row[2], ending)
            if side == 0 and lot["slot"][1] + geom["forkReach"] + 2600 > geom["main"][1] - 1500:
                use("EAST_X", key, row[2], ending)
    need(not any(stock.values()), "资源账存在额外或重复记录")

    # Resource waits and capacity waits must be supported over their full duration.
    admit_rank = {v[0]: i for i, v in enumerate(v for v in ledger["ops"] if v[1] == "ADMIT")}
    settling = [(v[2], v[3]) for v in ledger["ops"] if v[1] == "ADMIT"]
    settling += [(v[1], v[2]) for v in ledger["legs"] if v[9] == "INDEX"]
    tail = [(by[v[0].split("/")[0], "ADMIT"][2], v[2] + 3)
            for v in ledger["legs"] if v[9] == "MERGE"]
    tail += [(v[1], v[2]) for v in ledger["legs"] if v[9] == "INDEX"]
    entry = [(v[2], v[2] + 4) for v in ledger["ops"] if v[1] == "FEED"]
    settle_by_lane = defaultdict(list)
    for v in ledger["legs"]:
        if v[9] in ("STEP_UP", "SCAN_SLOT"):
            lane = (v[6] - geom["feeder"][0]) // geom["feederPitch"][0]
            settle_by_lane[lane].append((v[1], v[2]))

    def holds_for(pattern):
        return [v for dev, values in groups.items() if pattern(dev) for v in values]

    def full(rows, cap, begin, end, cause):
        need(rows, "空容量等待")
        edges = sorted({begin, end, *(max(begin, p[0]) for p in rows if p[0] < end and p[1] > begin),
                        *(min(end, p[1]) for p in rows if p[0] < end and p[1] > begin)})
        for left, right in zip(edges, edges[1:]):
            if right > left:
                need(sum(a <= left and b >= right for a, b, _ in rows) == cap,
                     f"容量未满却等待 {cause} {left}:{right}")

    for owner, step, begin, end, cause in ledger["waits"]:
        label = f"{owner}/{step}/{cause}"
        if cause in groups:
            _cover([(a, b) for a, b, k in groups[cause] if k != owner], begin, end, label)
        elif cause == "INLET_FULL":
            need(step == "ADMIT", "入口容量等待工序")
            full(holds_for(lambda k: k.startswith("IS")), geom["queueLimit"], begin, end, cause)
        elif cause == "SORT_FULL":
            need(step == "DWS", "分选容量等待工序")
            full(holds_for(lambda k: re.fullmatch(r"S\d+", k)), geom["sortLimit"], begin, end, cause)
        elif cause == "BELT_INDEX":
            need(step == "DWS", "辊床定位等待工序")
            _cover(settling, begin, end, label)
        elif cause == "TAIL_GAP":
            need(step == "ADMIT", "并线间隔等待工序")
            _cover(tail, begin, end, label)
        elif cause == "ENTRY_GAP":
            need(step == "DWS", "量检出口间隔等待工序")
            _cover(entry, begin, end, label)
        elif cause == "INFEED_SETTLE":
            need(step == "ADMIT", "待检定位等待工序")
            spans = [(a, b, dev) for dev, rows in groups.items() if re.fullmatch(r"Q\d+\.\d+", dev)
                     for a, b, k in rows if k == owner and a < end and b > begin]
            need(spans, "定位等待未在待检道")
            supports = []
            for a, b, dev in spans:
                lane = int(dev[1:].split(".")[0])
                supports.extend((max(a, u), min(b, v)) for u, v in settle_by_lane[lane])
            _cover(supports, begin, end, label)
        elif cause == "LANE_FIFO":
            need(step == "ADMIT", "待检先进先出工序")
            _cover([(a, b) for dev, rows in groups.items() if re.fullmatch(r"Q\d+\.[1-9]\d*", dev)
                    for a, b, k in rows if k == owner], begin, end, label)
        elif cause == "RECEIVING_FIFO":
            need(step == "DWS", "量检先进先出工序")
            _cover([(a, b) for dev, rows in groups.items() if dev.startswith("IS")
                    for a, b, k in rows if admit_rank[k] < admit_rank[owner]], begin, end, label)
        elif cause == "AWAIT_FULL_BATCH":
            ready = ledger["trips"][next(i for i, t in enumerate(scene["trips"]) if t["id"] == owner)][2]
            need(step == "BACK" and 0 <= begin < end <= ready, "无缺货却记录车等货")
        elif cause == "MAINTENANCE":
            need(step == "ASSEMBLE" and "shutdown" in case, "检修等待未配置")
            left, right = case["shutdown"]
            duration = lots[owner]["pieces"] * scene["sec"]["buildPiece"] + scene["sec"]["armHome"]
            need(begin < right and end <= right and begin + duration > left, "检修等待不影响当前工序")
        else:
            need(False, f"未分类等待原因 {cause}")
    balance, spare = scene["sec"]["emptyLot"], geom["sparePallets"]
    record = [[0, balance, "OPEN", "", spare]]
    for key, step, begin, end, *_ in ledger["ops"]:
        if step == "ISSUE":
            balance -= 1
            record.append([begin, balance, "ISSUE", key, spare])
        elif step == "SUPPLY":
            need(balance == 0, "机内托盘未用完即补托")
            balance += scene["sec"]["emptyLot"]
            spare -= scene["sec"]["emptyLot"]
            record.append([end, balance, "SUPPLY", key, spare])
        need(min(balance, spare) >= 0, "托盘库存为负")
    need(record == ledger["stock"], "空托领用与库存不守恒")
    result = summarize(scene, ledger)
    limits = {"outside": geom["feederLanes"] * geom["feederDepth"], "inlet": geom["queueLimit"],
              "sort": geom["sortLimit"], "yard": geom["yardLimit"], "dock": len(geom["dock"])}
    for name, value in result["capacity_peak"].items():
        need(0 <= value <= limits[name], f"资源数量超限 {name}")
    return result


def review(scene, ledger):
    """Return a pure accounting summary after checking this scenario's full ledger."""
    validate(scene)
    need(isinstance(ledger, dict), "账本必须为对象")
    fields = {"id", "drives", "couplings", "ops", "legs", "holds", "waits", "events", "stock", "tickets", "trips", "ends", "cut", "release"}
    need(set(ledger) == fields, "账本字段遗漏或引入未定义费用")
    need(ledger["release"] is False and _integer(ledger["cut"]) and ledger["cut"] == 28800
         and _integer(ledger["ends"]), "时域或放行标志")
    cases = {c["id"]: c for c in scene["cases"]}
    need(ledger["id"] in cases, "情景编号")
    need(all(isinstance(ledger[k], list) for k in fields - {"id", "ends", "cut", "release"}), "账本表类型")
    need(scene["rules"]["penaltyFen"] is None and not scene["rules"]["split"] and not scene["rules"]["crossLane"], "业务边界变化")
    case = cases[ledger["id"]]
    by, groups = timeline(scene, ledger, case)
    return resources(scene, ledger, case, by, groups)


def cases_match(records, summaries):
    """Check the nine frozen teaching examples without changing the nominal policy."""
    names = {"NORMAL", "MAINT", "HOLD", "TRUCK", "ARRIVE", "SAFETY", "ROAD", "AGE", "BILL"}
    need(set(records) == set(summaries) == names, "九情景覆盖不全")
    standard = records["NORMAL"]
    outcomes = {"NORMAL": {"HANDED": 40}, "TRUCK": {"HANDED": 34, "NO_VEHICLE": 6},
                "HOLD": {"HANDED": 35, "ISOLATED": 1, "PENDING": 4},
                "SAFETY": {"HANDED": 24, "SAFETY_HOLD": 5, "PENDING": 11}}
    for name, record in records.items():
        stat = summaries[name]
        need(record["id"] == name == stat["id"], "跨情景主体不一致")
        need(stat["states"] == outcomes.get(name, outcomes["NORMAL"]), "整票终态分布")
        need(stat["gate_over"] == int(name == "AGE") and stat["late"] == (5 if name in ("ROAD", "MAINT") else 0), "始发时限与到站承诺混淆")
        need(stat["undetermined"] == 40 - stat["states"]["HANDED"], "未交接被记为按时")
        need(stat["fee_fen"] is None and stat["profit_fen"] is None and stat["penalty_fen"] is None
             and stat["release"] is False, "缺失费用被推断或出现真实放行")
        if name in ("BILL", "AGE", "ROAD"):
            for key in ("holds", "stock", "waits", "legs", "drives", "couplings"):
                need(standard[key] == record[key], f"评估字段改变仓内流程 {name}/{key}")
            if name != "ROAD":
                need(standard["ops"] == record["ops"], "时效或账单字段改变作业流程")
        if name == "MAINT":
            need(any(w[-1] == "MAINTENANCE" for w in record["waits"]), "检修案例未触发")
        elif name == "BILL":
            bill = stat["trips"][0]["checks"]
            need(bill["difference_meets"] is True and bill["reported_meets"] is False
                 and bill["deductions"] is None, "争议毛利口径被合并")
        elif name == "ARRIVE":
            need(all(v > 0 for v in stat["trip_wait_s"].values()), "三类等待未区分")
        elif name == "SAFETY":
            need(stat["unresolved_trips"] == ["T06", "T08"] and record["trips"][3][4] < 0, "复核留置未拦住后车")
    return {"status": "PASS", "cases": len(names), "tickets": sum(v["n_tickets"] for v in summaries.values())}
