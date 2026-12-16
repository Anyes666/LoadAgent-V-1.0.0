"""2025 年开发集票批登记对照。仅公开汇总，绝不将整批金额归给样本票。"""
import hashlib
from collections import Counter

from experiments.linyi_cargo_evidence import linked_timing as timing, trip_scope as trips
from experiments.linyi_v21.inputs import ROOT, check, digest, lines, read
from experiments.linyi_warehouse import road


ARCHIVE = ROOT / "artifacts/linyi_cargo_evidence/RUN_20261214_163301_trip"
ARCHIVE_HASH = "908770d53d6e292e82b588555fccda996d2861f8d49d430785b1bab0c55bfb36"


def _pinned(path, expected):
    check(digest(path) == expected, "历史输入哈希不符")
    return path


def _archive():
    trip = read(_pinned(ARCHIVE / "manifest.json", ARCHIVE_HASH))
    pins = trip["data_hash"]
    prior = ARCHIVE.parent / trip["parent_run"]
    base = read(_pinned(prior / "manifest.json", pins["parent_manifest"]))
    check(trip["run_id"] == ARCHIVE.name and base["run_id"] == prior.name
          and trip["status"] == base["status"] == "SUCCESS"
          and pins["parent_links"] == base["outputs"]["linked_timing.json"]
          and all(base["data_hash"][k] == v for k, v in pins.items() if k.startswith("linked_")),
          "历史批次来源不符")
    clock = read(_pinned(prior / "linked_timing.json", pins["parent_links"]))
    batch = read(_pinned(ARCHIVE / "trip_scope.json", trip["outputs"]["trip_scope.json"]))
    return clock, batch, dict(pins, trip_manifest=ARCHIVE_HASH, trip_scope=trip["outputs"]["trip_scope.json"])


def _inputs(pins):
    config = ROOT / "artifacts/linyi_v21" / timing.FROZEN_RUN / "source/experiments/linyi_v21/development.json"
    private = (ROOT.parent / "企业数据").resolve()
    path = (private / read(_pinned(config, pins["linked_development_config"]))["source_dir"]
            / "orders_2025.jsonl").resolve()
    check(path.parent.parent == private, "历史开发集路径越界")
    orders = {row["id"]: row["candidate_stop_id"] for row in lines(_pinned(path, pins["linked_frozen_orders"]))}
    check(len(orders) == timing.COHORT_WAYBILLS, "历史开发集身份数不符")
    inventory = _pinned(ROOT / "research/r32_real_data_audit/Data_Inventory.md", pins["linked_inventory"])
    books = timing._source_paths(inventory, private)
    points = road._point_map(lambda _, path, sha, origin: _pinned(path, sha),
                             {"stop_mapping": pins["linked_destination_mapping"]})
    return orders, books, points


def _read(orders, books, points, pins):
    # 仅用 2025 开发集身份反查原行，跳过含其他年度的 private_link。
    tickets, quantities, counts = [], [], Counter()
    columns = {**trips.TICKET_COLUMNS, 40: "开单时间", 41: "装车时间", 42: "入库时间"}
    unseen = dict(orders)
    for source in timing.WAYBILL_SOURCES:
        sha = pins["linked_" + source]
        for row, values in timing._selected_columns(source, books[source], sha, "运单列表", columns):
            key = hashlib.sha256(f"{sha}|运单列表|{row}".encode()).hexdigest()[:20]
            if key not in orders:
                continue
            stop, batch, pieces, kg, m3, opened, loaded, inbound = values
            date = timing._timestamp(opened)
            check(key in unseen and stop in points and unseen.pop(key) == points[stop]
                  and date and date.year == 2025 and date.month == 7 and date.day <= 27,
                  "历史票原行与冻结范围不符")
            counts[source] += 1
            tickets.append(timing.Waybill(batch, stop, timing._timestamp(inbound), timing._timestamp(loaded)))
            quantities.append((stop, batch, pieces, kg, m3))
    check(not unseen, "未找到全部历史票")
    departures, registered = [], {}
    columns = {**timing.DEPARTURE_COLUMNS, **trips.BATCH_COLUMNS}
    for row, values in timing._selected_columns("F08", books["F08"], pins["linked_F08"], "车辆配载", columns):
        serial, stop, batch, departure, *data = values
        if serial == "合计" or not any(map(timing._nonblank, values[:4])):
            continue
        departures.append(timing.Departure(row, batch, stop, timing._timestamp(departure)))
        registered[row] = data
    loads = trips._linked_loads(quantities, departures)
    return tickets, counts, departures, loads, {row: registered[row] for row in loads}


def _coverage(points, tickets, departures, loads):
    def size(stops):
        return dict(stops=len(stops), lanes=len({stop.split("-")[0] for stop in stops}))

    return dict(candidate=size(set(points.values())), cohort=size({points[t.destination] for t in tickets}),
                linked=size({points[d.destination] for d in departures if d.row in loads}))


def _intervals(result):
    counts = result["waybills"]
    n = counts["nonnegative"]
    check(n + counts["reversed_interval"] == counts["observed"]
          and 0 <= counts["strictly_over_48h"] + counts["equal_to_48h"] <= n, "发车间隔分母不符")
    return dict(**counts, within_48h=n-counts["strictly_over_48h"], **result["observed_nonnegative_quantiles"])


def _money(money, registered):
    check(money["threshold_yuan"] == trips.THRESHOLD == 3000, "毛利阈值不符")
    cells = money["at_or_above_threshold_common_batches"]
    common = money["common_denominator_batches"]
    check(sum(cells.values()) == common == len(registered)-money["missing_either_measure_batches"],
          "两种金额共同分母不符")
    values = [trips._numeric(row[2]) for row in registered.values()]
    n = sum(x is not None for x in values)
    check(n == money["field_coverage_batches"]["P_reported_margin"]["nonmissing"], "登记毛利分母不符")
    return dict(**money, reported_n=n, reported_ge=sum(x is not None and x >= trips.THRESHOLD for x in values),
                reported_ge_common=cells["both_ge"]+cells["only_P_ge"],
                difference_ge_common=cells["both_ge"]+cells["only_O_minus_N_ge"])


def build():
    """按 2025 原表重新核对封存时钟、票件重方及毛利交叉表，仅返回匿名汇总。"""
    clock, batch, hashes = _archive()
    orders, books, points = _inputs(hashes)
    tickets, counts, departures, loads, registered = _read(orders, books, points, hashes)
    timing_result = timing._summarize(tickets, departures)
    totals = trips._summarize(loads, registered)
    check(counts == clock["cohort_waybills_by_source"] and clock["scope"] == batch["scope"]
          and all(clock[k] == v for k, v in timing_result.items())
          and all(batch[k] == v for k, v in totals.items())
          and len(tickets) == batch["cohort_waybills"]
          and totals["linked_waybills"] == clock["linkage"]["waybills"]["uniquely_linked_same_destination"]
          and totals["linked_f08_batches"] == clock["linkage"]["linked_f08_batches"], "与封存票批时钟对账不符")
    totals["money"] = _money(totals["money"], registered)
    return dict(
        sha256=hashes, archive_run=ARCHIVE.name, scope=clock["scope"], opened_days=clock["opened_days"],
        cohort_waybills=len(tickets), by_source=dict(counts), linkage=clock["linkage"],
        network=_coverage(points, tickets, departures, loads), linked_clocks=clock["linked_clocks"],
        raw=_intervals(clock["raw_linked_ap_to_j"]),
        ordered=_intervals(clock["sequence_consistent_linked_ap_to_j"]),
        **totals, same_cohort=False, same_network_verified=False, verified_joint_rate=None,
        method=dict(
            source="封存输入哈希含上游凭证。本次只回查 2025 开发集与 F01 至 F08，重算结果核对两份封存汇总。",
            match="干线批次精确匹配唯一发车批次且目的网点等于到站。未关联无法判定是否承运。",
            network="共用候选点映射，仅核对终点标签覆盖。无法证实相同起运仓、实际线路、经停顺序或承运方式。",
            time="当地入库登记至发车登记。raw 保留逆序数，ordered 要求入库、装车、发车三者齐且顺序不逆。"
                 "均以非负票为分母，恰好 48 小时计入区间，分位数按票在 (n−1)p 线性插值。"
                 "登记间隔不能替代扫描至离场时长或合同履约。",
            load="逐批比较关联票数、件数、重量和体积与登记总量。登记批次不等同物理车次。",
            money="每个关联批次计一次，reported 按 P 单车毛利有值批。共同分母限 N 运输费合计、O 实际运费、"
                  "P 三列齐全，分别对 P 与 O−N 判断是否至少 3000 元。缺失不作零，不代表实收或结算利润。",
            limit="2025 年历史样本与 2026-04-01 的 1399 票不同。未复原整批货物，不能分摊整批金额、"
                  "推断全车时效或计算同批次时效与毛利联合达标率。"))
