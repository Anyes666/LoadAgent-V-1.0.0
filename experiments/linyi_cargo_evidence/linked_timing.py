"""Aggregate the recorded departure interval of the frozen July 2025 development cohort."""
from __future__ import annotations

import csv
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import openpyxl

from experiments.linyi_v21.inputs import ROOT, check, digest, lines, read


FROZEN_RUN = "RUN_20261213_211321_models"
FROZEN_RUN_MANIFEST_SHA = "4f183ee2cb1302c4bc7689ce4875286a9d53fc7d692394f67c9a1ad0a4362c93"
WAYBILL_SOURCES = tuple(f"F{number:02d}" for number in range(1, 8))
COHORT_WAYBILLS = 1769
TICKET_COLUMNS = {3: "运单号", 7: "目的网点", 9: "干线批次", 40: "开单时间", 41: "装车时间", 42: "入库时间"}
DEPARTURE_COLUMNS = {1: "序号", 3: "到站", 4: "发车批次", 10: "发车时间"}
THRESHOLD = timedelta(hours=48)
ZERO = timedelta()


@dataclass(frozen=True)
class Waybill:
    batch_key: str | None
    destination: str | None
    inbound: datetime | None
    loaded: datetime | None


@dataclass(frozen=True)
class Departure:
    row: int
    batch_key: str | None
    destination: str | None
    departed: datetime | None


def _timestamp(value):
    try:
        timestamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is None else None


def _nonblank(value):
    return value is not None and bool(str(value).strip())


def _selected_columns(source, path, expected_hash, sheet_name, columns, selected_rows=None):
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == expected_hash, "workbook hash mismatch " + source)
    with BytesIO(data) as stream:
        book = openpyxl.load_workbook(stream, read_only=True, data_only=True)
        try:
            check(book.sheetnames == [sheet_name], "worksheet mismatch " + source)
            sheet = book[sheet_name]
            rows = sheet.iter_rows(max_col=max(columns), values_only=True)
            header = next(rows, ())
            check(all(header[index - 1] == label for index, label in columns.items()),
                  "column mismatch " + source)
            for number, row in enumerate(rows, 2):
                if selected_rows is None or number in selected_rows:
                    yield number, tuple(row[index - 1] for index in columns)
        finally:
            book.close()


def _source_paths(inventory, private_root):
    result = {}
    required = {*WAYBILL_SOURCES, "F08"}
    for line in inventory.read_text(encoding="utf-8-sig").splitlines():
        if not line.startswith("| F"):
            continue
        _, source, name, *_ = line.split("|")
        source, name = source.strip(), name.strip()
        if source in required and name.lower().endswith(".xlsx"):
            path = (private_root / name).resolve()
            check(source not in result and path.parent == private_root, "invalid workbook path " + source)
            result[source] = path
    check(set(result) == required, "missing frozen workbook paths")
    return result


def _quantiles_hours(deltas):
    ordered = sorted(delta.total_seconds() for delta in deltas)
    result = {"p50_hours": None, "p95_hours": None}
    for percentile in (50, 95):
        if not ordered:
            break
        lower, remainder = divmod((len(ordered) - 1) * percentile, 100)
        seconds = ordered[lower]
        if remainder:
            seconds += (ordered[lower + 1] - seconds) * remainder / 100
        result[f"p{percentile}_hours"] = round(seconds / 3600, 6)
    return result


def _intervals(outcomes):
    counts = Counter()
    batches = defaultdict(set)
    observed = []
    for departure_row, exclusion, delta in outcomes:
        statuses = [exclusion] if exclusion is not None else ["observed"]
        if exclusion is None:
            observed.append(delta)
            if delta < ZERO:
                statuses.append("reversed_interval")
            else:
                statuses.append("nonnegative")
                if delta > THRESHOLD:
                    statuses.append("strictly_over_48h")
                if delta == THRESHOLD:
                    statuses.append("equal_to_48h")
        for status in statuses:
            counts[status] += 1
            batches[status].add(departure_row)
    categories = ("observed", "unobserved", "reversed_interval", "excluded_reversed_chain",
                  "nonnegative", "strictly_over_48h", "equal_to_48h")
    return {
        "waybills": {category: counts[category] for category in categories},
        "departures_with_any_such_waybill": {category: len(batches[category]) for category in categories},
        "observed_signed_quantiles": _quantiles_hours(observed),
        "observed_nonnegative_quantiles": _quantiles_hours(delta for delta in observed if delta >= ZERO),
    }


def _inbound_load_order(waybills):
    ap_unobserved = sum(ticket.inbound is None for ticket in waybills)
    ao_unobserved = sum(ticket.loaded is None for ticket in waybills)
    usable = [ticket for ticket in waybills if ticket.inbound is not None and ticket.loaded is not None]
    return {
        "denominator_waybills": len(waybills),
        "ap_unobserved": ap_unobserved,
        "ao_unobserved": ao_unobserved,
        "ap_and_ao_comparable": len(usable),
        "missing_either_ap_or_ao": len(waybills) - len(usable),
        "ao_before_ap": sum(ticket.loaded < ticket.inbound for ticket in usable),
    }


def _summarize(waybills, departures):
    by_key = defaultdict(list)
    for departure in departures:
        if _nonblank(departure.batch_key):
            by_key[departure.batch_key].append(departure)

    cohort_counts = Counter()
    linked = []
    exact_endpoint_multi_hits = 0
    for ticket in waybills:
        if not _nonblank(ticket.batch_key):
            outcome = "missing_batch_key"
        elif ticket.batch_key not in by_key:
            outcome = "key_without_f08_match"
        else:
            candidates = by_key[ticket.batch_key]
            if len(candidates) > 1:
                outcome = "multiple_f08_rows_for_key"
                if _nonblank(ticket.destination):
                    exact_endpoint_multi_hits += sum(d.destination == ticket.destination for d in candidates) > 1
            else:
                departure = candidates[0]
                if not _nonblank(ticket.destination) or not _nonblank(departure.destination):
                    outcome = "unobserved_destination"
                elif ticket.destination != departure.destination:
                    outcome = "different_destination"
                else:
                    outcome = "uniquely_linked_same_destination"
                    linked.append((ticket, departure))
        cohort_counts[outcome] += 1

    raw_outcomes, ordered_outcomes = [], []
    departure_order = Counter()
    all_clock_batches = set()
    for ticket, departure in linked:
        inbound, loaded, departed = ticket.inbound, ticket.loaded, departure.departed
        row = departure.row
        delta = departed - inbound if inbound is not None and departed is not None else None
        raw_outcomes.append((row, "unobserved" if delta is None else None, delta))
        if departed is None:
            departure_order["j_unobserved"] += 1
        if loaded is not None and departed is not None:
            departure_order["ao_and_j_comparable"] += 1
            departure_order["j_before_ao"] += departed < loaded
        if delta is None or loaded is None:
            ordered_outcomes.append((row, "unobserved", None))
            continue
        all_clock_batches.add(row)
        departure_order["ap_ao_j_all_observed"] += 1
        exclusion = None if inbound <= loaded <= departed else "excluded_reversed_chain"
        ordered_outcomes.append((row, exclusion, delta))

    raw = _intervals(raw_outcomes)
    ordered = _intervals(ordered_outcomes)
    return {
        "cohort_waybills": len(waybills),
        "linkage": {
            "waybills": {key: cohort_counts[key] for key in (
                "missing_batch_key", "key_without_f08_match", "multiple_f08_rows_for_key",
                "unobserved_destination", "different_destination", "uniquely_linked_same_destination",
            )},
            "waybills_with_any_exact_key_hit": sum(cohort_counts[key] for key in (
                "multiple_f08_rows_for_key", "unobserved_destination", "different_destination",
                "uniquely_linked_same_destination",
            )),
            "waybills_with_multiple_f08_rows_of_same_key_and_destination": exact_endpoint_multi_hits,
            "waybills_unlinked": len(waybills) - len(linked),
            "f08_business_rows": len(departures),
            "f08_rows_without_batch_key": len(departures) - sum(map(len, by_key.values())),
            "f08_distinct_nonblank_keys": len(by_key),
            "f08_duplicated_nonblank_keys": sum(len(rows) > 1 for rows in by_key.values()),
            "linked_f08_batches": len({departure.row for _, departure in linked}),
        },
        "cohort_ap_ao": _inbound_load_order(waybills),
        "linked_clocks": {
            **_inbound_load_order([ticket for ticket, _ in linked]),
            **{key: departure_order[key] for key in (
                "j_unobserved", "ao_and_j_comparable", "j_before_ao", "ap_ao_j_all_observed",
            )},
            "f08_batches_with_all_three_observations_on_any_linked_waybill": len(all_clock_batches),
        },
        "raw_linked_ap_to_j": raw,
        "sequence_consistent_linked_ap_to_j": ordered,
        "cohort_waybills_without_observed_ap_to_j": len(waybills) - raw["waybills"]["observed"],
    }


def build() -> tuple[dict, dict[str, tuple[Path, str]]]:
    """Read the pinned cohort and release aggregate evidence and source fingerprints."""
    pins = {}

    def pin(alias, path, expected):
        check(digest(path) == expected, "frozen input hash mismatch " + alias)
        pins["linked_" + alias] = path, expected
        return path

    parent_dir = ROOT / "artifacts/linyi_v21" / FROZEN_RUN
    parent = read(pin("parent_manifest", parent_dir / "manifest.json", FROZEN_RUN_MANIFEST_SHA))
    check(parent["status"] == "SUCCESS", "frozen parent is incomplete")
    config = read(pin("development_config", parent_dir / "source/experiments/linyi_v21/development.json",
                      parent["config_hash"]))
    frozen_hashes = parent["data_hash"]
    private_root = (ROOT.parent / "企业数据").resolve()
    source_dir = (private_root / config["source_dir"]).resolve()
    check(source_dir.parent == private_root, "invalid private cohort path")
    manifest = read(pin("development_manifest", source_dir / "manifest.json", frozen_hashes["manifest"]))
    check(manifest["status"] == "DEV_ONLY_NOT_HOLDOUT", "unexpected development cohort")
    inventory = pin("inventory", ROOT / "research/r32_real_data_audit/Data_Inventory.md", frozen_hashes["inventory"])
    workbooks = _source_paths(inventory, private_root)
    mapping = pin("destination_mapping", ROOT / "acceptance/临沂V2场景审计_20261213_193154/25点证据.csv",
                  frozen_hashes["mapping"])
    check(frozen_hashes["mapping"] == manifest["mapping"], "frozen mapping disagreement")
    with mapping.open(encoding="utf-8-sig", newline="") as stream:
        stops = {record["到达部门原标签"]: record["研究点号"] for record in csv.DictReader(stream)}

    order_name, row_name = "orders_2025.jsonl", "private_link.jsonl"
    for name in (order_name, row_name):
        check(manifest["outputs"][name] == frozen_hashes[name], "frozen cohort pin disagreement " + name)
    orders = {}
    for record in lines(pin("frozen_orders", source_dir / order_name, frozen_hashes[order_name])):
        ident = record["id"]
        check(ident not in orders, "duplicate order in frozen cohort")
        orders[ident] = record["candidate_stop_id"], _timestamp(record["opened"]), _timestamp(record["warehouse_in_record"])
    check(len(orders) == COHORT_WAYBILLS, "unexpected frozen cohort size")
    selected = defaultdict(dict)
    for link in lines(pin("frozen_row_map", source_dir / row_name, frozen_hashes[row_name])):
        source = link["source"]
        if source not in WAYBILL_SOURCES:
            continue
        index = link["row"]
        check(index not in selected[source] and link["sheet"] == "运单列表", "invalid frozen original row")
        selected[source][index] = link["id"]
    check(set(selected) == set(WAYBILL_SOURCES) and sum(map(len, selected.values())) == len(orders),
          "unexpected frozen source row coverage")

    waybills, seen_ids, seen_waybills, open_dates = [], set(), set(), set()
    for source in WAYBILL_SOURCES:
        path, sha = workbooks[source], manifest["inputs"][source]
        check(sha == frozen_hashes[source], "frozen workbook pin disagreement " + source)
        for number, values in _selected_columns(source, path, sha, "运单列表", TICKET_COLUMNS, selected[source]):
            waybill, destination, batch, opened_value, loaded_value, inbound_value = values
            ident = hashlib.sha256(f"{sha}|运单列表|{number}".encode()).hexdigest()[:20]
            check(selected[source][number] == ident and ident in orders and ident not in seen_ids,
                  "selected original row identity mismatch " + source)
            check(_nonblank(waybill) and waybill not in seen_waybills, "missing or duplicate frozen waybill")
            opened, inbound = _timestamp(opened_value), _timestamp(inbound_value)
            check(opened is not None and (opened.year, opened.month) == (2025, 7) and 1 <= opened.day <= 27,
                  "original row outside frozen month " + source)
            check(orders[ident] == (stops.get(destination), opened, inbound), "original row fields mismatch " + source)
            seen_ids.add(ident)
            seen_waybills.add(waybill)
            open_dates.add(opened.date())
            waybills.append(Waybill(batch, destination, inbound, _timestamp(loaded_value)))
        pins["linked_" + source] = path, sha
    check(seen_ids == orders.keys(), "frozen original rows are missing")

    departures = []
    path, sha = workbooks["F08"], manifest["inputs"]["F08"]
    for number, values in _selected_columns("F08", path, sha, "车辆配载", DEPARTURE_COLUMNS):
        serial, destination, batch, departed = values
        if serial == "合计" or not any(map(_nonblank, values)):
            continue
        departures.append(Departure(number, batch, destination, _timestamp(departed)))
    pins["linked_F08"] = path, sha

    summary = _summarize(waybills, departures)
    prior = manifest["result"]["2025"]["统计"]
    matched = summary["linkage"]["waybills"]["uniquely_linked_same_destination"]
    reverse_loaded = summary["cohort_ap_ao"]["ao_before_ap"]
    summary.update({
        "scope": "2025-07-01 through 2025-07-27, frozen development waybills; F08 July departure export",
        "opened_days": len(open_dates),
        "cohort_waybills_by_source": {source: len(selected[source]) for source in WAYBILL_SOURCES},
        "prior_count_recheck": {
            "unique_key_and_destination_match": {
                "prior": prior["批次且同站"], "recomputed": matched, "cohort_denominator": len(waybills),
                "agrees": prior["批次且同站"] == matched,
            },
            "ao_before_ap": {
                "prior": prior["装车早于入库"], "recomputed": reverse_loaded, "cohort_denominator": len(waybills),
                "comparable_denominator": summary["cohort_ap_ao"]["ap_and_ao_comparable"],
                "agrees": prior["装车早于入库"] == reverse_loaded,
            },
        },
        "method": {
            "association": "Exact ticket I 干线批次 = F08 D 发车批次 with one F08 row for the key; exact ticket G 目的网点 = F08 C 到站. Labels and keys retain original values.",
            "clock": "AP 入库时间, AO 装车时间 and F08 J 发车时间 are recorded local wall times. Blank or unparseable timestamps are unobserved. The ordered subset requires AP <= AO <= J.",
            "threshold": "Compare the unrounded recorded J minus AP interval against 48 hours. Waybill quantiles use linear interpolation at h=(n-1)p and are reported in hours.",
            "batch_count": "Deduplicate by matched F08 source row within each category. The same departure record may cover multiple categories through distinct waybills.",
            "interpretation": "Historical descriptive development evidence. Physical readiness, physical departure, contractual lateness and actual mechanical operation time are unobserved.",
        },
    })
    return summary, pins
