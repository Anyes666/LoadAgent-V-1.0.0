import hashlib
from datetime import datetime, timedelta

import openpyxl
import pytest

from experiments.linyi_cargo_evidence.linked_timing import Departure, Waybill, _selected_columns, _summarize


INBOUND = datetime(2025, 7, 1, 8)


def test_requires_unique_original_key_and_exact_destination():
    tickets = [
        Waybill("key", "stop", INBOUND, INBOUND),
        Waybill("key", "stop ", INBOUND, INBOUND),
        Waybill(" key", "stop", INBOUND, INBOUND),
        Waybill(" ", "stop", INBOUND, INBOUND),
        Waybill("dup", "stop", INBOUND, INBOUND),
        Waybill("dup-mixed-stop", "stop", INBOUND, INBOUND),
        Waybill("blank-stop", "", INBOUND, INBOUND),
    ]
    departures = [
        Departure(2, "key", "stop", INBOUND),
        Departure(3, "dup", "stop", INBOUND),
        Departure(4, "dup", "stop", INBOUND),
        Departure(5, "dup-mixed-stop", "stop", INBOUND),
        Departure(6, "dup-mixed-stop", "other", INBOUND),
        Departure(7, "blank-stop", "", INBOUND),
        Departure(8, None, "stop", INBOUND),
    ]

    summary = _summarize(tickets, departures)
    linkage = summary["linkage"]
    assert linkage["waybills"] == {
        "missing_batch_key": 1,
        "key_without_f08_match": 1,
        "multiple_f08_rows_for_key": 2,
        "unobserved_destination": 1,
        "different_destination": 1,
        "uniquely_linked_same_destination": 1,
    }
    assert linkage["waybills_with_any_exact_key_hit"] == 5
    assert linkage["waybills_with_multiple_f08_rows_of_same_key_and_destination"] == 1
    assert linkage["f08_duplicated_nonblank_keys"] == 2
    assert linkage["f08_rows_without_batch_key"] == 1
    assert linkage["linked_f08_batches"] == 1
    assert summary["cohort_waybills_without_observed_ap_to_j"] == 6


def test_frozen_threshold_sequence_and_batch_counts_keep_distinct_denominators():
    exact = INBOUND + timedelta(hours=48)
    tickets = [
        Waybill("one", "stop", INBOUND, INBOUND),
        Waybill("one", "stop", INBOUND - timedelta(microseconds=1), INBOUND),
        Waybill("one", "stop", INBOUND, INBOUND - timedelta(seconds=1)),
        Waybill("one", "stop", INBOUND, None),
        Waybill("one", "stop", exact + timedelta(hours=1), exact + timedelta(hours=1)),
        Waybill("one", "stop", exact, exact),
        Waybill("one", "stop", INBOUND, exact + timedelta(seconds=1)),
        Waybill("two", "stop", INBOUND, INBOUND),
        Waybill("missing", "stop", INBOUND, INBOUND - timedelta(seconds=1)),
        Waybill("three", "stop", None, INBOUND),
    ]
    departures = [
        Departure(2, "one", "stop", exact),
        Departure(3, "two", "stop", None),
        Departure(4, "three", "stop", exact),
    ]

    summary = _summarize(tickets, departures)
    assert summary["cohort_ap_ao"] == {
        "denominator_waybills": 10, "ap_unobserved": 1, "ao_unobserved": 1,
        "ap_and_ao_comparable": 8, "missing_either_ap_or_ao": 2, "ao_before_ap": 2,
    }
    assert summary["linked_clocks"]["ao_before_ap"] == 1
    assert summary["linked_clocks"]["j_before_ao"] == 2
    assert summary["linked_clocks"]["ap_ao_j_all_observed"] == 6
    assert summary["linked_clocks"]["f08_batches_with_all_three_observations_on_any_linked_waybill"] == 1
    assert summary["cohort_waybills_without_observed_ap_to_j"] == 3

    raw = summary["raw_linked_ap_to_j"]
    assert raw["waybills"] == {
        "observed": 7, "unobserved": 2, "reversed_interval": 1, "excluded_reversed_chain": 0,
        "nonnegative": 6, "strictly_over_48h": 1, "equal_to_48h": 4,
    }
    assert raw["departures_with_any_such_waybill"]["observed"] == 1
    assert raw["departures_with_any_such_waybill"]["unobserved"] == 2
    assert raw["departures_with_any_such_waybill"]["strictly_over_48h"] == 1
    assert raw["departures_with_any_such_waybill"]["equal_to_48h"] == 1

    ordered = summary["sequence_consistent_linked_ap_to_j"]
    assert ordered["waybills"] == {
        "observed": 3, "unobserved": 3, "reversed_interval": 0, "excluded_reversed_chain": 3,
        "nonnegative": 3, "strictly_over_48h": 1, "equal_to_48h": 1,
    }
    assert ordered["departures_with_any_such_waybill"]["excluded_reversed_chain"] == 1
    assert ordered["departures_with_any_such_waybill"]["observed"] == 1


def test_signed_and_nonnegative_linear_quantiles_and_empty_subset():
    departure = Departure(2, "batch", "stop", INBOUND)
    tickets = [Waybill("batch", "stop", INBOUND - timedelta(hours=hours), None) for hours in (-8, 2, 12)]

    summary = _summarize(tickets, [departure])
    raw = summary["raw_linked_ap_to_j"]
    assert raw["observed_signed_quantiles"] == {"p50_hours": 2, "p95_hours": 11}
    assert raw["observed_nonnegative_quantiles"] == {"p50_hours": 7, "p95_hours": 11.5}
    assert summary["sequence_consistent_linked_ap_to_j"]["observed_signed_quantiles"] == {
        "p50_hours": None, "p95_hours": None,
    }


def test_reader_pins_workbook_hash_column_positions_and_original_row_numbers(tmp_path):
    path = tmp_path / "synthetic.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "source"
    for row in (("key", "ignored", "destination"), ("batch", "private", "stop"),
                ("selected", "private", "other")):
        sheet.append(row)
    book.save(path)
    book.close()
    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    assert list(_selected_columns("F-test", path, sha, "source", {1: "key", 3: "destination"}, {3})) == [
        (3, ("selected", "other")),
    ]
    with pytest.raises(ValueError, match="workbook hash mismatch F-test"):
        list(_selected_columns("F-test", path, "0" * 64, "source", {1: "key"}))
    with pytest.raises(ValueError, match="column mismatch F-test"):
        list(_selected_columns("F-test", path, sha, "source", {2: "key"}))
