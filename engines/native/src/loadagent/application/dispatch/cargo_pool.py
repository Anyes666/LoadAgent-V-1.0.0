"""未发货物池与时效状态机。

每个订单携带 deadline_day（加急 = 到达日；普通 = 到达日 + max_delay_days）。
强制发运集 F(day) = 未发运且 deadline_day <= day 的订单。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def order_volume_m3(order: dict) -> float:
    unit = (
        _f(order.get("unit_length_m"))
        * _f(order.get("unit_width_m"))
        * _f(order.get("unit_height_m"))
    )
    return unit * int(order.get("quantity") or 0)


def order_weight_kg(order: dict) -> float:
    return _f(order.get("unit_weight_kg")) * int(order.get("quantity") or 0)


def order_density_ratio(order: dict) -> float:
    """容重比 r = 体积(m³) / 重量(t)。"""
    w_ton = order_weight_kg(order) / 1000.0
    if w_ton <= 0:
        return 0.0
    return order_volume_m3(order) / w_ton


class CargoPool:
    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}

    def add(self, order: dict) -> None:
        oid = order["order_id"]
        quantity = max(0, int(order.get("quantity") or 0))
        direct_freight = order.get("freight_currency")
        if (
            "_unit_freight_currency" not in order
            and direct_freight not in (None, "")
            and quantity > 0
        ):
            order["_unit_freight_currency"] = _f(direct_freight) / quantity
        deadline = order["arrival_day"] + int(order.get("max_delay_days") or 0)
        order["deadline_day"] = deadline
        order["dispatched_day"] = None
        order["carried_over"] = False
        order["partial_dispatched_pieces"] = int(order.get("partial_dispatched_pieces") or 0)
        self.orders[oid] = order

    def pending(
        self,
        day: int | None = None,
        hour: float | None = None,
    ) -> list[dict]:
        out = [o for o in self.orders.values() if o["dispatched_day"] is None]
        if day is not None:
            if hour is None:
                out = [o for o in out if o["arrival_day"] <= day]
            else:
                current = (int(day), float(hour))
                out = [
                    o
                    for o in out
                    if (
                        int(o.get("arrival_day") or 1),
                        float(o.get("arrival_hour") or 0.0),
                    )
                    <= current
                ]
        return out

    def forced_set(self, day: int, hour: float | None = None) -> list[dict]:
        return [o for o in self.pending(day, hour) if o["deadline_day"] <= day]

    def mark_dispatched(self, order_ids: list[str], day: int) -> None:
        for oid in order_ids:
            o = self.orders[oid]
            o["dispatched_day"] = day
            o["delay_days"] = day - o["arrival_day"]

    def apply_dispatch_quantities(
        self,
        loaded_quantities: dict[str, int],
        day: int,
        *,
        loaded_cargo_ids: Mapping[str, Sequence[str]] | None = None,
    ) -> list[dict]:
        """Apply an actual piece-level dispatch and return shipment snapshots.

        A 3D solver may place only part of an order quantity.  The placed
        pieces are snapshotted for the dispatch record while the remainder
        stays pending under the original order id.  This keeps later pricing,
        deadline checks, and handoff exports consistent with physical cargo.
        """
        if loaded_cargo_ids is not None and not isinstance(loaded_cargo_ids, Mapping):
            raise ValueError("dispatch_cargo_ids_mapping_required")

        operations: list[tuple[str, dict, int, list[str], list[str]]] = []
        for oid, raw_loaded in loaded_quantities.items():
            order = self.orders.get(oid)
            if order is None:
                continue
            original_quantity = int(order.get("quantity") or 0)
            requested = int(raw_loaded)
            loaded = max(0, min(requested, original_quantity))
            if loaded <= 0:
                continue

            raw_current_ids = order.get("cargo_ids")
            if raw_current_ids is None:
                current_ids = [f"{oid}-{index}" for index in range(1, original_quantity + 1)]
            else:
                if isinstance(raw_current_ids, (str, bytes)) or not isinstance(
                    raw_current_ids, Sequence
                ):
                    raise ValueError("dispatch_cargo_ids_order_invalid")
                current_ids = list(raw_current_ids)
                if (
                    len(current_ids) != original_quantity
                    or any(
                        not isinstance(cargo_id, str) or not cargo_id.strip()
                        for cargo_id in current_ids
                    )
                    or len(current_ids) != len(set(current_ids))
                ):
                    raise ValueError("dispatch_cargo_ids_order_invalid")

            supplied_ids = None if loaded_cargo_ids is None else loaded_cargo_ids.get(oid)
            if supplied_ids is None:
                dispatch_ids = current_ids[:loaded]
            else:
                if isinstance(supplied_ids, (str, bytes)) or not isinstance(supplied_ids, Sequence):
                    raise ValueError("dispatch_cargo_ids_invalid")
                dispatch_ids = list(supplied_ids)
                if (
                    requested != loaded
                    or len(dispatch_ids) != loaded
                    or any(
                        not isinstance(cargo_id, str) or not cargo_id.strip()
                        for cargo_id in dispatch_ids
                    )
                    or len(dispatch_ids) != len(set(dispatch_ids))
                    or not set(dispatch_ids) <= set(current_ids)
                ):
                    raise ValueError("dispatch_cargo_ids_invalid")
            remaining_ids = [
                cargo_id for cargo_id in current_ids if cargo_id not in set(dispatch_ids)
            ]
            if len(remaining_ids) != original_quantity - loaded:
                raise ValueError("dispatch_cargo_ids_invalid")
            operations.append((oid, order, loaded, dispatch_ids, remaining_ids))

        if loaded_cargo_ids is not None and any(
            cargo_ids and oid not in loaded_quantities
            for oid, cargo_ids in loaded_cargo_ids.items()
        ):
            raise ValueError("dispatch_cargo_ids_order_unknown")

        snapshots: list[dict] = []
        for oid, order, loaded, dispatch_ids, remaining_ids in operations:
            snapshot = dict(order)
            snapshot["quantity"] = loaded
            snapshot["cargo_ids"] = dispatch_ids
            snapshot["dispatched_day"] = day
            snapshot["delay_days"] = day - int(order.get("arrival_day") or day)
            snapshot["partial_dispatched_pieces"] = 0
            unit_freight = order.get("_unit_freight_currency")
            if unit_freight is not None:
                snapshot["freight_currency"] = _f(unit_freight) * loaded
            snapshots.append(snapshot)

            original_quantity = int(order.get("quantity") or 0)
            if loaded >= original_quantity:
                order["cargo_ids"] = dispatch_ids
                order["dispatched_day"] = day
                order["delay_days"] = snapshot["delay_days"]
            else:
                order["quantity"] = original_quantity - loaded
                order["cargo_ids"] = remaining_ids
                order["partial_dispatched_pieces"] = (
                    int(order.get("partial_dispatched_pieces") or 0) + loaded
                )
                if unit_freight is not None:
                    order["freight_currency"] = _f(unit_freight) * int(order["quantity"])
        return snapshots

    def return_dispatch_quantities(
        self,
        returned_quantities: dict[str, int],
    ) -> dict[str, int]:
        """Return exact physical quantities from a downstream 3D handoff.

        The pool keeps a completed order's final dispatched batch in
        ``quantity`` and earlier partial batches in
        ``partial_dispatched_pieces``.  Returning only the unplaced pieces
        reconstructs a pending remainder without rolling back pieces that the
        downstream planner did place.
        """
        returned: dict[str, int] = {}
        for oid, raw_quantity in returned_quantities.items():
            order = self.orders.get(oid)
            if order is None:
                continue
            requested = max(0, int(raw_quantity))
            if requested <= 0:
                continue

            current = int(order.get("quantity") or 0)
            partial = int(order.get("partial_dispatched_pieces") or 0)
            if order.get("dispatched_day") is not None:
                dispatched = current + partial
                quantity = min(requested, dispatched)
                if quantity <= 0:
                    continue
                order["quantity"] = quantity
                order["partial_dispatched_pieces"] = dispatched - quantity
                order["dispatched_day"] = None
                order["delay_days"] = None
            else:
                quantity = min(requested, partial)
                if quantity <= 0:
                    continue
                order["quantity"] = current + quantity
                order["partial_dispatched_pieces"] = partial - quantity
            unit_freight = order.get("_unit_freight_currency")
            if unit_freight is not None:
                order["freight_currency"] = _f(unit_freight) * int(order["quantity"])
            order["returned_3d"] = True
            returned[oid] = quantity
        return returned

    def return_orders(self, order_ids: list[str]) -> int:
        """3D 未装件回流：已发运订单退回待配池参与后续匹配（deadline 不变，标记 returned_3d）。

        返回实际回流的单数；未发运过的订单忽略。回流后加急/滞留到期口径由 check_orders
        如实判定（到期未发即违约，不掩盖）。
        """
        quantities: dict[str, int] = {}
        for oid in order_ids:
            o = self.orders.get(oid)
            if o is None:
                continue
            dispatched = int(o.get("partial_dispatched_pieces") or 0)
            if o.get("dispatched_day") is not None:
                dispatched += int(o.get("quantity") or 0)
            if dispatched > 0:
                quantities[oid] = dispatched
        return len(self.return_dispatch_quantities(quantities))

    def rollover(self, day: int) -> dict:
        """日末结转：当日到达仍未发运的普通订单转入次日滞留（carried_over）。"""
        carried = 0
        urgent_left = 0
        for o in self.orders.values():
            if o["dispatched_day"] is None and o["arrival_day"] == day:
                if o.get("must_ship_same_day") or o.get("urgent") or o.get("fresh"):
                    urgent_left += 1
                else:
                    o["carried_over"] = True
                    carried += 1
        return {"carried_over": carried, "urgent_left": urgent_left}

    def conservation(self) -> dict:
        arrived = len(self.orders)
        dispatched = sum(1 for o in self.orders.values() if o["dispatched_day"] is not None)
        pending = arrived - dispatched
        return {"arrived": arrived, "dispatched": dispatched, "pending": pending}

    def piece_conservation(self) -> dict:
        """Return physical-piece conservation, including partial dispatches."""
        arrived = sum(
            int(o.get("quantity") or 0) + int(o.get("partial_dispatched_pieces") or 0)
            for o in self.orders.values()
        )
        dispatched = sum(
            int(o.get("quantity") or 0)
            for o in self.orders.values()
            if o.get("dispatched_day") is not None
        ) + sum(int(o.get("partial_dispatched_pieces") or 0) for o in self.orders.values())
        pending = sum(
            int(o.get("quantity") or 0)
            for o in self.orders.values()
            if o.get("dispatched_day") is None
        )
        return {"arrived": arrived, "dispatched": dispatched, "pending": pending}
