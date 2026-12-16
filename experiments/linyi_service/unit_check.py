"""独立复核 LY-SVC 整票守恒、等效件网格和单车名义外廓。"""
from math import prod

from . import strip


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _positive(*values):
    return all(type(v) is int and v > 0 for v in values)


def _triple(values, field):
    _need(isinstance(values, (tuple, list)) and len(values) == 3 and _positive(*values),
          f"{field} 须为三个正整数")
    return tuple(values)


def _profile(b, cfg):
    n, mass, volume = b["pieces"], b["weightG"], b["declaredMm3"]
    low, high = cfg["densityKgM3"]
    _need(min(mass, volume) >= n and low * volume <= mass * 10**6 <= high * volume,
          "等效件分量或整票密度越界")
    article = _triple(b["units"][0].get("articleMm"), "articleMm")
    x, y, z = article
    step = cfg["parcelSideMm"]
    _need(y == z and x in (z, 2 * z) and z % step == 0, "等效件比例或模数不符")
    # 以相邻两个模数的整数体积夹住申报量，避免开立方时的浮点边界。
    _need((x // z) * (z - step)**3 * n < volume <= prod(article) * n,
          "等效件未向上取最小模数")
    tote, loose = cfg["tote"], cfg["loose"]
    if (n <= tote["groupPieces"] and mass <= n * tote["netG"]
            and all(d <= limit for d, limit in zip(article, tote["inside"], strict=True))):
        carrier = "TOTE"
    elif (n <= loose["groupPieces"] and mass <= n * loose["maxPieceG"]
          and max(article) <= loose["maxEdgeMm"]):
        carrier = "LOOSE"
    else:
        carrier = "SKID"
    return article, carrier


def _grid(u, article, carrier, cfg):
    _need(_triple(u.get("articleMm"), "articleMm") == article and u["carrier"] == carrier,
          "等效件尺寸或作业线与整票不符")
    x, y, z = article
    nx, ny, nz = _triple(u.get("grid"), "grid")
    count = u["pieces"]
    used = 1 + (count - 1) // (nx * ny)
    key = {"TOTE": "tote", "LOOSE": "loose", "SKID": "pallet"}[carrier]
    spec = cfg[key]
    _need(used <= nz <= spec["layers"], "网格层数不足或超限")
    _need(u.get("liftMm") == cfg[key + "LiftMm"], "举升高度不符")
    tare = spec["tareG"]
    if carrier == "SKID":
        length, width = spec["outside"]
        edge, gap = spec["edgeMm"], spec["gapMm"]
        for span, pitch, slots in ((length, x + gap, nx), (width, y + gap, ny)):
            _need(slots * pitch <= span - 2 * edge + gap < (slots + 1) * pitch,
                  "托盘网格与边距、间距不符")
        outer = (length, width, spec["baseMm"] + used * z + spec["capMm"])
        _need(outer[2] <= spec["maxHeightMm"] and u["netG"] <= spec["maxNetG"],
              "整托高度或净载超限")
    else:
        _need(nx == ny == 1, "周转箱或散件必须单列")
        if carrier == "TOTE":
            length, width, height = spec["outside"]
            outer = (length, width, count * height)
            tare *= count
        else:
            pad = 2 * spec["lateralMm"]
            outer = (x + pad, y + pad, spec["baseMm"] + count * z + spec["capMm"])
            _need(u["netG"] <= spec["maxColumnG"], "散件列净载超限")
    _need(tuple(u["mm"]) == outer and u["tareG"] == tare, "单元外廓或皮重不符")
    return spec, nx, ny


def _inspect_pieces(b, u, article, carrier, cfg):
    spec, nx, ny = _grid(u, article, carrier, cfg)
    max_grams = spec["netG"] if carrier == "TOTE" else spec["maxPieceG"]
    grams, extra_g = divmod(b["weightG"], b["pieces"])
    volume, extra_v = divmod(b["declaredMm3"], b["pieces"])
    columns = {}
    net = declared = 0
    for offset, index in enumerate(range(u["first"], u["last"] + 1)):
        weight = grams + (index <= extra_g)
        share = volume + (index <= extra_v)
        _need(weight <= max_grams and share <= prod(article), "单件重量或体积超限")
        net += weight
        declared += share
        # 每具从底层重新编号，固定方向逐层铺满。上件须落在同一具同一格的下件上。
        layer, slot = divmod(offset, nx * ny)
        row, col = divmod(slot, ny)
        stack = columns.setdefault((row, col), [])
        _need(len(stack) == layer, "层间支撑缺失")
        stack.append(weight)
        if carrier == "SKID":
            edge, gap = spec["edgeMm"], spec["gapMm"]
            for pos, size, span in zip((row, col), article[:2], u["mm"][:2], strict=True):
                start = edge + pos * (size + gap)
                _need(edge <= start and start + size <= span - edge, "货件越过托盘边距")
    _need((net, declared) == (u["netG"], u["declaredMm3"]), "单元分件净重或体积不符")
    if carrier == "SKID":
        for stack in columns.values():
            above = 0
            for weight in reversed(stack):
                _need(above <= spec["topLoadG"], "同列累计上压超限")
                above += weight
    return sum(map(len, columns.values()))


def check_bill(b, vehicle, cfg):
    """仅 NEW 逐件重建假设网格。旧票检查守恒、外廓与整票装车，HOLD 仅计票面件数。

    通过不代表实物尺寸、实际承压、车辆安全或放行资格已获验证。
    """
    _need(isinstance(b, dict) and isinstance(b.get("id"), str) and b["id"].strip()
          and _positive(b.get("pieces"), b.get("weightG"), b.get("declaredMm3")), "票面数据无效")
    kind, units = b.get("kind"), b.get("units")
    _need(kind in ("HOLD", "AUTO", "FORM", "NEW") and type(b.get("hard")) is bool
          and isinstance(units, list) and all(isinstance(u, dict) for u in units), "票类别或单元无效")
    result = dict(orders=1, units=len(units), pieces=b["pieces"], checkedPieces=0)
    if kind == "HOLD":
        _need(not units, "留置票含装载单元")
        return result
    _need(units and not b["hard"] and not b.get("flags"), "缺少单元或风险票进入装车")
    if kind == "NEW":
        article, carrier = _profile(b, cfg)
    cursor = 1
    net = declared = 0
    for u in units:
        _need(isinstance(u.get("carrier"), str) and u["carrier"].strip()
              and u["carrier"] == units[0]["carrier"], "载具缺失或混用")
        _need(_positive(*(u.get(k) for k in ("first", "last", "pieces", "netG", "grossG", "declaredMm3")))
              and type(u.get("tareG")) is int and u["tareG"] >= 0, "单元分量无效")
        _need(u["first"] == cursor and u["last"] == cursor + u["pieces"] - 1 <= b["pieces"],
              "件序断档、重复或越界")
        _need(u["grossG"] == u["netG"] + u["tareG"], "单元毛重不守恒")
        _need(prod(_triple(u.get("mm"), "mm")) >= u["declaredMm3"], "外廓体积小于申报量")
        if kind == "NEW":
            result["checkedPieces"] += _inspect_pieces(b, u, article, carrier, cfg)
        cursor = u["last"] + 1
        net += u["netG"]
        declared += u["declaredMm3"]
    _need((cursor - 1, net, declared) == (b["pieces"], b["weightG"], b["declaredMm3"]),
          "整票件重体积不守恒")
    layout = strip.pack(units, vehicle)
    _need(layout is not None, "整票不能按既定规则装入单车")
    strip.check_sweep(units, vehicle, layout["placements"])
    return result
