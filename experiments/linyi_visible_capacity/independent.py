"""从隔离队列反推最晚可发班次。只验证必要条件，不做三维验装。"""


def _check(condition, field):
    if not condition:
        raise ValueError("独立复核未通过 " + field)


def _ceil(x, unit):
    return -(-x // unit)


def _resources(case, queue):
    """从箱型和原始需求重建各票数据。合并后才对同型件数向上取整。"""
    car = case.vehicle
    base = car.length * car.width
    capacity = (car.payload100, base * car.height, base)
    totals = {}
    pooled = {}
    shapes = {}
    for i in queue:
        boxes = mass = volume = 0
        for k, qty in case.customers[i].items():
            t = case.kinds[k]
            area = t.length * t.width
            pair = t.height * 2 <= car.height and t.mass100 * 100000 <= area * t.bearing7
            fits = (t.height <= car.height and min(t.length, t.width) <= min(car.length, car.width)
                    and max(t.length, t.width) <= max(car.length, car.width))
            shapes[k] = (area, 2 if pair else 1, fits)
            boxes += qty
            mass += qty * t.mass100
            volume += qty * area * t.height
            pooled[k] = pooled.get(k, 0) + qty
        totals[i] = (boxes, mass, volume)

    floor = sum(_ceil(qty, shapes[k][1]) * shapes[k][0] for k, qty in pooled.items())
    bound = max(_ceil(sum(t[1] for t in totals.values()), capacity[0]),
                _ceil(sum(t[2] for t in totals.values()), capacity[1]), _ceil(floor, base))
    return totals, shapes, capacity, bound


def _prune(labels):
    """车少且最晚出发班次不早，可以代替车多的方案。"""
    result = []
    for count, slot in sorted(labels.items()):
        if not result or slot > result[-1][1]:
            result.append((count, slot))
    return result


def _minimum(queue, demand, totals, shapes, capacity, scans, c, first_slot):
    step = c["step"]
    overhead = c["response"] + c["gate"] + c["work"]
    ready = {i: _ceil(scans[i-1] + c["ready"], step) for i in queue}
    sentinel = (max(scans, default=0) + c["due"]) // step + 1
    cache = {(): ([(0, sentinel)], [(0, sentinel)])}

    def visit(q):
        if q in cache:
            return cache[q]
        best = ({}, {})
        deadline = scans[q[0]-1] + c["due"] - overhead
        # gap=0 表示连续装票。其余情况先装 gap 票、留下一票、再装至少一票。
        # 连续前缀已违反重方或时间时，在它之后跳票也无法挽救该前缀。
        longest = 0
        for gap in range(max(1, len(q) - 1)):
            if gap > longest:
                break
            held = q[gap:gap+1] if gap else ()
            chain = q[:gap] + q[gap+1:] if gap else q
            quantities = {}
            boxes = mass = volume = floor = 0
            fits = True
            for size, i in enumerate(chain, 1):
                b, m, v = totals[i]
                boxes += b
                mass += m
                volume += v
                end = (deadline - c["each"] * boxes) // step
                start = max(first_slot, ready[i])
                if mass > capacity[0] or volume > capacity[1] or end < start:
                    break
                if not gap:
                    longest = size
                for k, qty in demand[i].items():
                    area, layers, inside = shapes[k]
                    old = quantities.get(k, 0)
                    quantities[k] = old + qty
                    floor += (_ceil(old + qty, layers) - _ceil(old, layers)) * area
                    fits = fits and inside
                if size <= gap:
                    continue
                child = visit(held + chain[size:])
                for mode in (0, 1):
                    if mode and (floor > capacity[2] or not fits):
                        continue
                    # 后续首班为 s，本车至多在 s-1 班发出。更早的班可空过。
                    for trips, latest in child[mode]:
                        last = min(latest - 1, end)
                        if last >= start and last > best[mode].get(trips + 1, -1):
                            best[mode][trips + 1] = last
        cache[q] = (_prune(best[0]), _prune(best[1]))
        return cache[q]

    return tuple(labels[0][0] if labels else None for labels in visit(queue))


def _replay(plan, queue, demand, totals, shapes, capacity, scans, c, first_slot):
    remaining = list(queue)
    for row in plan:
        _check(isinstance(row, list) and len(row) == 2, "plan 行")
        slot, group = row
        _check(type(slot) is int and slot >= first_slot, "plan 班号")
        _check(isinstance(group, list) and group and all(type(i) is int for i in group), "plan 票号")
        _check(remaining and group[0] == remaining[0] and group == sorted(set(group))
               and set(group) <= set(remaining), "plan 队首、顺序或重复票")
        _check(remaining.index(group[-1]) + 1 - len(group) <= 1, "plan 跳票")
        boxes, mass, volume = map(sum, zip(*(totals[i] for i in group)))
        _check(mass <= capacity[0] and volume <= capacity[1], "plan 重方")
        quantities = {}
        for i in group:
            for k, qty in demand[i].items():
                _check(shapes[k][2], "plan 单箱尺寸")
                quantities[k] = quantities.get(k, 0) + qty
        floor = sum(_ceil(qty, shapes[k][1]) * shapes[k][0] for k, qty in quantities.items())
        _check(floor <= capacity[2], "plan 最低占地")
        call = slot * c["step"]
        exit_time = call + c["response"] + c["gate"] + c["work"] + c["each"] * boxes
        for i in group:
            _check(scans[i-1] + c["ready"] <= call and exit_time <= scans[i-1] + c["due"], "plan 齐备或截止")
            remaining.remove(i)
        first_slot = slot + 1
    _check(not remaining, "plan 漏票")


def audit(case, scans, c, first_slot, answer):
    """车额只影响最终分类。即使超额也要复核最少车数和完整见证。"""
    queue = tuple(range(1, len(scans) + 1))
    _check(set(queue) == set(case.customers), "队列编号")
    _check(all(type(t) is int and t >= 0 for t in scans) and list(scans) == sorted(scans), "登记时刻")
    _check(type(first_slot) is int and first_slot >= 0 and type(case.count) is int and case.count >= 0,
           "起始班或车额")
    _check(all(type(c.get(k)) is int and c[k] >= 0 for k in
               ("step", "ready", "response", "gate", "work", "each", "due")) and c["step"] > 0, "时钟")
    _check(isinstance(answer, dict) and {"pooled", "volume", "area", "state", "plan"} <= answer.keys(),
           "结果字段")
    totals, shapes, capacity, bound = _resources(case, queue)
    volume, area = _minimum(queue, case.customers, totals, shapes, capacity, scans, c, first_slot)
    for key, expected in (("pooled", bound), ("volume", volume), ("area", area)):
        _check(type(answer[key]) is type(expected) and answer[key] == expected, key)
    state = "IMPOSSIBLE" if area is None else "SHORT" if area > case.count else "OPEN"
    _check(answer["state"] == state, "state")
    plan = answer["plan"]
    _check(isinstance(plan, list) and len(plan) == (area or 0), "plan 车次")
    if area is not None:
        _replay(plan, queue, case.customers, totals, shapes, capacity, scans, c, first_slot)
    return True
