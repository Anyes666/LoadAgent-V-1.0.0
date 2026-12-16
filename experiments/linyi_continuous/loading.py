"""C1 定序单车装载。仅处理上游已按目的地、齐货条件分组的 CHECK 票。

装具外廓单层落地，原封散件在同一列按箱交接。质心按具内均匀质量估算。
返回的秒数不含排队、倒车、开厢、系固和门检。通过不代表实车放行。
"""
from experiments.linyi_service import box_cycles, strip


def _units(order):
    """模板可跨票复用。只在本次计划中重建装具键，保留原模板号。"""
    key = order["id"]
    seen = set()
    cursor = 1
    for i, unit in enumerate(order["units"], 1):
        template = unit["id"]
        if not isinstance(template, str) or not template.strip() or template in seen:
            raise ValueError("票内 unit.id 缺失或重复")
        seen.add(template)
        if (any(type(unit[k]) is not int or unit[k] <= 0 for k in ("first", "last", "pieces"))
                or unit["first"] != cursor or unit["last"] != cursor + unit["pieces"] - 1):
            raise ValueError("票内装具件序不连续")
        cursor = unit["last"] + 1
        if "netG" in unit and unit["grossG"] != unit["netG"] + unit["tareG"]:
            raise ValueError("装具毛重与净重、皮重不符")
        yield dict(unit, id=f"{key}:{i}", order_id=key, template_id=template,
                   kind=order.get("kind"))
    if order.get("pieces", cursor - 1) != cursor - 1:
        raise ValueError("装具与整票件数不符")


def _placement(unit, position):
    uid, x, y, z = position
    times = unit["times"]
    form = unit["kind"] == "FORM" or (unit["kind"] is None and "FORM_LOAD" in times)
    position_s = times["POSITION"]
    present_s = times["FORM_PRESENT" if form else "PRESENT"]
    base_s = times["FORM_LOAD" if form else "LOAD"]
    if any(type(v) is not int or v <= 0 for v in (position_s, present_s, base_s)):
        raise ValueError("装具对位、交接或进厢秒数无效")
    # C1 每箱独立往返，按装具中心至门口距离每开始一米加 3 秒。
    travel_s = 3 * ((2 * x + unit["mm"][0] + 1999) // 2000)
    load_return_s = (64 if unit["carrier"] == "LOOSE" else base_s) + travel_s
    steps = [dict(first=first, last=last, z_mm=bottom, top_mm=top, position_s=position_s,
                  present_s=present_s, load_return_s=load_return_s)
             for first, last, bottom, top in box_cycles.plan(unit)]
    return dict(order_id=unit["order_id"], unit_id=uid, template_id=unit["template_id"],
                carrier=unit["carrier"], mm=list(unit["mm"]), x_mm=x, y_mm=y, z_mm=z,
                lift_mm=unit["liftMm"], mass_g=unit["grossG"], first=unit["first"],
                last=unit["last"], cycles=len(steps), steps=steps,
                load_s=len(steps) * (position_s + present_s + load_return_s))


def plan(waiting, truck):
    """返回最长合规整票前缀或 None。格式异常抛错，不改输入、不跳票、不转向。"""
    units = []
    ends = []
    seen = set()
    positions = []
    for order in waiting:
        key = order["id"]
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("装车票 id 缺失或重复")
        seen.add(key)
        if order.get("hard") or order.get("kind") == "HOLD" or not order["units"]:
            break
        units.extend(_units(order))
        layout = strip.pack(units, truck)
        if layout is None:
            # C1 不回填，继续追加不会消除已有的超限。
            break
        ends.append(len(units))
        positions = layout["placements"]

    # 原始排位不受后缀影响。仅整车居中和质心随前缀变化，不能用短前缀的
    # 质心否决更长前缀。每次截到整票边界后重新居中，复核进出扫掠与投影。
    for count in range(len(ends), 0, -1):
        end = ends[count - 1]
        cargo = units[:end]
        centered = strip.center_block(cargo, truck, positions[:end])
        projection = strip.projected(cargo, truck, centered)
        if not projection["centered"]:
            continue
        placements = [_placement(u, p) for u, p in zip(cargo, centered, strict=True)]
        return dict(count=count, placements=placements, projection=projection,
                    mass_g=sum(u["grossG"] for u in cargo),
                    volume_mm3=sum(a*b*c for a, b, c in (u["mm"] for u in cargo)),
                    area_mm2=sum(u["mm"][0] * u["mm"][1] for u in cargo),
                    load_s=sum(p["load_s"] for p in placements),
                    cycles=sum(p["cycles"] for p in placements))
    return None
