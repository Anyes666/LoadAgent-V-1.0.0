"""Static transport and accounting bounds for the Linyi research cohort.

Each number assumes that the stated cohort must be covered in full. A finite
bound does not certify a packing, a service schedule or an actual release.
"""

from collections import Counter, defaultdict
from math import prod


END_MM = 150
GAP_MM = 50
BASIS = {
    "freightFen": "登记合计运费代理",
    "netFreightFen": "登记净运费代理，扣减口径待核",
    "settledLineFen": "结算干线费规模对照，非收入",
}


def _int(value, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("invalid capacity, measure or threshold")
    return value


def _ceil(value, capacity):
    return (value + capacity - 1) // capacity


def _label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing research lane, stop or carrier")
    return value


def _tickets(tickets, fees):
    seen = set()
    for bill in tickets:
        key = bill["id"]
        if key in seen:
            raise ValueError("duplicate ticket")
        seen.add(key)
        units = bill["units"]
        families = {_label(unit["carrier"]) for unit in units}
        if len(families) > 1:
            raise ValueError("a whole ticket must have one carrier family")
        dims = [tuple(_int(x, minimum=1) for x in unit["mm"]) for unit in units]
        if any(len(dim) != 3 for dim in dims):
            raise ValueError("invalid handling unit dimensions")
        mass = sum(_int(unit["grossG"], minimum=1) for unit in units)
        amounts = {field: fees.get(key, {}).get(field) for field in BASIS}
        ticket_gross = fees.get(key, {}).get("reportedTicketFen")
        if any(value is not None and type(value) is not int
               for value in (*amounts.values(), ticket_gross)):
            raise ValueError("recorded amounts must be integer fen or null")
        yield {
            "lane": _label(bill["lane"]),
            "stop": _label(bill["stop"]),
            "carrier": next(iter(families), None),
            "with_units": bool(units) and bill["kind"] != "HOLD",
            "amounts": amounts,
            "ticket_gross": ticket_gross,
            "pieces": _int(bill["pieces"]),
            "net_g": _int(bill["weightG"]),
            "declared_mm3": _int(bill["declaredMm3"]),
            "units": len(units),
            "gross_g": mass,
            "outer_mm3": sum(prod(dim) for dim in dims),
            "row_mm": sum(dim[0] + GAP_MM for dim in dims),
            "max_unit_mm": tuple(map(max, zip(*dims))) if dims else (0, 0, 0),
        }


def _vehicle(vehicle, max_units, layers):
    length, width, height = (_int(value, minimum=1) for value in vehicle["mm"])
    door_width, door_height = (_int(value, minimum=1) for value in vehicle["door_mm"])
    _int(length - 2 * END_MM, minimum=1)
    return {
        "usable_unit_mm": (length - 2 * END_MM, min(width, door_width), min(height, door_height)),
        "gross_g": _int(vehicle["payload_g"], minimum=1),
        "outer_mm3": _int(vehicle["limit_mm3"], minimum=1),
        "row_mm": layers * (length - 2 * END_MM + GAP_MM),
        "units": max_units,
    }


def _not_fit(bill, vehicle):
    failures = [
        name for name, actual, limit in zip(
            ("unit_length", "unit_width_or_door", "unit_height_or_door"),
            bill["max_unit_mm"], vehicle["usable_unit_mm"], strict=True
        ) if actual > limit
    ]
    return failures + [
        key for key in ("units", "gross_g", "outer_mm3", "row_mm")
        if bill[key] > vehicle[key]
    ]


def _profile(rows, vehicles, *, declared=False):
    totals = {key: sum(row[key] for row in rows) for key in ("pieces", "net_g", "declared_mm3")}
    if declared:
        quantity = {"gross_g": totals["net_g"], "outer_mm3": totals["declared_mm3"]}
        impossible = 0
        reasons = {}
    else:
        quantity = {key: sum(row[key] for row in rows) for key in ("units", "gross_g", "outer_mm3", "row_mm")}
        impossible = sum(all(_not_fit(row, v) for v in vehicles) for row in rows)
        reasons = (dict(Counter(reason for row in rows for reason in _not_fit(row, vehicles[0])))
                   if len(vehicles) == 1 else {})
        totals.update(quantity)
    components = {
        key: _ceil(value, max(v[key] for v in vehicles)) for key, value in quantity.items()
    }
    lower = max(int(bool(rows)), *components.values())
    return dict(
        orders=len(rows), totals=totals, capacity_components=components,
        capacity_lower_bound=lower, minimum_vehicles=None if impossible else lower,
        impossible_whole_tickets=None if declared else impossible,
        impossibility_reasons=reasons,
    )


def _amounts(values):
    known = [amount for amount in values if amount is not None]
    return dict(known_amount_fen=sum(known), missing_orders=len(values) - len(known),
                total_fen=sum(known) if len(known) == len(values) else None)


def _finance(rows, field, minimum, target):
    values = [row["amounts"][field] for row in rows]
    amounts = _amounts(values)
    total = amounts["total_fen"]
    required = minimum * target if minimum is not None else None
    budget = total - required if total is not None and required is not None else None
    return dict(
        **amounts,
        required_at_vehicle_lower_bound_fen=required,
        max_vehicles_at_zero_quote=None if total is None else max(0, total) // target,
        max_vehicles_using_only_positive_amounts=(
            None if total is None else sum(max(0, value) for value in values) // target
        ),
        quote_budget_at_vehicle_lower_bound_fen=budget,
        min_additional_amount_fen=None if budget is None else max(0, -budget),
    )


def _partition(rows, keys, vehicles, target, *, declared=False):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in keys)].append(row)
    if not keys:
        groups[()] = rows
    records = []
    for label, subset in sorted(groups.items()):
        values = _profile(subset, vehicles, declared=declared)
        finance = {field: _finance(subset, field, values["minimum_vehicles"], target) for field in BASIS}
        records.append(dict(
            group=dict(zip(keys, label, strict=True)), **values, finance=finance,
            reported_ticket_gross=_amounts([row["ticket_gross"] for row in subset]),
        ))

    def finance_summary(field):
        items = [record["finance"][field] for record in records]
        known = sum(item["min_additional_amount_fen"] for item in items
                    if item["min_additional_amount_fen"] is not None)
        incomplete = sum(item["min_additional_amount_fen"] is None for item in items)
        limits = [item["max_vehicles_at_zero_quote"] for item in items]
        return dict(
            max_vehicles_at_zero_quote=None if any(limit is None for limit in limits) else sum(limits),
            groups_short_at_zero_quote=sum(
                item["min_additional_amount_fen"] is not None and item["min_additional_amount_fen"] > 0
                for item in items
            ),
            groups_below_one_target=sum(limit == 0 for limit in limits),
            groups_with_missing_amount=sum(item["missing_orders"] > 0 for item in items),
            groups_without_finite_shortfall=incomplete,
            known_computable_min_additional_amount_fen=known,
            min_additional_amount_fen=None if incomplete else known,
        )

    impossible = sum(record["minimum_vehicles"] is None for record in records)
    lower = sum(record["capacity_lower_bound"] for record in records)
    return dict(
        orders=len(rows), group_count=len(records), structurally_impossible_groups=impossible,
        capacity_lower_bound=lower, minimum_vehicles=None if impossible else lower,
        finance={field: finance_summary(field) for field in BASIS}, groups=records,
    )


def _coverage(rows, vehicles, target, *, declared=False):
    groupings = {"network": (), "by_line": ("lane",), "by_point": ("lane", "stop")}
    if not declared:
        groupings["by_point_family"] = ("lane", "stop", "carrier")
    return {
        label: _partition(rows, keys, vehicles, target, declared=declared)
        for label, keys in groupings.items()
    }


def bounds(tickets, fees, vehicles, *, max_units=7, target_fen=300000):
    """Summarize registered obligations and modeled, non-held handling units.

    Registered volume is used as a scenario proxy for space demand. Handling
    units use their model envelopes and gross mass. For a mixed fleet, separate
    resources may take their maxima from different vehicle types.
    """
    _int(max_units, minimum=1)
    _int(target_fen, minimum=1)
    if not vehicles:
        raise ValueError("at least one reference vehicle is required")
    all_rows = list(_tickets(tickets, fees))
    with_units = [row for row in all_rows if row["with_units"]]
    singles = {key: _vehicle(v, max_units, 1) for key, v in vehicles.items()}
    doubles = {key: _vehicle(v, max_units, 2) for key, v in vehicles.items()}
    return {
        "scope": "静态必要条件，齐套、安全、排程、实际经营放行均未验证",
        "registered_scope": "按登记净重和申报体积假设估算，全体逐票装载可行性未知",
        "with_units_scope": "已建模且未留置的整票，含不能整票装入参照车型的记录",
        "two_layers_scope": "乐观放松，载重、容积和总单元上限不变，只允许两层共计两倍等效排长。上层须另验承压、支撑、车门、装卸和安全",
        "financial_scope": "整组全覆盖、各车同一目标、运价非负的静态必要条件。各列独立，缺额以车数下界和零运价计算，不代表实际毛利",
        "basis": dict(BASIS),
        "parameters": dict(max_units=max_units, target_fen=target_fen, gap_mm=GAP_MM, end_mm=END_MM),
        "excluded_from_with_units": len(all_rows) - len(with_units),
        "registered": _coverage(all_rows, tuple(singles.values()), target_fen, declared=True),
        "with_units": _coverage(with_units, tuple(singles.values()), target_fen),
        "single_row_by_vehicle": {
            key: _coverage(with_units, (vehicle,), target_fen) for key, vehicle in singles.items()
        },
        "two_layers_by_vehicle": {
            key: _coverage(with_units, (vehicle,), target_fen) for key, vehicle in doubles.items()
        },
    }
