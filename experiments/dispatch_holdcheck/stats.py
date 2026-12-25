"""Paired summaries for the reserved freight sources and both clock segments."""

from collections import defaultdict
from collections.abc import Mapping
from fractions import Fraction
from statistics import median


LEVELS = (3, 100)
HORIZONS = range(6)
PAIRS = (("R", "F"), ("R", "W"), ("R", "G"), ("F", "W"), ("F", "G"))
METHODS = ("R", *(f"{name}{h}" for name in "FWG" for h in HORIZONS))
TICKETS = 60
MIN_BOTH_SOURCES = 10


def _validate(records):
    for batch, record in records.items():
        if not isinstance(batch, str) or len(batch) < 2 or batch[-1] not in "AB":
            raise ValueError(f"invalid batch key {batch!r}")
        if type(record["level"]) is not int or record["level"] not in LEVELS:
            raise ValueError(f"{batch}: level must be 3 or 100")
        if type(record["clean"]) is not bool:
            raise ValueError(f"{batch}: clean must be boolean")

        methods = record["methods"]
        missing = set(METHODS) - methods.keys()
        if missing:
            raise ValueError(f"{batch}: missing methods {', '.join(sorted(missing))}")
        for name in METHODS:
            result = methods[name]
            for key in ("trips", "unsent", "late"):
                if type(result[key]) is not int or result[key] < 0:
                    raise ValueError(f"{batch}/{name}: {key} must be a nonnegative integer")
            exits = result["exit"]
            if not isinstance(exits, Mapping) or any(
                type(ticket) is not int or type(sec) is not int for ticket, sec in exits.items()
            ):
                raise ValueError(f"{batch}/{name}: exits must map integer tickets to integer seconds")
            if len(exits) + result["unsent"] != TICKETS or result["late"] > len(exits):
                raise ValueError(f"{batch}/{name}: inconsistent ticket counts")


def _effects(savings_by_source):
    means = [Fraction(sum(savings), TICKETS * len(savings)) for savings in savings_by_source.values()]
    total = sum(means)
    positive = [value for value in means if value > 0]
    loo_min = (total - max(means)) / (len(means) - 1) if len(means) >= 2 else None
    return {
        "mean_saved_seconds": float(total / len(means)) if means else None,
        "median_source_saved_seconds": float(median(means)) if means else None,
        "improved_sources": len(positive),
        "largest_source_positive_share": float(max(positive) / sum(positive)) if positive else None,
        "loo_all_positive": loo_min is not None and loo_min > 0,
        "loo_min_saved_seconds": float(loo_min) if loo_min is not None else None,
    }


def _panel_metrics(pairs):
    metrics = dict.fromkeys((
        "base_complete_batches", "test_complete_batches", "base_unsent", "test_unsent",
        "base_late", "test_late", "base_total_trips", "test_total_trips", "common_batches",
        "base_trips", "test_trips", "added_trip_batches", "added_trips", "earlier_tickets",
        "later_tickets", "extra_unsent", "extra_late",
    ), 0)
    max_delay = None
    savings = defaultdict(list)

    for batch, (base, test) in pairs.items():
        for label, result in (("base", base), ("test", test)):
            metrics[f"{label}_complete_batches"] += result["unsent"] == 0
            metrics[f"{label}_unsent"] += result["unsent"]
            metrics[f"{label}_late"] += result["late"]
            metrics[f"{label}_total_trips"] += result["trips"]

        base_exit, test_exit = base["exit"], test["exit"]
        shared = base_exit.keys() & test_exit.keys()
        deltas = [test_exit[ticket] - base_exit[ticket] for ticket in shared]
        metrics["earlier_tickets"] += sum(delta < 0 for delta in deltas)
        metrics["later_tickets"] += sum(delta > 0 for delta in deltas)
        if deltas:
            max_delay = max(max_delay or 0, max(deltas))
        metrics["extra_unsent"] += len(base_exit.keys() - test_exit.keys())
        metrics["extra_late"] += max(0, test["late"] - base["late"])
        extra_trips = test["trips"] - base["trips"]
        metrics["added_trip_batches"] += extra_trips > 0
        metrics["added_trips"] += max(0, extra_trips)

        if base["unsent"] == test["unsent"] == 0:
            if len(shared) != TICKETS:
                raise ValueError(f"{batch}: complete plans must contain the same {TICKETS} tickets")
            metrics["common_batches"] += 1
            metrics["base_trips"] += base["trips"]
            metrics["test_trips"] += test["trips"]
            savings[batch[:-1]].append(-sum(deltas))

    n_batches = len(pairs)
    return {
        "n_batches": n_batches,
        "n_sources": len({batch[:-1] for batch in pairs}),
        "n_tickets": TICKETS * n_batches,
        **metrics,
        "base_complete_rate": metrics["base_complete_batches"] / n_batches if n_batches else None,
        "test_complete_rate": metrics["test_complete_batches"] / n_batches if n_batches else None,
        "common_sources": len(savings),
        "common_tickets": TICKETS * metrics["common_batches"],
        "max_delay_seconds": max_delay,
        **_effects(savings),
    }


def summarize(records):
    """Return panels in both levels, including rows for empty panels.

    The both panel requires A and B to be complete for both methods after the
    clean filter, within a level and horizon. Vehicle totals and time savings
    use the common complete batches, except the explicitly named total trips.
    Time savings average both segments within a source before weighting each
    source equally. Late comparisons use positive count increases per batch.
    Added vehicles, newly unsent tickets, and time regressions on jointly sent
    tickets are measured across the panel, including incomplete batches.
    """
    _validate(records)
    rows = []
    for level in LEVELS:
        for clean in (0, 1):
            eligible = {
                key: value["methods"] for key, value in sorted(records.items())
                if value["level"] == level and (not clean or value["clean"])
            }
            for h in HORIZONS:
                for before, after in PAIRS:
                    base_key = "R" if before == "R" else f"{before}{h}"
                    test_key = f"{after}{h}"
                    pairs = {key: (methods[base_key], methods[test_key]) for key, methods in eligible.items()}
                    complete = {
                        key for key, (base, test) in pairs.items()
                        if base["unsent"] == test["unsent"] == 0
                    }
                    both = {key[:-1] for key in complete if key[-1] == "A" and key[:-1] + "B" in complete}
                    panels = {
                        "all": pairs,
                        "A": {key: results for key, results in pairs.items() if key[-1] == "A"},
                        "B": {key: results for key, results in pairs.items() if key[-1] == "B"},
                        "both": {key: results for key, results in pairs.items() if key[:-1] in both},
                    }
                    for panel, active in panels.items():
                        rows.append({
                            "level": level,
                            "clean": clean,
                            "panel": panel,
                            "h": h,
                            "pair": f"{before}_{after}",
                            "both_complete_sources": len(both),
                            "enough_both_sources": len(both) >= MIN_BOTH_SOURCES,
                            **_panel_metrics(active),
                        })
    return rows
