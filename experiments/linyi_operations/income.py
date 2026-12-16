"""Read-only reconciliation of F11 tickets and separate F09/F10 vehicle accounts."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal

import openpyxl

from experiments.linyi_cargo_fit.inputs import check, lines, read, unique
from experiments.linyi_cargo_fit.verify import audit_index
from experiments.linyi_warehouse.batch import ENTERPRISE, FIT, FIT_PIN, ROOT
from experiments.linyi_warehouse.money import _fen
from experiments.linyi_warehouse.road import INVENTORY, PRIOR_CUTOFF, _registration_clock


TARGET = 300_000
FEE_FIELDS = {"合计运费": "freightFen", "净运费": "netFreightFen",
              "结算干线费": "settledLineFen", "单票毛利": "reportedTicketFen"}
PAY = ("现付", "到付", "回付", "月结", "货款扣")
DEDUCT = ("现返", "欠返", "送货费", "结算外转费")
TICKET = (*FEE_FIELDS, *PAY, *DEDUCT, "代收货款", "代收运费", "结算送货费", "前端支出", "后端支出")
CAR_PAY = ("现付车费", "现付油卡费", "到付车费", "回付车费")
CAR = ("车费合计", "总运费", "运费", "单车毛利", "整车信息费", *CAR_PAY)
STATUS = ("未结算", "部分结算", "已结算")


def _blank(value):
    return value is None or not str(value).strip()


def _rows(pin, inventory, hashes, source, key, fields):
    spec = inventory[source]
    path = (ENTERPRISE / spec["file"]).resolve()
    check(path.is_relative_to(ENTERPRISE.resolve()) and spec["sha256"] == hashes[source],
          "income source mismatch")
    file = pin("inc_" + source, path, hashes[source], "controlled enterprise export")
    with closing(openpyxl.load_workbook(file, read_only=True, data_only=True)) as book:
        sheet = book.worksheets[0]
        rows = sheet.values
        header = next(rows)
        check(sheet.title == spec["sheet"] and all(header.count(k) == 1 for k in (key, *fields)),
              "income sheet or columns mismatch")
        positions = {k: header.index(k) for k in fields}
        key_col = header.index(key)
        for i, row in enumerate(rows, 2):
            if not _blank(row[key_col]):
                yield i, row[key_col], {k: row[j] for k, j in positions.items()}


def _sum(values):
    filled = [x for x in values if x is not None]
    return sum(filled) if filled else None


def _comparison(rows, field, components, base=None, *, allow_no_deductions=False):
    """Compare populated components only. An entirely absent payment is unknown."""
    n = exact = 0
    for r in rows:
        rhs = _sum(r[k] for k in components)
        if base is not None:
            if r[base] is None or (rhs is None and not allow_no_deductions):
                continue
            # No listed deductions leaves the recorded gross unchanged in this identity.
            rhs = r[base] - (rhs if rhs is not None else 0)
        if r[field] is not None and rhs is not None:
            n += 1
            exact += r[field] == rhs
    return dict(n=n, exact=exact)


def _bounds(rows, group):
    groups = defaultdict(list)
    for r in rows:
        groups[r[group] if group else "all"].append(r["合计运费"])
    check(all(x is not None and x >= 0 for xs in groups.values() for x in xs), "invalid gross bound")
    low = [xs for xs in groups.values() if sum(xs) < TARGET]
    return dict(groups=len(groups), max_pass=sum(sum(xs) // TARGET for xs in groups.values()),
                below_groups=len(low), below_tickets=sum(map(len, low)), below_fen=sum(map(sum, low)))


def _ticket_summary(rows):
    return dict(n=len(rows), payments=_comparison(rows, "合计运费", PAY),
                net=_comparison(rows, "净运费", DEDUCT, "合计运费", allow_no_deductions=True),
                net_with_deductions=_comparison(rows, "净运费", DEDUCT, "合计运费"),
                margin=_comparison(rows, "单票毛利", ("结算干线费",), "合计运费"))


def _amounts(rows, fields):
    return {k: dict(n=sum(r[k] is not None for r in rows), sum_fen=_sum(r[k] for r in rows))
            for k in fields}


def _cohort_summary(rows):
    cohort = _ticket_summary(rows)
    cohort["amounts"] = _amounts(rows, TICKET)
    cohort["settlement"] = {}
    for status in STATUS:
        amounts = [r["合计运费"] for r in rows if r["status"] == status]
        cohort["settlement"][status] = dict(n=len(amounts), freight_fen=_sum(amounts))
    check(all(r["结算干线费"] is not None and r["净运费"] is not None for r in rows),
          "missing cohort settlement fields")
    cohort["income_bounds"] = {k: _bounds(rows, k if k != "all" else None) for k in ("all", "lane", "stop")}
    cohort["line_gt_freight"] = sum(r["结算干线费"] > r["合计运费"] for r in rows)
    cohort["line_gt_net"] = sum(r["结算干线费"] > r["净运费"] for r in rows)
    return cohort


def _tickets(pin, inventory, hashes, refs, tickets, fees):
    selected, all_rows, destinations, seen = [], [], set(), set()
    subfen = 0
    fields = (*TICKET, "目的网点", "结算状态")
    for i, key, raw in _rows(pin, inventory, hashes, "F11", "运单号", fields):
        check(key not in seen, "duplicate F11 ticket")
        seen.add(key)
        exact = {k: None if _blank(raw[k]) else Decimal(str(raw[k])) for k in TICKET}
        check(all(x is None or x.is_finite() for x in exact.values()), "invalid F11 amount")
        subfen += any(x is not None and x * 100 != int(x * 100) for x in exact.values())
        all_rows.append(exact)
        if i not in refs:
            continue
        ticket = refs[i]["ticket"]
        values = {k: _fen(raw[k], k) for k in TICKET}
        check(all(values[k] == fees[ticket][alias] and type(values[k]) is type(fees[ticket][alias])
                  for k, alias in FEE_FIELDS.items()), "F11 shadow ledger mismatch")
        check(raw["结算状态"] in STATUS and not _blank(raw["目的网点"]), "unexpected F11 category")
        destinations.add(raw["目的网点"])
        check(tickets[ticket]["kind"] in ("AUTO", "FORM", "HOLD"), "unknown standard route")
        selected.append(dict(values, source="F11", row=i, ticket=ticket, status=raw["结算状态"],
                             kind=tickets[ticket]["kind"],
                             lane=tickets[ticket]["lane"], stop=tickets[ticket]["stop"]))
    check(len(selected) == len(refs) and len(all_rows) == inventory["F11"]["valid"], "F11 coverage")
    whole = dict(_ticket_summary(all_rows), subfen_rows=subfen)
    return whole, selected, destinations


def _threshold(rows, field):
    pairs = [(r[field] - r["车费合计"], r["单车毛利"]) for r in rows
             if all(r[k] is not None for k in (field, "车费合计", "单车毛利"))]
    cross = {a + "_" + b: 0 for a in ("pass", "fail") for b in ("pass", "fail")}
    for diff, reported in pairs:
        cross[("pass" if diff >= TARGET else "fail") + ("_pass" if reported >= TARGET else "_fail")] += 1
    return dict(n=len(pairs), pass_n=sum(x >= TARGET for x, _ in pairs),
                profit_pass_n=sum(y >= TARGET for _, y in pairs), exact=sum(x == y for x, y in pairs),
                cross=cross)


def _vehicles(pin, inventory, hashes, destinations):
    vehicles, seen = [], set()
    fields = (*CAR, "车长", "到达部门", "发车时间", "到达时间", *(k + "结算状态" for k in CAR_PAY))
    for source in ("F09", "F10"):
        count = 0
        for i, batch, raw in _rows(pin, inventory, hashes, source, "发车批次", fields):
            check(batch not in seen, "duplicate vehicle batch")
            seen.add(batch)
            count += 1
            amounts = {k: _fen(raw[k], k) for k in CAR}
            status = {k: raw[k + "结算状态"] or None for k in CAR_PAY if amounts[k] is not None}
            check(all(s is None or s in STATUS for s in status.values()), "unexpected vehicle payment status")
            length = None if _blank(raw["车长"]) else str(Decimal(str(raw["车长"])).normalize())
            departure, arrival = (_registration_clock(raw[k]) for k in ("发车时间", "到达时间"))
            vehicles.append(dict(amounts, source=source, row=i, length=length, status=status,
                                 matched=raw["到达部门"] in destinations,
                                 departed_before=None if departure is None else departure < PRIOR_CUTOFF,
                                 paired_before=None if not departure or not arrival or arrival <= departure
                                 else arrival < PRIOR_CUTOFF))
        check(count == inventory[source]["valid"], "vehicle coverage")
    return vehicles


def _coverage(rows):
    return dict(n=len(rows), priced=sum(r["车费合计"] is not None for r in rows))


def _vehicle_summary(rows):
    by_length = defaultdict(list)
    for r in rows:
        by_length[r["length"] or "unknown"].append(r)
    prior = {key: _coverage([r for r in rows if r[key] is True])
             for key in ("departed_before", "paired_before")}
    return dict(**_coverage(rows), amounts=_amounts(rows, CAR),
                by_length={k: _coverage(v) for k, v in sorted(by_length.items())},
                payments=_comparison(rows, "车费合计", CAR_PAY),
                settlement={k: dict(Counter(r["status"][k] or "unknown" for r in rows if k in r["status"]))
                            for k in CAR_PAY},
                gross=_threshold(rows, "总运费"), freight=_threshold(rows, "运费"), before_cutoff=prior)


def audit(pin, tickets, fees):
    """Return separate releasable aggregates and controlled source-row details. No file writes."""
    fit = read(pin("inc_fit", FIT / "manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
    check(fit["status"] == "SUCCESS", "invalid income parent")
    hashes = fit["data_hash"]
    inventory = unique(read(pin("inc_inventory", ROOT / INVENTORY, hashes["r32_inventory"],
                                "archived source registry")), "source")
    index = (ROOT.parent / fit["private_output"] / "row_index.jsonl").resolve()
    check(index.is_relative_to(ENTERPRISE.resolve()), "invalid income index path")
    refs = unique(lines(pin("inc_index", index, fit["private_hashes"]["row_index.jsonl"],
                            "controlled source row index")), "ticket")
    audit_index(refs)
    by_id = unique(tickets)
    check(refs.keys() == by_id.keys() == fees.keys() and len(refs) == fit["checks"]["reference_rows"]
          and all(r["workbook"] == "F11" and r["sheet"] == inventory["F11"]["sheet"]
                  and r["sha256"] == hashes["F11"] for r in refs.values()), "income cohort mismatch")
    whole, selected, destinations = _tickets(pin, inventory, hashes, unique(refs.values(), "row"), by_id, fees)
    vehicles = _vehicles(pin, inventory, hashes, destinations)
    scope = dict(target_fen=TARGET, cutoff_local=PRIOR_CUTOFF.isoformat(), timezone="Asia/Shanghai",
                 evidence="仅为样本勾稽，不能推断收入归属、收款方、实收实付或真实票车对应。"
                          "全表用原小数核等式，研究集与车辆金额为分。只加总已填分项，支付项全空保留未知。"
                          "合计运费核现付、到付、回付、月结、货款扣之和。净运费核合计减现返、欠返、送货费、结算外转费。"
                          "单票毛利核合计减结算干线费。车费合计核现付车费、现付油卡费、到付车费、回付车费之和。"
                          "交叉表前项为总运费或运费减车费，后项为登记单车毛利，限三字段齐全。"
                          "同点限入选目的网点与到达部门同名。零点前发车或到达不能证明已知车价。"
                          "标准分流取 AUTO 和 FORM。分组上限只按登记合计运费和非负车费推导，未核装载。")
    public = dict(f11_all=whole, f11=_cohort_summary(selected), vehicles=_vehicle_summary(vehicles), scope=scope,
                  standard_nonhold=_cohort_summary([r for r in selected if r["kind"] != "HOLD"]),
                  matched_destinations=_vehicle_summary([r for r in vehicles if r["matched"]]))
    return public, dict(tickets=selected, vehicles=vehicles)
