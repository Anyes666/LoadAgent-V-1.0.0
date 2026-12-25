"""Portable, synthetic R32/R33 method checks. This script reads no business files."""
from collections import Counter
from decimal import Decimal
import hashlib
import hmac
from pathlib import Path
from types import SimpleNamespace
import runpy
import secrets
import sys

audit = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("audit_methods.py"))))


def pseudonym(key, role, value):
    """Opaque role-specific joins within one authorized scope. Do not export the key."""
    if role not in {"ticket", "batch", "site", "vehicle"} or len(key) < 32:
        raise ValueError("invalid scope or key length")
    text = audit.clean(value)
    if not text:
        return ""
    return role + "-" + hmac.new(key, (role + "|" + text).encode("utf8"), hashlib.sha256).hexdigest()[:24]


def inspect_batch(head, tickets):
    """Demonstrate four quantity checks, node checks and nondecreasing event times."""
    if not head["batch"]:
        raise ValueError("missing batch key")
    rows = [r for r in tickets if r["batch"] == head["batch"]]
    keys = [r["ticket"] for r in rows]
    if not keys or not all(keys) or len(set(keys)) != len(keys):
        return "NO_UNIQUE_DETAIL"
    if len(keys) != head["tickets"]:
        return "COUNT_GAP"
    for field, tol in (("pieces", "0"), ("kg", "0.1"), ("m3", "0.001")):
        values = [audit.decimal(r[field]) for r in rows]
        target = audit.decimal(head[field])
        if None in values or target is None:
            return "MISSING_QUANTITY"
        if abs(sum(values) - target) > Decimal(tol):
            return "QUANTITY_GAP"
    for row in rows:
        if not all(row[key] and row[key] == head[key] for key in ("origin", "destination")):
            return "NODE_UNCONFIRMED"
    for row in rows:
        times = [audit.clock(row[key] or "") for key in ("open", "received", "loaded")]
        times.append(audit.clock(head["depart"] or ""))
        if None in times or times != sorted(times):
            return "CLOCK_UNCONFIRMED"
    return "REPORT_ONLY"


def check():
    require = audit.require
    key = secrets.token_bytes(32)
    name = pseudonym(key, "ticket", "A")
    require(name == pseudonym(key, "ticket", " A "), "unstable join")
    require(name != pseudonym(key, "batch", "A"), "roles conflated")
    require(pseudonym(key, "ticket", None) == "", "empty key was joined")
    row = dict(batch="X", ticket="A", pieces=2, kg="100", m3="3", origin="O", destination="D",
               open="2000-01-01 07:00", received="2000-01-01 08:00", loaded="2000-01-01 08:20")
    head = dict(batch="X", tickets=1, pieces=2, kg="100.1", m3="3.001", origin="O",
                destination="D", depart="2000-01-01 08:20")
    checks = [
        (head, [row], "REPORT_ONLY"), (head, [], "NO_UNIQUE_DETAIL"),
        (head, [row, row], "NO_UNIQUE_DETAIL"), (dict(head, tickets=2), [row], "COUNT_GAP"),
        (head, [dict(row, kg="")], "MISSING_QUANTITY"),
        (head, [dict(row, kg="99.999")], "QUANTITY_GAP"),
        (head, [dict(row, destination="E")], "NODE_UNCONFIRMED"),
        (head, [dict(row, loaded="2000-01-01 07:50")], "CLOCK_UNCONFIRMED"),
        (head, [dict(row, received=None)], "CLOCK_UNCONFIRMED"),
    ]
    for vehicle, records, expected in checks:
        require(inspect_batch(vehicle, records) == expected, expected)
    duration = audit.duration_profile([-1, 0, 100, 86401])
    require(duration["negative"] == 1 and duration["at_most_24h"] == 2, "duration")
    numbers = [SimpleNamespace(fields={"v": v}) for v in ["1", "2"]]
    require(audit.canonical(numbers, ["v"])[1] == "multiple_values", "conflicts")
    require(audit.profile([None, Decimal(2), Decimal(4)], 3)["median"] == 3, "quartile")
    require(audit.known_sum([None, None]) == (0, None), "missing money")
    require(audit.known_sum([None, audit.money("0", "synthetic")]) == (1, 0), "known zero")
    require(audit.result(audit.delta(None, Decimal(0))) == "NOT_COMPARABLE", "missing result")
    require(audit.result(Decimal("0.01")) == "MATCH", "cent boundary")
    require(audit.result(Decimal("0.011")) == "MISMATCH", "cent excess")
    try:
        audit.money("NaN", "synthetic")
    except ValueError:
        pass
    else:
        raise ValueError("nonfinite money accepted")
    summary, _ = audit.summarize_gap(
        [dict(linked_tickets=1, head_tickets=2, all_four="False",
              route_and_clocks="False", departure_day="SYNTHETIC")], {}, {})
    require(summary["gap_tickets"] == 1 and summary["strict_batches"] == 0, "gap")
    print("AUDIT_SYNTHETIC_PASS", dict(Counter(expected for _, _, expected in checks)))


def check_groups():
    import pandas as pd

    groups = [("A", True, True), ("A", False, False), ("B", True, False),
              ("B", True, False), ("B", False, True), ("C", False, True)]
    frame = pd.DataFrame(groups, columns=["origin", "direct", "negative"])
    frame["destination"] = "Z"
    result, _ = audit.common_support(frame, "synthetic", ["origin", "destination"])
    audit.require(result["joint_strata"] == 2, "common support")
    audit.require(abs(result["full_rate_difference"] + 1/3) < 1e-10, "rate difference")
    print("AUDIT_GROUPS_PASS")


if __name__ == "__main__":
    check()
    if "--groups" in sys.argv:
        check_groups()
