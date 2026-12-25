"""Validate a six-arm trace against the archived decision rules and loading audit."""

from dataclasses import fields
from types import FunctionType

from experiments.linyi_floor_check.review import review
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import require


RESULT_FIELDS = {field.name for field in fields(Result)}


def validate(case, scans, days, clock, arm, events, candidates, budget):
    """Consume and audit each manifest when the independent review first needs it."""
    require(type(candidates) is list, "candidate journal")
    cursor = 0

    def recorded(same_case, order):
        nonlocal cursor
        require(same_case is case and cursor < len(candidates), "missing candidate check")
        entry = candidates[cursor]
        require(type(entry) is dict and entry.keys() == {"tickets", "ns", "result"}, "candidate fields")
        tickets = entry["tickets"]
        require(type(tickets) is list and all(type(ticket) is int for ticket in tickets)
                and tuple(tickets) == order, "candidate order or coverage changed")
        require(type(entry["ns"]) is int and entry["ns"] >= 0, "candidate time record")
        data = entry["result"]
        require(type(data) is dict and data.keys() == RESULT_FIELDS, "candidate result fields")
        result = Result(**data)
        require(result.layout is None or (type(result.layout) is list and all(
            type(box) is list and len(box) == 9 and all(type(value) is int for value in box)
            for box in result.layout
        )), "candidate layout record")
        audit_result(case, order, result, budget)
        cursor += 1
        return result.contract()

    # The archived reviewer reconstructs each decision from the revealed queue
    # and caches layout queries. Only the source of each layout result changes.
    independent = FunctionType(review.__code__, {**review.__globals__, "reproduce": recorded})
    stats = independent(case, scans, days, clock, arm, events)
    require(cursor == len(candidates), "unused candidate check")
    return stats
