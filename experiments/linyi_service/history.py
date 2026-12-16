"""Reconcile frozen LY-OPS tickets against historical vehicle accounts in memory."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations
from statistics import median

from experiments.linyi_cargo_fit.inputs import check, lines, read, unique
from experiments.linyi_cargo_fit.verify import audit_index
from experiments.linyi_operations.income import _blank, _rows
from experiments.linyi_warehouse.batch import ENTERPRISE, FIT, FIT_PIN, ROOT, canonical
from experiments.linyi_warehouse.money import _fen
from experiments.linyi_warehouse.road import INVENTORY, PRIOR_CUTOFF, _point_map, _registration_clock


INPUTS = "RUN_20261215_104057_inputs"
INPUTS_PIN = "87690ccc76bf66859b01fdc95e31a2265548f4e0416d2872bfc914ff1e587286"
TICKET_MONEY = ("合计运费", "净运费", "前端支出", "后端支出", "送货费", "结算外转费", "现返", "欠返", "结算干线费")
CAR_MONEY = ("车费合计", "总运费", "运费", "单车毛利", "前端支出", "后端支出", "配载送货费支出",
             "转货费收入", "接货费支出", "平台操作费", "整车信息费")
LOAD = ("tickets", "pieces", "kg", "m3")


def _controlled(folder, name):
    path = (ROOT.parent / folder / name).resolve()
    check(path.is_relative_to(ENTERPRISE.resolve()), "invalid controlled history path")
    return path


def _identity(pin, cohort):
    ops = read(pin("ops", ROOT / "artifacts/linyi_operations" / INPUTS / "manifest.json",
                   INPUTS_PIN, "LY-OPS-1.0 inputs"))
    check(ops["run_id"] == INPUTS and ops["status"] == "SUCCESS", "invalid operations source")
    payload = read(pin("payload", _controlled(ops["private_output"], "payload.json"),
                       ops["private_hashes"]["payload.json"], "frozen LY-OPS variants"))
    check(canonical(cohort) == canonical(payload["variants"]["return"]), "history requires frozen return cohort")
    fit = read(pin("fit", FIT / "manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
    hashes = fit["data_hash"]
    check(fit["status"] == "SUCCESS" and all(ops["data_hash"]["inc_" + k] == hashes[k]
                                             for k in ("F09", "F10", "F11")), "different source versions")
    inventory = unique(read(pin("inventory", ROOT / INVENTORY, hashes["r32_inventory"],
                                "archived source registry")), "source")
    refs = unique(lines(pin("index", _controlled(fit["private_output"], "row_index.jsonl"),
                            fit["private_hashes"]["row_index.jsonl"], "controlled ticket row index")), "ticket")
    audit_index(refs)
    check(len(refs) == fit["checks"]["reference_rows"] and refs.keys() == unique(cohort).keys()
          and all(r["workbook"] == "F11" and r["sheet"] == inventory["F11"]["sheet"]
                  and r["sha256"] == hashes["F11"] and r["waybill_unique"] is True for r in refs.values()),
          "invalid history row identity")
    return inventory, hashes, unique(refs.values(), "row"), _point_map(pin, hashes)


def _number(value):
    x = Decimal(str(value))
    check(x.is_finite() and x > 0, "invalid historical load")
    return x


def _clock(value):
    result = _registration_clock(value)
    check(result is not None or _blank(value), "invalid history timestamp")
    return result


def _tickets(rows, refs, cohort, points, count):
    records = []
    seen = set()
    by_id = unique(cohort)
    for row, key, raw in rows:
        check(key not in seen, "duplicate history ticket")
        seen.add(key)
        if row not in refs:
            continue
        ticket = refs[row]["ticket"]
        expected = by_id[ticket]
        stop = points.get(raw["目的网点"])
        opened = _clock(raw["开单时间"])
        pieces, kg, m3 = (_number(raw[k]) for k in ("件数", "重量", "体积"))
        check(stop is not None and stop == expected["stop"] and not _blank(raw["发货部门"])
              and opened is not None and opened.date() == PRIOR_CUTOFF.date()
              and pieces == expected["pieces"] and kg * 1000 == expected["weightG"]
              and m3 * 10**9 == expected["declaredMm3"], "history ticket mismatch")
        amounts = {k: _fen(raw[k], k) for k in TICKET_MONEY}
        check(all(amounts[k] is not None for k in ("合计运费", "净运费", "结算干线费")), "missing ticket money")
        records.append(dict(amounts, ticket=ticket, row=row, origin=raw["发货部门"], stop=stop, opened=opened,
                            tickets=1, pieces=pieces, kg=kg, m3=m3))
    check(len(records) == len(refs) == len(by_id) and len(seen) == count, "history ticket coverage")
    return records


def _cars(pin, inventory, hashes, points):
    fields = ("发车部门", "到达部门", "发车时间", "到达时间", "任务号", "车长", "车辆来源", "备注",
              "总单数", "装车件数", "装车重量", "装车体积", *CAR_MONEY)
    cars, seen = [], set()
    for source in ("F09", "F10"):
        columns = (*fields, "车牌号", "司机") if source == "F10" else fields
        start = len(cars)
        for row, key, raw in _rows(pin, inventory, hashes, source, "发车批次", columns):
            check(key not in seen and not _blank(raw["发车部门"]) and not _blank(raw["到达部门"]),
                  "invalid history vehicle")
            seen.add(key)
            amounts = {k: _fen(raw[k], k) for k in CAR_MONEY}
            length = None if _blank(raw["车长"]) else format(_number(raw["车长"]).normalize(), "f")
            counts = [_number(raw[k]) for k in ("总单数", "装车件数", "装车重量", "装车体积")]
            check(all(x == int(x) for x in counts[:2]), "invalid vehicle counts")
            note = str(raw["备注"] or "")
            cars.append(dict(amounts, **dict(zip(LOAD, counts)), source=source, row=row,
                             batch=f"B{len(cars) + 1:03d}", origin=raw["发车部门"], destination=raw["到达部门"],
                             stop=points.get(raw["到达部门"]), departed=_clock(raw["发车时间"]),
                             arrived=_clock(raw["到达时间"]), length=length, task=raw["任务号"],
                             plate=raw.get("车牌号"), driver=raw.get("司机"), contract=raw["车辆来源"] == "合同",
                             contract_note="合同车" in note, outside_note="外调车" in note,
                             same_car_text="同车" in note, same_car_other="同车" in note.replace("合同车", "")))
        check(len(cars) - start == inventory[source]["valid"], "history vehicle coverage")
    return cars


def _prior(r):
    return r["departed"] is not None and r["departed"] < PRIOR_CUTOFF


def _stats(values):
    data = [Decimal(x) for x in values if x is not None]
    if not data:
        return dict(n=0, min=None, median=None, max=None)

    def display(value):
        x = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return int(x) if x == int(x) else float(x)

    return dict(n=len(data), min=display(min(data)), median=display(median(data)), max=display(max(data)))


def _vehicle_stats(rows):
    priced = [r for r in rows if r["车费合计"] is not None]
    return dict(n=len(rows), priced=len(priced), origin_departments=len({r["origin"] for r in rows}),
                length_known=sum(r["length"] is not None for r in rows),
                paired_before_cutoff=sum(_prior(r) and r["arrived"] is not None
                                         and r["departed"] < r["arrived"] < PRIOR_CUTOFF for r in rows),
                fee_fen=_stats(r["车费合计"] for r in priced),
                fee_fen_per_t=_stats(r["车费合计"] * 1000 / r["kg"] for r in priced),
                fee_fen_per_m3=_stats(r["车费合计"] / r["m3"] for r in priced),
                fee_fen_per_ticket=_stats(r["车费合计"] / r["tickets"] for r in priced),
                loaded_kg=_stats(r["kg"] for r in rows), loaded_m3=_stats(r["m3"] for r in rows),
                tickets=_stats(r["tickets"] for r in rows))


def _vehicles(cars, stops):
    def prior(rows):
        return _vehicle_stats([r for r in rows if _prior(r)])

    matched = [r for r in cars if r["stop"] in stops]
    by_stop = {}
    for stop in sorted(stops):
        rows = [r for r in matched if r["stop"] == stop]
        by_stop[stop] = dict(all=_vehicle_stats(rows), prior=prior(rows))
    lengths = defaultdict(list)
    for r in cars:
        lengths[r["length"] or "unknown"].append(r)
    return dict(all=_vehicle_stats(cars), prior=prior(cars), matched=_vehicle_stats(matched),
                matched_prior=prior(matched), by_stop=by_stop,
                by_length_m={k: _vehicle_stats(v) for k, v in sorted(lengths.items())})


def _tasks(cars):
    groups = defaultdict(list)
    for r in cars:
        if not _blank(r["task"]):
            groups[r["task"]].append(r)
    multi = [g for g in groups.values() if len(g) > 1]
    paired = [g for g in multi if all(not _blank(r["plate"]) for r in g)]
    plates = [r for r in cars if not _blank(r["plate"]) and not _blank(r["task"])]
    missing = [r for r in cars if r["车费合计"] is None]
    return dict(with_task=sum(map(len, groups.values())), distinct_tasks=len(groups), multi_tasks=len(multi),
                multi_batches=sum(map(len, multi)),
                multi_same_origin_distinct_destinations=sum(len({r["origin"] for r in g}) == 1 and
                    len({r["destination"] for r in g}) == len(g) for g in multi),
                multi_one_price=sum(sum(r["车费合计"] is not None for r in g) == 1 for g in multi),
                multi_all_priced=sum(all(r["车费合计"] is not None for r in g) for g in multi),
                missing_prices=len(missing), missing_without_task=sum(_blank(r["task"]) for r in missing),
                missing_with_priced_sibling=sum(any(x["车费合计"] is not None for x in groups.get(r["task"], ()))
                                                for r in missing),
                multi_plate_complete=len(paired),
                multi_same_plate=sum(len({r["plate"] for r in g}) == 1 for g in paired),
                same_driver_different_plates=sum(all(not _blank(r["driver"]) for r in g)
                    and len({r["driver"] for r in g}) == 1 and len({r["plate"] for r in g}) > 1 for g in paired),
                same_plate_different_task_pairs=sum(a["plate"] == b["plate"] and a["task"] != b["task"]
                                                     for a, b in combinations(plates, 2)),
                **{k: sum(r[k] for r in cars) for k in
                   ("contract", "contract_note", "outside_note", "same_car_text", "same_car_other")})


def _overlap(rows, total, parts):
    """Count populated components only. A wholly missing side is never zero."""
    out = dict(compared=0, equal=0, total_higher=0, total_lower=0, all_filled=0, all_filled_equal=0,
               total_only=0, parts_only=0, both_blank=0)
    for r in rows:
        x = r[total]
        ys = [r[k] for k in parts if r[k] is not None]
        if x is None or not ys:
            out["parts_only" if ys else "both_blank" if x is None else "total_only"] += 1
            continue
        y = sum(ys)
        out["compared"] += 1
        out["equal" if x == y else "total_higher" if x > y else "total_lower"] += 1
        if len(ys) == len(parts):
            out["all_filled"] += 1
            out["all_filled_equal"] += x == y
    return out


def _expenses(tickets, cars):
    expected = [r["合计运费"] - sum(r[k] for k in ("现返", "欠返", "送货费", "结算外转费") if r[k] is not None)
                for r in tickets]
    complete = [r for r in cars if all(r[k] is not None for k in
                                       ("运费", "总运费", "前端支出", "后端支出", "接货费支出"))]
    equal = sum(r["运费"] == r["总运费"] - r["前端支出"] - r["后端支出"] + r["接货费支出"] for r in complete)
    return dict(ticket_front=_overlap(tickets, "前端支出", ("现返", "欠返")),
                ticket_rear=_overlap(tickets, "后端支出", ("送货费", "结算外转费")),
                batch_rear=_overlap(cars, "后端支出", ("配载送货费支出", "转货费收入")),
                ticket_net=dict(n=len(tickets), equal=sum(x == r["净运费"] for x, r in zip(expected, tickets))),
                batch_freight=dict(n=len(complete), equal=equal))


def _origin_stats(rows):
    return dict(n=len(rows), departments=len({r["origin"] for r in rows}), stops=len({r["stop"] for r in rows}),
                pairs=len({(r["origin"], r["stop"]) for r in rows}),
                gross_fen=sum(r["合计运费"] for r in rows), net_fen=sum(r["净运费"] for r in rows),
                line_fen=sum(r["结算干线费"] for r in rows), front_filled=sum(r["前端支出"] is not None for r in rows))


def _window(tickets, by_pair, hours):
    unique_groups = defaultdict(list)
    sizes = Counter()
    candidates = {}
    single_over = Counter()
    for r in tickets:
        start = r["opened"]
        matches = [c for c in by_pair.get((r["origin"], r["stop"]), ()) if c["departed"] is not None
                   and start <= c["departed"] <= start + timedelta(hours=hours)]
        candidates[r["ticket"]] = [c["batch"] for c in matches]
        sizes[min(2, len(matches))] += 1
        if len(matches) == 1:
            car = matches[0]
            unique_groups[car["batch"]].append((r, car))
            single_over.update(k for k in LOAD if r[k] > car[k])
    over_groups = exposed = balanced = 0
    for group in unique_groups.values():
        car = group[0][1]
        diff = [sum(r[k] for r, _ in group) - car[k] for k in LOAD]
        if any(x > 0 for x in diff):
            over_groups += 1
            exposed += len(group)
        balanced += all(x == 0 for x in diff)
    return dict(n=len(tickets), none=sizes[0], single=sizes[1], multiple=sizes[2],
                single_batches=len(unique_groups), excess_batches=over_groups, tickets_in_excess_batches=exposed,
                balanced_batches=balanced, single_ticket_exceeds={k: single_over[k] for k in LOAD}), candidates


def _report(tickets, cars):
    by_pair = defaultdict(list)
    for r in cars:
        by_pair[r["origin"], r["stop"]].append(r)
    same, other = [], []
    for r in tickets:
        (same if (r["origin"], r["stop"]) in by_pair else other).append(r)
    stops = {r["stop"] for r in tickets}
    department_counts = [len({r["origin"] for r in tickets if r["stop"] == stop}) for stop in stops]
    origins = dict(all=_origin_stats(tickets), same=_origin_stats(same), other=_origin_stats(other),
                   departments_per_stop=_stats(department_counts),
                   both_same_and_other_stops=len({r["stop"] for r in same} & {r["stop"] for r in other}))
    short, a = _window(tickets, by_pair, 24)
    long, b = _window(tickets, by_pair, 48)
    windows = {"24h": short, "48h": long, "single_to_multiple": sum(len(a[k]) == 1 and len(b[k]) > 1 for k in a)}
    scope = dict(cutoff_local=PRIOR_CUTOFF.isoformat(), timezone="Asia/Shanghai", quote_observed=None,
                 verified_ticket_batch_links=0, verified_purchase_contracts=0,
                 vehicles="F09/F10 按批次。prior 仅指研究日零时前登记发车，无法确认当时已知车费。"
                          "车辆长度为登记米数，货量取全组，费率取有价批次逐批相除。车费为分，费率为分/吨、分/方、分/票，"
                          "各按未舍入值统计后四舍五入至小数点后两位。各费率不可相加，均非实时报价。",
                 origin="F11 发货部门、目的网点与任一 F09/F10 发车部门、到达部门同名为 same。"
                        "部门不代表实体仓。其他记录也不能直接判为外部货源。",
                 windows="同名两端且登记发车在开单后 24 或 48 小时闭区间。仅按单候选累计票件重方。"
                         "超额组所涉票数不代表错误票数，四项相等也不证明关联。",
                 tasks="任务、批次、物理车和合同不可互换。合同车或外调车文字不证明运力独占、拼车或舱位购买。",
                 expenses="票前端核现返加欠返，票后端核送货费加结算外转费，车后端核配载送货费支出加转货费收入。"
                          "仅加已填分项，全空不比。净运费核合计扣上述四个票侧分项，未列扣项不扣。"
                          "车侧运费核总运费减前后端加接货费支出，限五列齐全。勾稽不证明会计归属或实付。")
    public = dict(scope=scope, origins=origins, windows=windows, tasks=_tasks(cars), expenses=_expenses(tickets, cars),
                  vehicles=_vehicles(cars, stops))
    departments, tasks = {}, {}

    def alias(mapping, value, prefix):
        return None if _blank(value) else mapping.setdefault(value, f"{prefix}{len(mapping) + 1:03d}")

    private = dict(tickets={}, batches={})
    for r in tickets:
        k = r["ticket"]
        private["tickets"][k] = dict(source="F11", row=r["row"], stop=r["stop"],
                                     origin_alias=alias(departments, r["origin"], "D"),
                                     same_origin=(r["origin"], r["stop"]) in by_pair,
                                     candidates_24h=a[k], candidates_48h=b[k])
    for r in cars:
        private["batches"][r["batch"]] = dict(source=r["source"], row=r["row"], stop=r["stop"],
            origin_alias=alias(departments, r["origin"], "D"), task_alias=alias(tasks, r["task"], "J"),
            departed_before_cutoff=_prior(r), priced=r["车费合计"] is not None)
    return public, private


def audit(pin, cohort):
    """Read pinned sources. The second result is only for the controlled ledger."""
    def hist(alias, path, expected=None, origin="derived"):
        return pin("hist_" + alias.removeprefix("inc_"), path, expected, origin)

    inventory, hashes, refs, points = _identity(hist, cohort)
    fields = ("发货部门", "目的网点", "开单时间", "件数", "重量", "体积", *TICKET_MONEY)
    raw = _rows(hist, inventory, hashes, "F11", "运单号", fields)
    tickets = _tickets(raw, refs, cohort, points, inventory["F11"]["valid"])
    cars = _cars(hist, inventory, hashes, points)
    return _report(tickets, cars)
