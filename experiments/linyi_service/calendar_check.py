"""用齐货时钟独立重建 LY-SVC-1.0 的整票车单、取供号位和装车外廓。"""

from dataclasses import dataclass

from .strip import center_block, pack, projected


def _label(value):
    return type(value) is str and bool(value) and value == value.strip()


def _index(rows, field):
    if type(rows) is not list:
        raise ValueError(f"{field} 应为数组")
    indexed = {}
    for row in rows:
        key = row.get("id") if type(row) is dict else None
        if not _label(key) or key in indexed:
            raise ValueError(f"{field} 记录键缺失或重复")
        indexed[key] = row
    return indexed


def _pending(orders, bills, span):
    if orders.keys() != bills.keys():
        raise ValueError("齐货记录与输入票未一一对应")
    pending, seen_units = [], set()
    for key, bill in bills.items():
        order = orders[key]
        units, hard = bill.get("units"), bill.get("hard", False)
        side, stop, kind = bill.get("side"), bill.get("stop"), bill.get("kind")
        if (side not in ("A", "B") or not _label(stop) or not _label(kind) or type(hard) is not bool
                or type(units) is not list or order.get("kind", kind) != kind):
            raise ValueError("输入票分源、站点、类型或载具清单无效")
        for unit_id in _index(units, "units"):
            if unit_id in seen_units:
                raise ValueError("同一装车单元出现在多张输入票")
            seen_units.add(unit_id)

        if "ready" not in order or "trip" not in order:
            raise ValueError("齐货或车次字段缺失")
        ready, trip = order["ready"], order["trip"]
        if hard or not units:
            if ready is not None or trip is not None:
                raise ValueError("硬拦截或无货票出现齐货或发运记录")
            continue
        if type(ready) is not int or ready < 0 or not _label(trip):
            raise ValueError("有货准运票缺失有效齐货或发运记录")
        pending.append(((ready // span + 1) * span, ready, key))
    return sorted(pending)


@dataclass
class _Manifest:
    close: int
    stop: str
    orders: list
    units: list
    plan: dict


def _manifests(pending, bills, vehicle, mix):
    manifests, tails = [], {}
    for close, _, key in pending:
        bill = bills[key]
        stop, units = bill["stop"], bill["units"]
        group = (close, stop, None if mix else bill["side"])
        last = tails.get(group)
        if last is not None:
            combined = last.units + units
            plan = pack(combined, vehicle)
            if plan is not None:
                last.orders.append(key)
                last.units, last.plan = combined, plan
                continue

        plan = pack(units, vehicle)
        if plan is None:
            raise ValueError("单票货物无法按固定顺序整票装入")
        manifest = _Manifest(close, stop, [key], units, plan)
        manifests.append(manifest)
        tails[group] = manifest
    return manifests


def inspect_calendar(orders, bills, trips, scenario, vehicle, calendar):
    """按新场景的货源规则复算车单并返回逐车质量投影，记录不符时抛出 ValueError。"""
    if any(type(item) is not dict for item in (scenario, vehicle, calendar)):
        raise ValueError("情景、车型与供给日历应为字典")
    span, mix = scenario.get("closeS"), scenario.get("mix")
    step, offers = calendar.get("stepS"), calendar.get("offers")
    if (any(type(n) is not int or n <= 0 for n in (span, step, offers))
            or span % step or type(mix) is not bool):
        raise ValueError("关单周期、货源混车规则或供给日历无效")

    orders, bills = _index(orders, "orders"), _index(bills, "bills")
    trips = _index(trips, "trips")
    pending = _pending(orders, bills, span)
    manifests = _manifests(pending, bills, vehicle, mix)
    if len(manifests) != len(trips):
        raise ValueError("车次总数与整票分车复算不符")

    projections, cursor = {}, 0
    for ordinal, (manifest, trip) in enumerate(zip(manifests, trips.values()), 1):
        trip_id = f"V{ordinal:04d}"
        units, plan = manifest.units, manifest.plan
        slot = max(cursor, (manifest.close // step - 1) * offers)
        cursor = slot + 1
        expected = dict(close=manifest.close, slot=slot, call=(slot // offers + 1) * step,
                        depthMm=plan["depthMm"], outerMm3=plan["outerMm3"], grossG=plan["grossG"])
        if any(type(trip.get(k)) is not int or trip[k] != v for k, v in expected.items()):
            raise ValueError(f"{trip_id} 关单、供给号位或装载汇总不符")
        if (trip["id"] != trip_id or trip.get("stop") != manifest.stop
                or trip.get("orders") != manifest.orders or trip.get("units") != [u["id"] for u in units]
                or any(orders[key]["trip"] != trip_id for key in manifest.orders)):
            raise ValueError(f"{trip_id} 车次、站点、整票顺序或装车单元不符")
        placements = trip.get("placements")
        if placements != center_block(units, vehicle, plan["placements"]):
            raise ValueError(f"{trip_id} 装车坐标与固定顺序居中复算不符")
        # projected 内部按实报坐标检查进厢、支撑及逆序退出。
        projections[trip_id] = projected(units, vehicle, placements)
    return projections
