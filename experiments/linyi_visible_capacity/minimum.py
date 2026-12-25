"""已知未发队列的整票车次下界。只接收当前可见切片，不读取历史或完整班表。"""

from collections.abc import Mapping, Sequence

from experiments.linyi_public_fifo.inputs import DAY, Case, require
from experiments.linyi_service_margin.relaxed import prepare


def _ceil_div(number, capacity):
    return (number + capacity - 1) // capacity


def _pooled(model):
    """忽略分票、单箱尺寸和时钟。沿用 prepare 验过的同型层数与底面积。"""
    mass = volume = area = 0
    counts = {}
    for _, weight, cube, _, types in model.orders[1:]:
        mass += weight
        volume += cube
        for kind, count, base, layers in types:
            old = counts.get(kind, 0)
            counts[kind] = old + count
            area += base * (_ceil_div(old + count, layers) - _ceil_div(old, layers))
    return max(_ceil_div(mass, model.payload), _ceil_div(volume, model.volume),
               _ceil_div(area, model.floor))


def _prepare_visible(case, scans, c, first_slot):
    n = len(case.customers)
    require(type(case.count) is int and case.count >= 0, "count 必须是非负整数")
    require(type(first_slot) is int and first_slot >= 0, "first_slot 必须是非负整数")
    require(isinstance(scans, Sequence) and len(scans) == n and all(type(s) is int and s >= 0 for s in scans)
            and list(scans) == sorted(scans), "scans 必须逐票提供非递减的非负整数秒")
    require(isinstance(c, Mapping), "时钟 c 必须为映射")
    for field in ("step", "due", "ready", "response", "gate", "work", "each"):
        require(field in c, f"时钟 c 缺少 {field}")
    require(isinstance(case.vehicle, Sequence) and len(case.vehicle) == 4, "vehicle 必须提供长宽高与载重")
    require(all(type(i) is int for i in (*case.customers, *case.ledger)), "票号必须是整数")
    require(all(isinstance(row, Sequence) and all(type(x) is int for x in row) for row in case.ledger.values()),
            "ledger 数量、重量与体积必须是整数")
    kinds = {}
    for row in case.customers.values():
        require(isinstance(row, Mapping), "customers 每票需求必须为映射")
        for k in row:
            if k in kinds:
                continue
            require(k in case.kinds, f"缺少箱型 {k}")
            kinds[k] = case.kinds[k]
            require(isinstance(kinds[k], Sequence) and len(kinds[k]) == 6, f"箱型 {k} 应有六个字段")
            fragile = kinds[k][4]
            require(type(fragile) is int and fragile in (0, 1), f"箱型 {k} 易碎标记须为 0 或 1")

    # 非空发车最多 n 次。prepare 还检查尺寸、票单一致性和全队作业严格短于班距。
    return prepare(case._replace(count=n, kinds=kinds), c)


def analyze(case: Case, scans, c, first_slot):
    """返回 pooled、volume、area 三个下界及 area 的一条最少车次排程。

    scans 为按票号 1..n 非递减的原始登记秒数，包括已知预告。first_slot
    是首个可用零基班号。每次发运必带队首，最多跳过一票，须发完所有票。
    车额仅用于判定 SHORT。OPEN 仍须另行验证三维装载和其他业务条件。
    """
    model = _prepare_visible(case, scans, c, first_slot)
    # 一起平移登记和截止，旧票的相对登记秒允许为负。旧求解器先向下取整
    # 再扣一班，故日历上端多留一个完整班距。逐票实际截止始终不变。
    origin = first_slot * c["step"]
    relative = [s - origin for s in scans]
    deadlines = [s + c["due"] for s in relative]
    days = max(0, (relative[-1] + c["step"]) // DAY + 1) if relative else 0
    volume = model.solve(relative, days, deadlines, "volume")
    area = model.solve(relative, days, deadlines, "area")
    if area is None:
        state, plan = "IMPOSSIBLE", []
    else:
        state = "SHORT" if area["trips"] > case.count else "OPEN"
        plan = [[first_slot + row["slot"], row["tickets"]] for row in area["loads"]]
    return dict(pooled=_pooled(model), volume=None if volume is None else volume["trips"],
                area=None if area is None else area["trips"], plan=plan, state=state)
